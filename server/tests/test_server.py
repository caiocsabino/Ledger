"""Functional test of the running server (Docker: see run_tests.sh), one step at a time, no packet loss.

    LEDGER_TEST_URL=http://127.0.0.1:18080 LEDGER_TEST_ADMIN_TOKEN=... python test_server.py

The server must give new players logic 1.0.0 and data 2026_12_28 (run_tests.sh sets that up). With
LEDGER_TEST_COMPOSE_PROJECT set, it also changes the database inside the container to check that a replay notices."""

import json
import os
import random
import subprocess
import sys
import time

from ledger_client import HERE, REPO, Admin, Api, Client, LocalGame

URL = os.environ.get("LEDGER_TEST_URL", "http://127.0.0.1:18080")
ADMIN_TOKEN = os.environ.get("LEDGER_TEST_ADMIN_TOKEN", "")
COMPOSE_PROJECT = os.environ.get("LEDGER_TEST_COMPOSE_PROJECT", "")
SAMPLE = os.path.join(HERE, "testSample", "opera_game.json")

FAILURES = []


def check(name, condition, detail=""):
    print(("ok   " if condition else "FAIL ") + name + ("" if condition else f"  {detail}"), flush=True)
    if not condition:
        FAILURES.append(name)


def section(title):
    print(f"\n-- {title}", flush=True)


def play(clients, match_id, moves):
    """Each move by whoever's turn it is, then the other one catches up from the server."""
    for frm, to in moves:
        mover = next(c for c in clients if c.my_turn(match_id))
        ok, posted, _ = mover.move(match_id, frm, to)
        assert ok and posted[0] == 200, (ok, posted)
        for c in clients:
            if c is not mover:
                c.catch_up()


def matchmake(first, second):
    first.request_match()
    status, reply = second.request_match()
    assert reply.get("status") == "matched", reply
    first.catch_up(), second.catch_up()
    return reply["sessionId"]


def in_container(script):
    """Runs a Python script inside the server container (to change its database like a broken disk would)."""
    done = subprocess.run(["docker", "compose", "-p", COMPOSE_PROJECT, "exec", "-T", "server", "python", "-"],
                          input=script, text=True, capture_output=True, cwd=REPO)
    assert done.returncode == 0, done.stderr
    return done.stdout


# ---- the sample game: two players from creation to the end of a game ----

