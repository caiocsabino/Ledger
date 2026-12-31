"""Stress test of the running server (Docker: see run_tests.sh). Everything below runs at the same time:

  * honest players: pairs found by matchmaking play whole random games (python-chess picks legal moves, the
    game's own logic decides when a game ends), over a network that loses requests and replies; every other one
    plays on two devices (signed in with an identity), switching between them in the middle of games and often
    leaving unsynced commands behind on the device it leaves;
  * cheaters: each tries one trick against a partner (made-up opponent moves, changed states, someone else's
    token, replaying a finished match...) and must be caught, while the partner stays clean;
  * races: the same sync sent 8 times at once, 8 moves posted for the same ply at once, 20 players asking for a
    match at the same instant;
  * replays of random players while all of that is going on.

At the end every player is replayed from its creation and must give the stored state, every honest player's
points must agree with the server's match results, and no honest player may be flagged.

    LEDGER_TEST_URL=... LEDGER_TEST_ADMIN_TOKEN=... python test_stress.py
    STRESS_PAIRS=8 STRESS_GAMES=2 STRESS_LOSS=0.1 STRESS_SEED=1 STRESS_TIMEOUT=900   (defaults)
"""

import json
import os
import random
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import chess

from ledger_client import Admin, Api, Client, LocalGame, Lost, Stats

URL = os.environ.get("LEDGER_TEST_URL", "http://127.0.0.1:18080")
ADMIN_TOKEN = os.environ.get("LEDGER_TEST_ADMIN_TOKEN", "")
PAIRS = int(os.environ.get("STRESS_PAIRS", "8"))
GAMES = int(os.environ.get("STRESS_GAMES", "2"))
LOSS = float(os.environ.get("STRESS_LOSS", "0.1"))
SEED = int(os.environ.get("STRESS_SEED", "1"))
TIMEOUT = float(os.environ.get("STRESS_TIMEOUT", "900"))

POINTS = {"2026_12_28": {"win": 3, "tie": 1, "loss": 0}}
TO_CHESS_PROMOTION = {4: chess.KNIGHT, 2: chess.BISHOP, 3: chess.ROOK, 5: chess.QUEEN}
FROM_CHESS_PROMOTION = {v: k for k, v in TO_CHESS_PROMOTION.items()}
KING_CAPTURE_GAME = [(12, 20), (53, 45), (3, 39), (48, 40), (39, 60)]  # logic 2.0.0: no check, white takes the king

stats = Stats()
failures, failures_lock = [], threading.Lock()
all_clients, clients_lock = [], threading.Lock()
honest_ids, flagged_on_purpose = set(), set()
active_device = {}  # player id -> the device it played on last (players with two devices)
v2_queue_lock = threading.Lock()  # cheaters and races pair up on 2.0.0 one pair at a time (their own queue)
deadline = time.time() + TIMEOUT
abort = threading.Event()  # set by the first failure: players waiting for a partner that stopped give up at once


def check(name, condition, detail=""):
    if not condition:
        with failures_lock:
            failures.append(f"{name}  {detail}")
        abort.set()
        print(f"FAIL {name}  {detail}", flush=True)
    return condition


def new_client(game, seed, loss=LOSS, honest=True):
    client = Client(Api(URL, loss=loss, seed=seed, stats=stats), game)
    with clients_lock:
        all_clients.append(client)
        (honest_ids if honest else flagged_on_purpose).add(client.id)
    return client


def must_sync(client, what):
    status, reply = client.sync()
    if not check(f"player {client.id}: {what}", status == 200, (status, reply)):
        raise RuntimeError(f"sync failed: {reply}")


def time_left():
    if abort.is_set():
        raise RuntimeError("stopped: something else failed")
    if time.time() > deadline:
        raise TimeoutError("the stress test ran out of time")


# ---- honest players ----

def choose(board, rng):
    moves = list(board.legal_moves)
    for m in moves:  # take a mate when there is one
        board.push(m)
        mate = board.is_checkmate()
        board.pop()
        if mate:
            return m
    captures = [m for m in moves if board.is_capture(m)]
    return rng.choice(captures if captures and rng.random() < 0.7 else moves)


