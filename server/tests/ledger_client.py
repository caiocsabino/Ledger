"""A game client for the tests, talking to the real server over HTTP.

Like a game, it runs every command locally first (with the same binaries, built natively here), caches the
commands and syncs them later. The network can lose requests and replies (`Api(loss=...)`): the client then
recovers the way a real one has to, from the server's records:

    sync lost        resend: an `out_of_order` reply says which commands the server already has
    move post lost   resend: a `wrong_ply` (or, if that move ended the game, `match_finished`) reply plus the
                     server's move at that ply says if it was ours
    matchmaking lost resend with the same requestId: the server queues it once
    inbox lost       messages are only a wake-up: matches and moves are read from GET .../matches
"""

import json
import os
import random
import sys
import threading
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(REPO, "server"))

from ledger_server.builder import build          # noqa: E402
from ledger_server.workers import WorkerPool     # noqa: E402

NO_TIME_LIMIT = 2 ** 64 - 2
QUEEN = 5


class Lost(Exception):
    """The request or its reply was lost on the way."""


class Stats:
    def __init__(self):
        self.lock, self.counts = threading.Lock(), {}

    def add(self, name, n=1):
        with self.lock:
            self.counts[name] = self.counts.get(name, 0) + n


class Api:
    def __init__(self, base, loss=0.0, seed=None, stats=None):
        self.base, self.loss, self.rng, self.stats = base, loss, random.Random(seed), stats or Stats()

    def call(self, method, path, body=None, token=None, lossy=True):
        lossy = lossy and self.loss > 0
        if lossy and self.rng.random() < self.loss / 2:
            self.stats.add("lost requests")
            raise Lost("request lost")
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                status, payload = response.status, json.loads(response.read())
        except urllib.error.HTTPError as e:
            status, payload = e.code, json.loads(e.read() or b"{}")
        self.stats.add("requests")
        if lossy and self.rng.random() < self.loss / 2:
            self.stats.add("lost replies")
            raise Lost("reply lost")
        return status, payload


class Admin:
    def __init__(self, base, token):
        self.api, self.token = Api(base), token

    def player(self, player_id):
        status, reply = self.api.call("GET", f"/admin/players/{player_id}", token=self.token)
        assert status == 200, reply
        return reply

    def replay(self, player_id):
        status, reply = self.api.call("POST", f"/admin/players/{player_id}/replay", token=self.token)
        assert status == 200, reply
        return reply


class LocalGame:
    """The game binaries on this machine (what the game client embeds), used through their sockets."""

    def __init__(self, build_dir=None, workers=4):
        build_dir = build_dir or os.environ.get("LEDGER_TEST_BUILD_DIR") or os.path.join(REPO, "build", "test-client")
        self.catalog = build(REPO, os.path.join(REPO, "chess"), build_dir, log=lambda *_: None)
        assert not self.catalog.errors, self.catalog.errors
        self.pool = WorkerPool(self.catalog, workers)

    def new_player(self, logic, data, player_id):
        reply = self.pool.new_player(logic, data, player_id)
        assert reply["ok"], reply
        return reply["playerModel"]

    def run(self, state, commands):
        """Applies commands like the server does (following SelectDataAndVersion). Returns (state, executed flags)."""
        executed = []
        while True:
            model = json.loads(state)
            reply = self.pool.simulate(model["m_logicVersion"], model["m_dataVersion"], state, commands, NO_TIME_LIMIT)
            assert reply["ok"], reply
            state, executed = reply["playerModel"], executed + reply["executed"]
            commands = commands[reply["applied"]:]
            if not commands:
                return state, executed

    def stop(self):
        self.pool.stop()


def command(model, command_id, timestamp, **fields):
    return {"m_modelID": model["m_modelID"], "m_timestamp": timestamp, "m_sequenceNumber": model["m_totalCommandsExecuted"],
            "m_commandID": command_id, **fields}


def match_of(model, match_id):
    for entry in model["m_ongoingMatches"]:
        if entry["key"] == match_id:
            return entry["value"]
    return None