def test_sample(api, game, admin):
    section("testSample/opera_game.json")
    with open(SAMPLE) as f:
        sample = json.load(f)

    # 1. offline: the logic still turns the sample's commands into exactly the sample's states
    for role, player in sample["players"].items():
        initial = game.new_player(sample["logicVersion"], sample["dataVersion"], player["id"])
        check(f"sample {role}: a new player is created exactly as recorded", initial == player["initialState"])
        state, executed = game.run(initial, player["commands"])
        check(f"sample {role}: replaying its commands gives the recorded state", state == player["finalState"])
        check(f"sample {role}: every command executed", all(executed))

    # 2. through the server: the same game with the ids the server gives
    white, black = Client(api, game), Client(api, game)
    match_id = matchmake(white, black)
    players, sessions = {}, {}

    def remap(w, b, session_id):
        players.update({sample["players"]["white"]["id"]: w.id, sample["players"]["black"]["id"]: b.id})
        sessions[sample["sessionId"]] = session_id

    def mapped_action(action):
        return {**action, "m_modelID": sessions[action["m_modelID"]]}

    def mapped(cmd):
        """A sample command with the ids the server gave (players, the session)."""
        cmd = {**cmd, "m_modelID": players[cmd["m_modelID"]]}
        if "m_sessionID" in cmd:
            cmd["m_sessionID"] = sessions[cmd["m_sessionID"]]
        if "m_players" in cmd:
            cmd["m_players"] = [players[p] for p in cmd["m_players"]]
        if "m_action" in cmd:
            cmd["m_action"] = mapped_action(cmd["m_action"])
        return cmd

    remap(white, black, match_id)
    for posted in sample["actions"]:
        mover = white if posted["seat"] == 0 else black
        status, reply = mover.post_action(match_id, mapped_action(posted["action"]))
        if status != 200:
            check(f"sample action {posted['index']} ({posted['san']}) accepted", False, reply)
            return
    check("the server accepted all 33 actions and its referee saw the mate", reply.get("result") == "white", reply)
    check("the server's copy of the session has the result", white.server_session(match_id)["result"] == sample["result"])

    for role, client in (("white", white), ("black", black)):
        commands = [mapped(c) for c in sample["players"][role]["commands"]]
        initial = game.new_player(sample["logicVersion"], sample["dataVersion"], client.id)
        check(f"sample {role}: the server created the player like the worker does", initial == client.initial_state)
        # synced in random pieces: each one continues where the last stopped
        cut = sorted(random.sample(range(1, len(commands)), 3))
        state = initial
        for start, end in zip([0] + cut, cut + [len(commands)]):
            state, _ = game.run(state, commands[start:end])
            client.pending, client.state = commands[start:end], state
            status, reply = client.sync()
            if status != 200:
                break
        check(f"sample {role}: synced in 4 pieces", status == 200, reply)
        stored = admin.player(client.id)
        check(f"sample {role}: the server stored the client's state", stored["state"] == state)
        check(f"sample {role}: points as recorded", json.loads(stored["state"])["totalPoints"] == sample["players"][role]["totalPoints"])
        replay = admin.replay(client.id)
        check(f"sample {role}: replay from creation matches", replay["status"] == "ok" and replay["commands"] == len(commands), replay)
        sizes = stored["storage"]
        check(f"sample {role}: commands are stored compressed ({sizes['raw_bytes']} -> {sizes['stored_bytes']} bytes)",
              sizes["commands"] == len(commands) and sizes["stored_bytes"] * 3 < sizes["raw_bytes"], sizes)

    # 3. a sample command changed by one field is caught
    cheat = Client(api, game)
    other = Client(api, game)
    match_id = matchmake(cheat, other)
    remap(cheat, other, match_id)
    for posted in sample["actions"][:6]:
        (cheat if posted["seat"] == 0 else other).post_action(match_id, mapped_action(posted["action"]))
    # the join and actions 0-5; black's 3...Bg4 (action 5) "arrives" as 3...Bh3, a legal move too
    commands = [mapped(c) for c in sample["players"]["white"]["commands"][:7]]
    commands[-1] = {**commands[-1], "m_action": {**commands[-1]["m_action"], "targetIndex": 23}}
    cheat.state, executed = game.run(game.new_player(sample["logicVersion"], sample["dataVersion"], cheat.id), commands)
    check("the changed move is legal for the cheater's copy", all(executed))
    cheat.pending = commands
    status, reply = cheat.sync()
    check("sample with one opponent move changed is a desync", status == 409 and "differs" in reply.get("reason", ""), reply)
    return white, black


# ---- everything else, step by step ----