def to_chess(board, move):
    piece = board.piece_at(move["moverIndex"])
    last_rank = chess.square_rank(move["targetIndex"]) in (0, 7)
    promotion = TO_CHESS_PROMOTION[move["promotionType"]] if piece and piece.piece_type == chess.PAWN and last_rank else None
    return chess.Move(move["moverIndex"], move["targetIndex"], promotion)


def second_device(client, game, seed):
    """Links an identity on the first device and signs in with it on a second one."""
    status, reply = client.call("POST", f"/players/{client.id}/identities", {"provider": "dev", "credential": {"subject": f"stress-{seed}"}})
    check(f"player {client.id}: link an identity", status == 200 and reply["status"] in ("linked", "already"), reply)
    other, status, reply = Client.login(Api(URL, loss=LOSS, seed=seed + 1, stats=stats), game, "dev", {"subject": f"stress-{seed}"},
                                        device="phone")
    check(f"player {client.id}: sign in on a second device", other is not None and other.id == client.id, reply)
    return other


def rebuild_boards(client):
    """python-chess boards for the device's own view of its matches (after a reload or a switch)."""
    boards = {}
    for match_id, match in client.ongoing().items():
        board = boards[match_id] = chess.Board()
        for move in client.server_match(match_id)["moves"]:
            if move["ply"] < match["plies"]:
                board.push(to_chess(board, move))
    return boards


def honest_player(client, seed, game=None):
    rng, boards, requested, finished = random.Random(seed), {}, False, 0
    sync_every = rng.randint(4, 30)
    devices = [client, second_device(client, game, seed)] if game else [client]
    while finished < GAMES:
        time_left()
        busy = False
        if len(devices) > 1 and rng.random() < 0.04:
            # the player puts this device away (sometimes without syncing) and goes on with the other one
            if rng.random() < 0.5 and client.pending:
                must_sync(client, "sync before switching devices")
            client = devices[1] if client is devices[0] else devices[0]
            if client.resume():
                stats.add("device switches with a reload")
            stats.add("device switches")
            boards = rebuild_boards(client)
        if not requested and not client.ongoing():
            status, reply = client.request_match()
            check(f"player {client.id}: matchmaking", status == 200, reply)
            requested = True
        for match_id, move in client.catch_up():
            boards.setdefault(match_id, chess.Board()).push(to_chess(boards.setdefault(match_id, chess.Board()), move))
            busy = True
        for match_id, match in client.ongoing().items():
            board = boards.setdefault(match_id, chess.Board())
            if not client.my_turn(match_id):
                continue
            if not check(f"match {match_id}: our logic says ongoing, python-chess has legal moves", any(board.legal_moves),
                         board.fen()):
                raise RuntimeError("engines disagree")
            m = choose(board, rng)
            ok, posted, _ = client.move(match_id, m.from_square, m.to_square, FROM_CHESS_PROMOTION.get(m.promotion, 5))
            if not check(f"match {match_id}: legal move {m.uci()} runs locally", ok, board.fen()):
                raise RuntimeError("engines disagree")
            if not check(f"match {match_id}: move {m.uci()} accepted", posted[0] == 200, posted):
                raise RuntimeError("move refused")
            board.push(m)
            busy = True
        done = len(client.started) - len(client.ongoing())
        if done > finished:
            finished, requested = done, False
            stats.add("games finished (per player)")
        if len(client.pending) >= sync_every:
            must_sync(client, "sync during play")
            sync_every = rng.randint(4, 30)
        if not busy:
            client.wait(1)
    must_sync(client, "final sync")
    active_device[client.id] = client


# ---- cheaters (each on logic 2.0.0 with its partner, in a queue no honest player uses) ----