class Client:
    """One player. Not thread safe: one thread drives one client."""

    def __init__(self, api, game, clock=None):
        self.api, self.game = api, game
        self.clock = clock or (lambda: int(__import__("time").time()))
        status, reply = api.call("POST", "/players", lossy=False)
        assert status == 200, reply
        self.id, self.token, self.state = reply["playerId"], reply["token"], reply["state"]
        self.initial_state = self.state
        self.pending = []           # commands run locally, not synced yet
        self.started = set()        # matches this client started (a finished one must never be started again)
        self.timestamp = 0

    # ---- local ----

    @property
    def model(self):
        return json.loads(self.state)

    def issue(self, command_id, **fields):
        """Runs one command locally and caches it. Returns True if it executed."""
        self.timestamp = max(self.timestamp, self.clock())
        cmd = command(self.model, command_id, self.timestamp, **fields)
        self.state, executed = self.game.run(self.state, [cmd])
        self.pending.append(cmd)
        return executed[0]

    def match(self, match_id):
        return match_of(self.model, match_id)

    def ongoing(self):
        return {entry["key"]: entry["value"] for entry in self.model["m_ongoingMatches"]}

    def is_white(self, match_id):
        return self.match(match_id)["whiteStarterUID"] == self.id

    def my_turn(self, match_id):
        match = self.match(match_id)
        return match is not None and (match["plies"] % 2 == 0) == (match["whiteStarterUID"] == self.id)

    # ---- network, with retries ----

    def call(self, method, path, body=None):
        while True:
            try:
                return self.api.call(method, path, body, self.token)
            except Lost:
                continue

    def sync(self, state=None):
        """Sends the cached commands. Returns (status, reply); after a lost reply, resends only what the server lacks."""
        status, reply = 200, {"status": "nothing to sync"}
        while self.pending:
            try:
                status, reply = self.api.call("POST", f"/players/{self.id}/sync",
                                              {"commands": self.pending, "state": state or self.state}, self.token)
            except Lost:
                continue
            if status == 200:
                self.pending = []
            elif status == 409 and reply.get("status") == "out_of_order" and reply["serverSequence"] > self.pending[0]["m_sequenceNumber"]:
                # the reply to an earlier sync was lost but the server stored it: drop what it already has
                self.pending = [c for c in self.pending if c["m_sequenceNumber"] >= reply["serverSequence"]]
                self.api.stats.add("syncs recovered")
                if not self.pending:
                    return 200, {"status": "ok", "recovered": True}
            else:
                return status, reply
        return status, reply

    def request_match(self):
        request_id = uuid.uuid4().hex
        return self.call("POST", f"/players/{self.id}/matchmaking", {"requestId": request_id})

    def server_matches(self):
        status, reply = self.call("GET", f"/players/{self.id}/matches")
        assert status == 200, reply
        return reply["matches"]

    def server_match(self, match_id, from_ply=0):
        status, reply = self.call("GET", f"/players/{self.id}/matches/{match_id}?from={from_ply}")
        assert status == 200, reply
        return reply

    def wait(self, seconds=1):
        """Long poll the inbox; the messages only say "look again", the content comes from the match endpoints."""
        self.call("GET", f"/players/{self.id}/inbox?wait={seconds}")

    def post_move(self, match_id, body):
        """Posts a move until the server answers. A lost reply is detected by finding our move at that ply."""
        while True:
            try:
                status, reply = self.api.call("POST", f"/players/{self.id}/matches/{match_id}/moves", body, self.token)
            except Lost:
                continue
            taken = (reply.get("status") == "wrong_ply" and reply["plies"] > body["ply"]) or reply.get("status") == "match_finished"
            if status == 409 and taken:
                moves = self.server_match(match_id, body["ply"])["moves"]
                if moves and all(moves[0][k] == body[k] for k in ("whiteTurn", "moverIndex", "targetIndex", "promotionType")):
                    self.api.stats.add("moves recovered")
                    return 200, {"status": "accepted", "recovered": True}
            return status, reply

    # ---- playing ----

    def start(self, info):
        """Starts a match the server created (from GET .../matches or a match message)."""
        ok = self.issue("PlayerInitiateMatchCommand", m_matchUID=info["matchId"], m_enemyUID=info["enemyUID"],
                        m_whiteStarterUID=info["whiteStarterUID"])
        assert ok, f"player {self.id} could not start match {info['matchId']}"
        self.started.add(info["matchId"])

    def catch_up(self):
        """Starts new matches and applies the opponents' moves this client missed. Returns the moves applied."""
        applied = []
        for info in self.server_matches():
            if info["matchId"] not in self.started and info["result"] == "ongoing":
                self.start(info)
        for match_id, match in self.ongoing().items():
            for move in self.server_match(match_id, match["plies"])["moves"]:
                ok = self.issue("ApplyMoveToMatchCommand", m_matchUID=match_id, m_ply=move["ply"], m_whiteTurn=move["whiteTurn"],
                                m_moverIndex=move["moverIndex"], m_targetIndex=move["targetIndex"],
                                m_promotionType=move["promotionType"])
                assert ok, f"player {self.id}: the server's move {move} does not apply locally"
                applied.append((match_id, move))
        return applied

    def move(self, match_id, mover, target, promotion=QUEEN, send=True):
        """Applies the move locally, then posts it. Returns (executed locally, post reply or None, the move)."""
        match = self.match(match_id)
        white, ply = match["whiteStarterUID"] == self.id, match["plies"]
        body = {"ply": ply, "whiteTurn": white, "moverIndex": mover, "targetIndex": target, "promotionType": promotion}
        ok = self.issue("ApplyMoveToMatchCommand", m_matchUID=match_id, m_ply=ply, m_whiteTurn=white, m_moverIndex=mover,
                        m_targetIndex=target, m_promotionType=promotion)
        posted = self.post_move(match_id, body) if send and ok else None
        return ok, posted, body