def test_rules_and_cheats(api, game, admin):
    section("versions and players")
    status, versions = api.call("GET", "/versions")
    check("versions", status == 200 and versions["latestLogicVersion"] == "2.0.0" and len(versions["workers"]) == 4, versions)
    status, data = api.call("GET", "/data/2026_12_29")
    check("data JSON from the LRL data", data == {"CastleAllowed": False, "PawnSkipFirstTileAllowed": False,
                                                     "PointsForWin": 5, "PointsForTie": 3, "PointsForLoss": 1}, data)
    a, b = Client(api, game), Client(api, game)
    check("new player records its versions", (a.model["m_createdLogicVersion"], a.model["m_createdDataVersion"],
                                              a.model["m_modelID"]) == ("1.0.0", "2026_12_28", a.id), a.state)
    status, reply = api.call("GET", f"/players/{a.id}", token=b.token)
    check("another player's token is refused", status == 401, reply)
    status, reply = api.call("POST", f"/players/{a.id}/sync", {"commands": [], "state": a.state}, b.token)
    check("another player's token cannot sync", status == 401, reply)
    status, reply = api.call("POST", f"/admin/players/{a.id}/replay", token=a.token)
    check("a player token is not an admin token", status == 401, reply)

    section("session 1 (a chess match): logic 1.0.0, standard data")
    match1 = matchmake(a, b)
    info = a.server_session(match1)
    check("a session with the referee's 2 seats, in queue order", info["players"] == [a.id, b.id] and info["seat"] == 0, info)
    check("first in the queue has seat 0 (white)", a.is_white(match1) and not b.is_white(match1))
    status, reply = b.post_action(match1, b.chess_move(match1, 12, 28))
    check("the referee refuses an action of a seat that may not act", status == 403 and reply["status"] == "not_allowed", reply)
    status, reply = a.post_action(match1, a.chess_move(match1, 0, 16))
    check("an illegal action is refused by the server's copy", status == 422 and reply["status"] == "illegal_action", reply)
    status, reply = a.post_action(match1, a.chess_move(match1, 12, 28, index=1))
    check("an action with a future index is refused", status == 409 and reply["status"] == "wrong_index", reply)
    status, reply = a.post_action(match1, {**a.chess_move(match1, 12, 28), "m_modelID": match1 + 1000})
    check("an action for another session is refused", status == 400, reply)
    status, reply = a.post_action(match1, {**a.chess_move(match1, 12, 28), "m_commandID": "NoSuchCommand"})
    check("an unknown session command is refused", status == 400 and reply["status"] == "invalid_action", reply)
    play((a, b), match1, [(13, 21), (52, 36), (14, 30), (59, 31)])  # fool's mate
    check("checkmate ends session 1 on both copies", a.session(match1) is None and b.session(match1) is None)
    check("points with standard data (win 3, loss 0)", (a.model["totalPoints"], b.model["totalPoints"]) == (0, 3))
    check("the server's copy has the referee's result", a.server_session(match1)["result"] == "black")
    late = {"m_modelID": match1, "m_timestamp": int(time.time()), "m_sequenceNumber": 4, "m_commandID": "ChessMove",
            "moverIndex": 12, "targetIndex": 20, "promotionType": 5}
    status, reply = a.post_action(match1, late)
    check("no action after the end", status == 409 and reply["status"] == "session_finished", reply)
    for c in (a, b):
        status, reply = c.sync()
        check(f"sync of player {c.id}", status == 200 and reply["status"] == "ok", reply)

    section("switch to logic 2.0.0 + new data inside one sync")
    for c in (a, b):
        c.issue("SelectDataAndVersion", m_data="2026_12_29", m_version="2.0.0")
        # runs on the 2.0.0 worker: session 1 is over, so this fails and changes nothing
        c.issue("ApplySessionAction", m_sessionID=match1, m_seat=0, m_action={**late, "m_sequenceNumber": 0})
        status, reply = c.sync()
        check(f"player {c.id} switched in the middle of the batch", status == 200 and (reply["logicVersion"], reply["dataVersion"])
              == ("2.0.0", "2026_12_29"), reply)

    match2 = matchmake(a, b)
    info = a.server_session(match2)
    check("session 2 is on the players' versions", (info["logicVersion"], info["dataVersion"]) == ("2.0.0", "2026_12_29"), info)
    ok, _, _ = a.move(match2, 12, 28, send=False)
    check("2 cell pawn move refused by the new data", not ok and a.session(match2)["model"]["totalMoves"] == 0)
    play((a, b), match2, [(12, 20), (53, 45), (3, 39), (48, 40), (39, 60)])  # no check in 2.0.0: white takes the king
    check("taking the king ends session 2", a.session(match2) is None and b.session(match2) is None)
    check("points with the new data (win 5, loss 1)", (a.model["totalPoints"], b.model["totalPoints"]) == (5, 4))
    for c in (a, b):
        status, reply = c.sync()
        check(f"sync of match 2 for player {c.id}", status == 200, reply)
    stored = admin.player(a.id)
    check("created versions kept after the switch", (stored["createdLogicVersion"], stored["logicVersion"]) == ("1.0.0", "2.0.0"))

    section("resends and gaps are not cheating")
    seq = a.model["m_totalCommandsExecuted"]
    old = {"m_modelID": a.id, "m_timestamp": int(time.time()), "m_sequenceNumber": 0, "m_commandID": "SelectDataAndVersion",
           "m_data": "2026_12_29", "m_version": "2.0.0"}
    status, reply = api.call("POST", f"/players/{a.id}/sync", {"commands": [old], "state": a.state}, a.token)
    check("a resent command is out of order", status == 409 and reply["status"] == "out_of_order" and reply["serverSequence"] == seq, reply)
    status, reply = api.call("POST", f"/players/{a.id}/sync", {"commands": [{**old, "m_sequenceNumber": seq + 3}], "state": a.state}, a.token)
    check("a gap is out of order", status == 409 and reply["status"] == "out_of_order", reply)
    status, reply = api.call("POST", f"/players/{a.id}/sync", {"commands": [{**old, "m_sequenceNumber": seq, "m_version": "9.9.9"}],
                                                               "state": a.state}, a.token)
    check("switching to a version the server does not have is refused", status == 409 and reply["status"] == "unknown_version", reply)
    status, reply = api.call("POST", f"/players/{a.id}/sync", {"commands": [{**old, "m_sequenceNumber": seq, "m_version": "1.0.0"}],
                                                               "state": a.state}, a.token)
    check("going back to an older logic is refused", status == 409 and reply["status"] == "logic_downgrade", reply)
    check("none of that flagged the player", not admin.player(a.id)["flagged"])

    section("cheating")
    c = Client(api, game)
    cheat = c.model
    cheat["totalPoints"] = 1000
    c.issue("SelectDataAndVersion", m_data="2026_12_28", m_version="1.0.0")
    status, reply = c.sync(json.dumps(cheat, separators=(",", ":")))
    check("a tampered state is a desync", status == 409 and reply["status"] == "desync", reply)
    status, reply = c.sync()
    check("a flagged player cannot sync", status == 403 and reply["status"] == "flagged", reply)
    check("a flagged player keeps the last good state", admin.player(c.id)["sequence"] == 0)
    status, reply = c.request_match()
    check("a flagged player cannot matchmake", status == 403, reply)

    d = Client(api, game)
    d.issue("SelectDataAndVersion", m_data="2026_12_28", m_version="1.0.0")
    d.pending[0]["m_extra"] = 1
    status, reply = d.sync()
    check("a command with an unknown field is a desync", status == 409 and "unknown" in reply.get("reason", ""), reply)

    e = Client(api, game)
    e.issue("JoinSession", m_sessionID=match2, m_players=[e.id, a.id])
    status, reply = e.sync()
    check("joining a session the player is not in is a desync", status == 409 and "does not exist" in reply.get("reason", ""), reply)

    e2 = Client(api, game)
    e2.issue("JoinSession", m_sessionID=10 ** 6, m_players=[e2.id, a.id])
    status, reply = e2.sync()
    check("a made-up session is a desync", status == 409 and reply["status"] == "desync", reply)

    f, g = Client(api, game), Client(api, game)
    a.request_match(), f.request_match()
    check("players on other versions are not grouped", not a.server_sessions()[2:] and not f.server_sessions())
    api.call("DELETE", f"/players/{a.id}/matchmaking", token=a.token)
    match3 = matchmake(f, g)
    e3 = Client(api, game)
    e3.issue("JoinSession", m_sessionID=match3, m_players=[e3.id, g.id])
    status, reply = e3.sync()
    check("taking another player's seat is a desync", status == 409 and reply["status"] == "desync", reply)
    f2 = Client(api, game)
    status, reply = api.call("GET", f"/players/{f2.id}/multiplayer/{match3}", token=f2.token)
    check("a session is only shown to its players", status == 404, reply)
    status, reply = api.call("POST", f"/players/{f2.id}/multiplayer/{match3}/actions", {"action": f.chess_move(match3, 12, 28)}, f2.token)
    check("only its players can act in a session", status == 404, reply)
    _, posted, action = f.move(match3, 12, 28)
    status, reply = api.call("POST", f"/players/{f.id}/multiplayer/{match3}/actions", {"action": action}, f.token)
    check("a resent action is refused by its index", status == 409 and reply["status"] == "wrong_index" and reply["actions"] == 1, reply)
    g.catch_up()
    _, _, black_move = g.move(match3, 52, 36, send=False)
    status, reply = g.sync()
    check("an own action that was not posted is not a desync", status == 409 and reply["status"] == "action_not_posted", reply)
    status, reply = g.post_action(match3, black_move)
    status, reply = g.sync()
    check("after posting it the sync is accepted", status == 200, reply)
    f.issue("ApplySessionAction", m_sessionID=match3, m_seat=1, m_action=f.chess_move(match3, 51, 35))
    status, reply = f.sync()
    check("a changed action of another player is a desync", status == 409 and "differs" in reply.get("reason", ""), reply)

    h = Client(api, game)
    match4 = matchmake(h, g)
    h.move(match4, 12, 28)
    h.issue("ApplySessionAction", m_sessionID=match4, m_seat=1, m_action=h.chess_move(match4, 52, 36))
    status, reply = h.sync()
    check("an action another player never made is a desync", status == 409 and "never made" in reply.get("reason", ""), reply)

    a.issue("JoinSession", m_sessionID=match2, m_players=[a.id, b.id])
    status, reply = a.sync()
    check("joining a finished session again is a desync", status == 409 and "already" in reply.get("reason", ""), reply)
    return [a, b, c, d, e, e2, e3, f, f2, g, h]