def v2_pair(game, seed, cheater_honest=False):
    p, q = new_client(game, seed, honest=cheater_honest), new_client(game, seed + 1)
    for c in (p, q):
        c.issue("SelectDataAndVersion", m_data="2026_12_29", m_version="2.0.0")
        must_sync(c, "switch to 2.0.0")
    with v2_queue_lock:
        p.request_match()
        q.request_match()
    p.catch_up(), q.catch_up()
    match_id = next(iter(p.ongoing()))
    check("cheat pair: p plays white", p.is_white(match_id))
    return p, q, match_id


def caught(admin, client, status, reply, trick):
    """The cheater's sync was refused as a desync (or, if that reply was lost, the resend found it flagged)."""
    detected = (status == 409 and reply.get("status") == "desync") or (status == 403 and reply.get("status") == "flagged")
    check(f"cheat '{trick}' is caught", detected and admin.player(client.id)["flagged"], (status, reply))


def cheat(kind, game, admin, seed):
    p, q, match_id = v2_pair(game, seed, cheater_honest=kind in ("illegal move", "stolen token"))
    if kind == "tampered state":
        p.move(match_id, 12, 20)
        state = p.model
        state["m_totalPoints"] += 50
        caught(admin, p, *p.sync(json.dumps(state, separators=(",", ":"))), kind)
    elif kind == "made-up opponent move":
        p.move(match_id, 12, 20)
        p.issue("ApplyMoveToMatchCommand", m_matchUID=match_id, m_ply=1, m_whiteTurn=False, m_moverIndex=53, m_targetIndex=45, m_promotionType=5)
        caught(admin, p, *p.sync(), kind)
    elif kind == "changed opponent move":
        p.move(match_id, 12, 20)
        q.catch_up()
        q.move(match_id, 53, 45)
        p.issue("ApplyMoveToMatchCommand", m_matchUID=match_id, m_ply=1, m_whiteTurn=False, m_moverIndex=52, m_targetIndex=44, m_promotionType=5)
        caught(admin, p, *p.sync(), kind)
    elif kind == "finished match started again":
        for i, (frm, to) in enumerate(KING_CAPTURE_GAME):
            mover, other = (p, q) if i % 2 == 0 else (q, p)
            mover.move(match_id, frm, to)
            other.catch_up()
        must_sync(p, "the real game")
        p.issue("PlayerInitiateMatchCommand", m_matchUID=match_id, m_enemyUID=q.id, m_whiteStarterUID=p.id)
        for i, (frm, to) in enumerate(KING_CAPTURE_GAME):  # and win it again
            p.issue("ApplyMoveToMatchCommand", m_matchUID=match_id, m_ply=i, m_whiteTurn=i % 2 == 0, m_moverIndex=frm,
                    m_targetIndex=to, m_promotionType=5)
        caught(admin, p, *p.sync(), kind)
    elif kind == "made-up match":
        p.issue("PlayerInitiateMatchCommand", m_matchUID=10 ** 9 + seed, m_enemyUID=q.id, m_whiteStarterUID=p.id)
        caught(admin, p, *p.sync(), kind)
    elif kind == "other players' match":
        r = new_client(game, seed + 2, honest=False)
        r.issue("PlayerInitiateMatchCommand", m_matchUID=match_id, m_enemyUID=q.id, m_whiteStarterUID=r.id)
        caught(admin, r, *r.sync(), kind)
    elif kind == "command for another player":
        p.issue("SelectDataAndVersion", m_data="2026_12_29", m_version="2.0.0")
        forged = p.pending[:-1] + [{**p.pending[-1], "m_modelID": q.id}]
        while True:
            try:
                status, reply = p.api.call("POST", f"/players/{p.id}/sync", {"commands": forged, "state": p.state}, p.token)
                break
            except Lost:
                continue
        caught(admin, p, status, reply, kind)
    elif kind == "illegal move":
        status, reply = p.post_move(match_id, {"ply": 0, "whiteTurn": True, "moverIndex": 0, "targetIndex": 40, "promotionType": 5})
        check("cheat 'illegal move' is refused", status == 422, reply)
        check("the opponent never sees it", q.server_match(match_id)["moves"] == [])
    elif kind == "stolen token":
        q.issue("SelectDataAndVersion", m_data="2026_12_29", m_version="2.0.0")
        status, reply = q.api.call("POST", f"/players/{p.id}/sync", {"commands": q.pending, "state": q.state}, q.token, lossy=False)
        check("cheat 'stolen token' is refused", status == 401, reply)
        must_sync(q, "after trying the wrong token")
    # the partner did nothing wrong
    if q.pending:
        must_sync(q, f"partner of '{kind}'")
    check(f"partner of '{kind}' is not flagged", not admin.player(q.id)["flagged"])


