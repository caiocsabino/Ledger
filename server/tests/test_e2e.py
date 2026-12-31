"""End-to-end test: builds the chess binaries, starts the server and plays two clients against each other.

    python tests/test_e2e.py                 uses fakeredis (pip install fakeredis)
    TEST_REDIS_URL=redis://host:6379/15 python tests/test_e2e.py     uses a real Redis: that database is EMPTIED

The clients simulate their own player models with the same binaries (command line mode), like a game would."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(REPO, "server"))

from ledger_server.app import make_server            # noqa: E402
from ledger_server.builder import build               # noqa: E402
from ledger_server.cache import Cache                 # noqa: E402
from ledger_server.service import GameService         # noqa: E402
from ledger_server.storage import Storage             # noqa: E402
from ledger_server.workers import WorkerPool          # noqa: E402

FAILURES = []


def check(name, condition, detail=""):
    print(("ok   " if condition else "FAIL ") + name + ("" if condition else f"  {detail}"))
    if not condition:
        FAILURES.append(name)


class Api:
    def __init__(self, base):
        self.base = base

    def call(self, method, path, body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


class Client:
    """A game client: keeps its own player model, runs each command locally and syncs the cached commands."""

    def __init__(self, api, catalog, work_dir):
        self.api, self.catalog, self.work_dir = api, catalog, work_dir
        status, reply = api.call("POST", "/players")
        assert status == 200, reply
        self.id, self.token, self.state = reply["playerId"], reply["token"], reply["state"]
        self.pending = []

    @property
    def model(self):
        return json.loads(self.state)

    def issue(self, command_id, **fields):
        model = self.model
        command = {"m_modelID": self.id, "m_timestamp": int(time.time()), "m_sequenceNumber": model["m_totalCommandsExecuted"],
                   "m_commandID": command_id, **fields}
        binary = self.catalog.binaries[(model["m_logicVersion"], model["m_dataVersion"])]
        state_file, commands_file, out_file = (os.path.join(self.work_dir, f"{self.id}.{n}.json") for n in ("in", "cmd", "out"))
        with open(state_file, "w") as f:
            f.write(self.state)
        with open(commands_file, "w") as f:
            json.dump([command], f)
        done = subprocess.run([binary, "--dataVersion", model["m_dataVersion"], "--dataDir", self.catalog.data_dir,
                               "--playerModel", state_file, "--commandsToApply", commands_file, "--output", out_file],
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr
        with open(out_file) as f:
            self.state = f.read()
        self.pending.append(command)
        return command

    def move(self, match_id, mover, target, promotion=5, send=True):
        """Applies the move locally first, then posts it (the server checks it and sends it to the opponent)."""
        match = self.model_match(match_id)
        white, ply = match["whiteStarterUID"] == self.id, match["plies"]
        self.issue("ApplyMoveToMatchCommand", m_matchUID=match_id, m_ply=ply, m_whiteTurn=white, m_moverIndex=mover,
                   m_targetIndex=target, m_promotionType=promotion)
        body = {"ply": ply, "whiteTurn": white, "moverIndex": mover, "targetIndex": target, "promotionType": promotion}
        if send:
            status, reply = self.post_move(match_id, body)
            assert status == 200, reply
        return body

    def post_move(self, match_id, body):
        return self.api.call("POST", f"/players/{self.id}/matches/{match_id}/moves", body, self.token)

    def receive(self, wait=5):
        status, reply = self.api.call("GET", f"/players/{self.id}/inbox?wait={wait}", token=self.token)
        assert status == 200, reply
        for message in reply["messages"]:
            if message["type"] == "match":
                self.issue("PlayerInitiateMatchCommand", m_matchUID=message["matchId"], m_enemyUID=message["enemyUID"],
                           m_whiteStarterUID=message["whiteStarterUID"])
            elif message["type"] == "move":
                self.issue("ApplyMoveToMatchCommand", m_matchUID=message["matchId"], m_ply=message["ply"],
                           m_whiteTurn=message["whiteTurn"],
                           m_moverIndex=message["moverIndex"], m_targetIndex=message["targetIndex"],
                           m_promotionType=message["promotionType"])
        return reply["messages"]

    def model_match(self, match_id):
        for entry in self.model["m_ongoingMatches"]:
            if entry["key"] == match_id:
                return entry["value"]
        return None

    def sync(self, state=None):
        status, reply = self.api.call("POST", f"/players/{self.id}/sync",
                                      {"commands": self.pending, "state": state or self.state}, self.token)
        if status == 200:
            self.pending = []
        return status, reply


def main():
    work = tempfile.mkdtemp(prefix="ledger-e2e-")
    build_dir = os.environ.get("LEDGER_TEST_BUILD_DIR", os.path.join(tempfile.gettempdir(), "ledger-test-build"))
    catalog = build(REPO, os.path.join(REPO, "chess"), build_dir)
    check("4 binaries built", len(catalog.binaries) == 4, catalog.errors)

    if os.environ.get("TEST_REDIS_URL"):
        import redis
        redis_client = redis.Redis.from_url(os.environ["TEST_REDIS_URL"], decode_responses=True)
        redis_client.flushdb()
    else:
        import fakeredis
        redis_client = fakeredis.FakeRedis(decode_responses=True)

    workers = WorkerPool(catalog, 2)
    # new players start on the old logic and standard data, so the test can switch them later
    service = GameService(catalog, workers, Storage(os.path.join(work, "db.sqlite3")), Cache(redis_client),
                          new_player_logic="1.0.0", new_player_data={"2026_12_28": 1}, log=lambda *_: None)
    server = make_server(service, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    api = Api(f"http://127.0.0.1:{server.server_address[1]}")

    try:
        status, versions = api.call("GET", "/versions")
        check("versions", status == 200 and versions["latestLogicVersion"] == "2.0.0", versions)
        status, data = api.call("GET", "/data/2026_12_29")
        check("data JSON from the data header", data == {"CastleAllowed": False, "PawnSkipFirstTileAllowed": False,
                                                         "PointsForWin": 5, "PointsForTie": 3, "PointsForLoss": 1}, data)

        a, b = Client(api, catalog, work), Client(api, catalog, work)
        check("new player records its versions", (a.model["m_createdLogicVersion"], a.model["m_createdDataVersion"],
                                                  a.model["m_modelID"]) == ("1.0.0", "2026_12_28", a.id), a.state)
        status, reply = api.call("GET", f"/players/{a.id}", token=b.token)
        check("another player's token is refused", status == 401, reply)

        # ---- match 1, logic 1.0.0 + standard data: fool's mate, black (b) wins ----
        api.call("POST", f"/players/{a.id}/matchmaking", token=a.token)
        status, reply = api.call("POST", f"/players/{b.id}/matchmaking", token=b.token)
        a.receive(), b.receive()
        match1 = reply["matchId"]
        check("first in the queue plays white", a.model_match(match1)["whiteStarterUID"] == a.id, a.state)

        status, reply = b.post_move(match1, {"ply": 0, "whiteTurn": True, "moverIndex": 12, "targetIndex": 28, "promotionType": 5})
        check("a player cannot send the other color's move", status == 403, reply)
        status, reply = a.post_move(match1, {"ply": 0, "whiteTurn": True, "moverIndex": 0, "targetIndex": 16, "promotionType": 5})
        check("an illegal move is refused by the server's copy of the match", status == 422
              and reply["status"] == "illegal_move", reply)

        for mover, (frm, to) in zip([a, b, a, b], [(13, 21), (52, 36), (14, 30), (59, 31)]):
            mover.move(match1, frm, to)
            (b if mover is a else a).receive()
        check("checkmate ends match 1 on both copies", a.model_match(match1) is None and b.model_match(match1) is None)
        check("points with standard data (win 3, loss 0)", (a.model["m_totalPoints"], b.model["m_totalPoints"]) == (0, 3))
        check("the server's copy of match 1 has the result", service.storage.get_match(match1)["result"] == "black")
        status, reply = a.post_move(match1, {"ply": 4, "whiteTurn": True, "moverIndex": 12, "targetIndex": 20, "promotionType": 5})
        check("no move after the end", status == 409 and reply["status"] == "match_finished", reply)

        for c in (a, b):
            status, reply = c.sync()
            check(f"sync of player {c.id}", status == 200 and reply["status"] == "ok", reply)

        # ---- both switch to 2.0.0 + new data; the batch continues on the new binary after the switch ----
        for c in (a, b):
            c.issue("SelectDataAndVersion", m_data="2026_12_29", m_version="2.0.0")
            c.issue("ApplyMoveToMatchCommand", m_matchUID=match1, m_ply=0, m_whiteTurn=True, m_moverIndex=12,
                    m_targetIndex=28, m_promotionType=5)  # match 1 is over: this fails and changes nothing
        commands_sent = len(a.pending)
        status, reply = a.sync()
        check("sync with SelectDataAndVersion in the middle", status == 200 and reply["logicVersion"] == "2.0.0"
              and reply["dataVersion"] == "2026_12_29", reply)
        status, reply = b.sync()
        check("sync of the other player", status == 200, reply)

        # ---- match 2, logic 2.0.0 + new data ----
        api.call("POST", f"/players/{a.id}/matchmaking", token=a.token)
        status, reply = api.call("POST", f"/players/{b.id}/matchmaking", token=b.token)
        a.receive(), b.receive()
        match2 = reply["matchId"]
        check("match 2 is on the players' versions", (service.storage.get_match(match2)["logic_version"],
              service.storage.get_match(match2)["data_version"]) == ("2.0.0", "2026_12_29"))

        # the new data forbids the pawn's 2 cell move: the command fails (and is still part of the ledger)
        a.move(match2, 12, 28, send=False)
        check("2 cell pawn move refused by the new data", a.model_match(match2)["chess"]["totalMoves"] == 0)

        # logic 2.0.0 has no check: black ignores Qh5+ and white takes the king
        for mover, (frm, to) in zip([a, b, a, b, a], [(12, 20), (53, 45), (3, 39), (48, 40), (39, 60)]):
            mover.move(match2, frm, to)
            (b if mover is a else a).receive()
        check("taking the king ends match 2", a.model_match(match2) is None and b.model_match(match2) is None)
        check("points with the new data (win 5, loss 1)", (a.model["m_totalPoints"], b.model["m_totalPoints"]) == (5, 4),
              (a.model["m_totalPoints"], b.model["m_totalPoints"]))
        check("the server's copy of match 2 has the result", service.storage.get_match(match2)["result"] == "white")
        for c in (a, b):
            status, reply = c.sync()
            check(f"sync of match 2 for player {c.id}", status == 200, reply)
        stored = service.storage.get_player(a.id)
        check("stored state is the client's", stored["state"] == a.state)
        check("created versions kept after the switch", (stored["created_logic_version"], stored["logic_version"])
              == ("1.0.0", "2.0.0") and a.model["m_createdDataVersion"] == "2026_12_28")
        check("every command is stored", service.storage.command_count(a.id) == a.model["m_totalCommandsExecuted"])
        check("batch had commands on both versions", commands_sent == 2)

        # ---- resend and cheating ----
        old = {"m_modelID": a.id, "m_timestamp": int(time.time()), "m_sequenceNumber": 0,
               "m_commandID": "SelectDataAndVersion", "m_data": "2026_12_29", "m_version": "2.0.0"}
        status, reply = api.call("POST", f"/players/{a.id}/sync", {"commands": [old], "state": a.state}, a.token)
        check("a resent command is out of order, not a desync", status == 409 and reply["status"] == "out_of_order", reply)

        status, reply = api.call("POST", f"/players/{a.id}/sync", {"commands": [{**old, "m_sequenceNumber": a.model[
            "m_totalCommandsExecuted"], "m_version": "9.9.9"}], "state": a.state}, a.token)
        check("switching to a version the server does not have is refused", status == 409
              and reply["status"] == "unknown_version", reply)

        c = Client(api, catalog, work)
        c.issue("PlayerInitiateMatchCommand", m_matchUID=999, m_enemyUID=a.id, m_whiteStarterUID=c.id)
        cheat = c.model
        cheat["m_totalPoints"] = 1000
        status, reply = c.sync(json.dumps(cheat, separators=(",", ":")))
        check("tampered state is a desync", status == 409 and reply["status"] == "desync", reply)
        status, reply = c.sync()
        check("flagged player cannot sync", status == 403 and reply["status"] == "flagged", reply)
        check("flagged player keeps the last good state", service.storage.get_player(c.id)["seq"] == 0)

        d = Client(api, catalog, work)
        d.issue("PlayerInitiateMatchCommand", m_matchUID=5, m_enemyUID=a.id, m_whiteStarterUID=d.id)
        d.pending[0]["m_extra"] = 1
        status, reply = d.sync()
        check("command with an unknown field is a desync", status == 409 and "unknown" in reply.get("reason", ""), reply)

        # ---- outside facts: matches and opponent moves must be the server's ----
        e = Client(api, catalog, work)
        e.issue("PlayerInitiateMatchCommand", m_matchUID=match2, m_enemyUID=a.id, m_whiteStarterUID=e.id)
        status, reply = e.sync()
        check("a match the player is not in is a desync", status == 409 and reply["status"] == "desync", reply)

        f, g = Client(api, catalog, work), Client(api, catalog, work)
        status, reply = api.call("POST", f"/players/{a.id}/matchmaking", token=a.token)
        api.call("POST", f"/players/{f.id}/matchmaking", token=f.token)
        status, reply = api.call("GET", f"/players/{a.id}/inbox", token=a.token)
        check("players on other versions are not paired", reply["messages"] == [], reply)
        api.call("DELETE", f"/players/{a.id}/matchmaking", token=a.token)
        status, reply = api.call("POST", f"/players/{g.id}/matchmaking", token=g.token)
        f.receive(), g.receive()
        match3 = reply["matchId"]
        check("f plays white in match 3", f.model_match(match3)["whiteStarterUID"] == f.id)

        f.move(match3, 12, 28)
        g.receive()
        status, reply = f.post_move(match3, {"ply": 0, "whiteTurn": True, "moverIndex": 12, "targetIndex": 28, "promotionType": 5})
        check("a resent move is refused by its ply", status == 409 and reply["status"] == "wrong_ply" and reply["plies"] == 1, reply)

        black_move = g.move(match3, 52, 36, send=False)
        status, reply = g.sync()
        check("an own move that was not posted is not a desync", status == 409 and reply["status"] == "move_not_posted", reply)
        status, reply = g.post_move(match3, black_move)
        check("posting it", status == 200, reply)
        status, reply = g.sync()
        check("then the sync is accepted", status == 200, reply)

        # f makes up black's reply instead of receiving the real one
        f.issue("ApplyMoveToMatchCommand", m_matchUID=match3, m_ply=1, m_whiteTurn=False, m_moverIndex=51,
                m_targetIndex=35, m_promotionType=5)
        status, reply = f.sync()
        check("a made-up opponent move is a desync", status == 409 and reply["status"] == "desync"
              and "differs" in reply["reason"], reply)

        h = Client(api, catalog, work)
        api.call("POST", f"/players/{h.id}/matchmaking", token=h.token)
        status, reply = api.call("POST", f"/players/{g.id}/matchmaking", token=g.token)
        h.receive(), g.receive()
        match4 = reply["matchId"]
        h.move(match4, 12, 28)
        h.issue("ApplyMoveToMatchCommand", m_matchUID=match4, m_ply=1, m_whiteTurn=False, m_moverIndex=52,
                m_targetIndex=36, m_promotionType=5)
        status, reply = h.sync()
        check("an opponent move that was never made is a desync", status == 409 and "never made" in reply.get("reason", ""), reply)

        # a finished match started again would replay its moves and give its points again
        a.issue("PlayerInitiateMatchCommand", m_matchUID=match2, m_enemyUID=b.id, m_whiteStarterUID=a.id)
        status, reply = a.sync()
        check("starting a match again is a desync", status == 409 and "already" in reply.get("reason", ""), reply)
        status, reply = api.call("POST", f"/players/{a.id}/matchmaking", token=a.token)
        check("a flagged player cannot matchmake", status == 403, reply)
    finally:
        server.shutdown()
        workers.stop()

    print("\n" + (f"{len(FAILURES)} FAILED" if FAILURES else "ALL PASSED"))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