def test_replay(clients, sample_players, admin):
    section("replay from creation")
    for c in list(sample_players) + clients:
        replay = admin.replay(c.id)
        stored = admin.player(c.id)
        check(f"replay of player {c.id} ({'flagged' if stored['flagged'] else 'clean'}, {replay['commands']} commands)",
              replay["status"] == "ok" and replay["sequence"] == stored["sequence"], replay)

    if not COMPOSE_PROJECT:
        print("skip changing the database (LEDGER_TEST_COMPOSE_PROJECT is not set)")
        return
    a, b = clients[0], clients[1]
    in_container(f"""
import re, sqlite3
db = sqlite3.connect("/data/ledger.sqlite3")
state = db.execute("SELECT state FROM players WHERE id=?", ({a.id},)).fetchone()[0]
db.execute("UPDATE players SET state=? WHERE id=?", (re.sub(r'"totalPoints":\\d+', '"totalPoints":999', state), {a.id}))
db.commit()
""")
    replay = admin.replay(a.id)
    check("replay notices a stored state that was changed", replay["status"] == "mismatch", replay)
    in_container(f"""
import json, sqlite3, zlib
db = sqlite3.connect("/data/ledger.sqlite3")
first_seq, blob = db.execute("SELECT first_seq, commands FROM command_batches WHERE player_id=? ORDER BY first_seq", ({b.id},)).fetchone()
commands = json.loads(zlib.decompress(blob))
# black's mate in the fool's mate, Qd8-h4#, becomes Qd8-g5: still legal, but the game goes on
move = next(c["m_action"] for c in commands if c.get("m_action", {{}}).get("moverIndex") == 59 and c["m_action"]["targetIndex"] == 31)
move["targetIndex"] = 38
db.execute("UPDATE command_batches SET commands=? WHERE player_id=? AND first_seq=?",
           (zlib.compress(json.dumps(commands).encode()), {b.id}, first_seq))
db.commit()
""")
    replay = admin.replay(b.id)
    check("replay notices a stored command that was changed", replay["status"] == "mismatch", replay)
    white = sample_players[0]
    in_container(f"""
import sqlite3
db = sqlite3.connect("/data/ledger.sqlite3")
second = db.execute("SELECT first_seq FROM command_batches WHERE player_id=? ORDER BY first_seq LIMIT 1 OFFSET 1", ({white.id},)).fetchone()[0]
db.execute("DELETE FROM command_batches WHERE player_id=? AND first_seq=?", ({white.id}, second))
db.commit()
""")
    replay = admin.replay(white.id)
    check("replay notices missing commands", replay["status"] == "failed" and "missing" in str(replay.get("reason")), replay)


def main():
    api, admin, game = Api(URL), Admin(URL, ADMIN_TOKEN), LocalGame()
    random.seed(7)
    try:
        status, reply = api.call("GET", "/health")
        assert status == 200, f"no server at {URL}"
        sample_players = test_sample(api, game, admin)
        clients = test_rules_and_cheats(api, game, admin)
        test_replay(clients, sample_players, admin)
    finally:
        game.stop()
    print("\n" + (f"{len(FAILURES)} FAILED: {FAILURES}" if FAILURES else "ALL PASSED"))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