CHEATS = ["tampered state", "made-up opponent move", "changed opponent move", "finished match started again",
          "made-up match", "other players' match", "command for another player", "illegal move", "stolen token"]


# ---- races ----

def race_duplicate_sync(game, admin):
    c = new_client(game, 900, loss=0)
    for _ in range(20):
        c.issue("SelectDataAndVersion", m_data="2026_12_28", m_version="1.0.0")
    body = {"commands": c.pending, "state": c.state}
    barrier = threading.Barrier(8)

    def send(_):
        barrier.wait()
        return c.api.call("POST", f"/players/{c.id}/sync", body, c.token)

    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(send, range(8)))
    accepted = [r for s, r in replies if s == 200]
    resends = [r for s, r in replies if s == 409 and r.get("status") == "out_of_order"]
    check("8 copies of one sync at once: exactly one is stored", len(accepted) == 1 and len(resends) == 7, replies)
    player = admin.player(c.id)
    check("and the player is clean with all 20 commands", not player["flagged"] and player["sequence"] == 20, player)
    c.pending = []


def race_same_ply(game, admin):
    p, q, match_id = v2_pair(game, 910, cheater_honest=True)
    moves = [(8, 16), (9, 17), (10, 18), (11, 19), (12, 20), (13, 21), (14, 22), (15, 23)]  # 8 different legal pawn moves
    barrier = threading.Barrier(8)

    def post(move):
        barrier.wait()
        return p.api.call("POST", f"/players/{p.id}/matches/{match_id}/moves",
                          {"ply": 0, "whiteTurn": True, "moverIndex": move[0], "targetIndex": move[1], "promotionType": 5}, p.token,
                          lossy=False)

    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(post, moves))
    accepted = [(m, r) for m, (s, r) in zip(moves, replies) if s == 200]
    check("8 different moves for one ply at once: exactly one is accepted", len(accepted) == 1, replies)
    check("the others are told the ply is taken", sum(s == 409 and r["status"] == "wrong_ply" for s, r in replies) == 7, replies)
    stored = q.server_match(match_id)["moves"]
    check("the server's match has only the accepted move", len(stored) == 1 and (stored[0]["moverIndex"], stored[0]["targetIndex"])
          == accepted[0][0], stored)
    winner = accepted[0][0]
    p.issue("ApplyMoveToMatchCommand", m_matchUID=match_id, m_ply=0, m_whiteTurn=True, m_moverIndex=winner[0], m_targetIndex=winner[1],
            m_promotionType=5)
    q.catch_up()
    must_sync(p, "after the race"), must_sync(q, "after the race")


def race_matchmaking(game, admin, n=20):
    players = [new_client(game, 920 + i, loss=0) for i in range(n)]
    for c in players:  # their own queue: logic 1.0.0 with the other data
        c.issue("SelectDataAndVersion", m_data="2026_12_29", m_version="1.0.0")
        must_sync(c, "switch to data 2026_12_29")
    barrier = threading.Barrier(n)

    def ask(c):
        barrier.wait()
        return c.request_match()

    with ThreadPoolExecutor(n) as pool:
        list(pool.map(ask, players))
    matches = {c.id: c.server_matches() for c in players}
    check(f"{n} players asking at once: every one is in exactly one match",
          all(len(m) == 1 for m in matches.values()), {k: len(v) for k, v in matches.items()})
    check(f"{n // 2} matches, each with two of them", len({m[0]["matchId"] for m in matches.values() if m}) == n // 2)


def replays_under_load(admin, stop):
    rng, done = random.Random(SEED + 99), 0
    while not stop.is_set():
        with clients_lock:
            targets = list(all_clients)
        if targets:
            client = rng.choice(targets)
            replay = admin.replay(client.id)
            check(f"replay of player {client.id} during the load", replay["status"] == "ok", replay)
            done += 1
        time.sleep(0.05)
    stats.add("replays during the load", done)


# ---- the run ----

def run(name, fn, *args):
    try:
        fn(*args)
    except Exception:
        if abort.is_set():
            print(f"stopped {name}", flush=True)
        else:
            check(f"{name} finished without an error", False, traceback.format_exc())


def main():
    status, _ = Api(URL).call("GET", "/health")
    assert status == 200, f"no server at {URL}"
    admin, game = Admin(URL, ADMIN_TOKEN), LocalGame(workers=8)
    started = time.time()
    print(f"stress: {PAIRS * 2} honest players x {GAMES} games, {len(CHEATS)} cheats, 3 races, loss {LOSS:.0%}", flush=True)

    honest = [new_client(game, SEED * 1000 + i) for i in range(PAIRS * 2)]
    stop = threading.Event()
    replayer = threading.Thread(target=replays_under_load, args=(admin, stop))
    replayer.start()
    with ThreadPoolExecutor(PAIRS * 2 + len(CHEATS) + 3) as pool:
        jobs = [pool.submit(run, f"honest player {c.id}", honest_player, c, SEED * 7 + i, game if i % 2 else None)
                for i, c in enumerate(honest)]
        jobs += [pool.submit(run, f"cheat '{kind}'", cheat, kind, game, admin, SEED * 100 + 10 * i) for i, kind in enumerate(CHEATS)]
        jobs += [pool.submit(run, name, fn, game, admin) for name, fn in
                 (("duplicate sync race", race_duplicate_sync), ("same ply race", race_same_ply), ("matchmaking race", race_matchmaking))]
        for job in jobs:
            job.result()
    stop.set()
    replayer.join()
    play_time = time.time() - started

    # ---- the end state ----
    results, plies, raw, stored = {}, 0, 0, 0
    for c in honest:
        c = active_device.get(c.id, c)
        info = admin.player(c.id)
        check(f"honest player {c.id} is not flagged", not info["flagged"], info["flagReason"])
        check(f"honest player {c.id}: server state is the client's", info["state"] == c.state)
        expected = 0
        for m in c.server_matches():
            check(f"match {m['matchId']} is finished on the server", m["result"] != "ongoing", m)
            outcome = "tie" if m["result"] == "draw" else "win" if (m["result"] == "white") == (m["whiteStarterUID"] == c.id) else "loss"
            expected += POINTS["2026_12_28"][outcome]
            results[m["matchId"]] = m["result"]
            plies += m["plies"] if m["whiteStarterUID"] == c.id else 0
        check(f"honest player {c.id}: points agree with the server's results", c.model["m_totalPoints"] == expected,
              (c.model["m_totalPoints"], expected))

    def final_replay(c):
        replay = admin.replay(c.id)
        info = admin.player(c.id)
        check(f"final replay of player {c.id}", replay["status"] == "ok" and replay["sequence"] == info["sequence"], replay)
        return info["storage"]

    with ThreadPoolExecutor(8) as pool:
        sizes = list(pool.map(final_replay, all_clients))
    raw, stored = sum(s["raw_bytes"] for s in sizes), sum(s["stored_bytes"] for s in sizes)
    check("commands take less space compressed", stored * 3 < raw, (raw, stored))
    game.stop()

    tally = {r: list(results.values()).count(r) for r in ("white", "black", "draw")}
    print(f"\n{len(results)} games ({plies} plies, results {tally}) by {len(honest)} players in {play_time:.0f}s; "
          f"{len(all_clients)} players replayed; commands {raw} -> {stored} bytes")
    print("network: " + ", ".join(f"{k} {v}" for k, v in sorted(stats.counts.items())))
    print("\n" + (f"{len(failures)} FAILED" if failures else "ALL PASSED"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
