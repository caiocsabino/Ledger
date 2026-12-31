"""A game client for the tests, talking to the real server over HTTP.

Like a game, it runs every command locally first (with the same workers, built here from the game's generated code),
caches the commands and syncs them later. Multiplayer sessions are the framework's: the client joins a session the
server made (JoinSession) and applies every action of it, its own and the others', with ApplySessionAction; it posts
its own actions to the server, which checks them with its copy of the session and the game's referee. The network
can lose requests and replies (`Api(loss=...)`): the client then recovers the way a real one has to, from the
server's records:

    sync lost         resend: an `out_of_order` reply says which commands the server already has
                      (sameDevice false: another device of the player synced first, reload the stored state)
    action post lost  resend: a `wrong_index` (or, if that action ended the session, `session_finished`) reply plus
                      the server's action at that index says if it was ours
    matchmaking lost  resend with the same requestId: the server queues it once
    inbox lost        messages are only a wake-up: sessions and actions are read from GET .../multiplayer

The client itself knows no game; the helpers at the end (Chess) are the sample game's moves.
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
    """The game's workers on this machine (what the game client embeds), used through their sockets.
    LEDGER_TEST_CLIENT_RUNTIME picks their language (cpp, java, python; default cpp)."""

    def __init__(self, build_dir=None, workers=4, runtime=None, game_dir=None):
        build_dir = build_dir or os.environ.get("LEDGER_TEST_BUILD_DIR") or os.path.join(REPO, "build", "test-client")
        runtime = runtime or os.environ.get("LEDGER_TEST_CLIENT_RUNTIME", "cpp")
        game_dir = game_dir or os.environ.get("LEDGER_TEST_GAME_DIR") or os.path.join(REPO, "game_chess")
        self.catalog = build(REPO, game_dir, build_dir, runtime=runtime, log=lambda *_: None)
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


def session_of(model, session_id):
    """The player's copy of a session: {"id", "seat", "players", "model"}, or None (not joined, or over)."""
    for entry in model["m_sessions"]:
        if entry["id"] == session_id:
            return entry
    return None


class Client:
    """One device of one player. Not thread safe: one thread drives one client.

    Client(api, game) creates a player; Client.login(...) signs in to an existing one (another device)."""

    def __init__(self, api, game, clock=None, device=None, session=None):
        self.api, self.game = api, game
        self.clock = clock or (lambda: int(__import__("time").time()))
        if session is None:
            status, session = api.call("POST", "/players", {"device": device} if device else None, lossy=False)
            assert status == 200, session
        self.id, self.token, self.session_id, self.state = session["playerId"], session["token"], session["sessionId"], session["state"]
        self.device = device
        self.initial_state = self.state
        self.pending = []           # commands run locally, not synced yet
        self.joined = set()         # multiplayer sessions this client joined (a finished one must never be joined again)
        self.timestamp = 0
        if "sequence" in session:   # signed in to a player that may have played already
            self._adopt(session["state"])

    @classmethod
    def login(cls, api, game, provider, credential, device=None, create=False, clock=None):
        """Signs in on a new device. Returns (client or None, status, reply)."""
        status, reply = api.call("POST", "/auth/login", {"provider": provider, "credential": credential, "device": device,
                                                         "create": create}, lossy=False)
        if status != 200:
            return None, status, reply
        return cls(api, game, clock, device, reply), status, reply

    def _adopt(self, state):
        self.state, self.pending = state, []
        self.joined = set(self.sessions()) | {s["sessionId"] for s in self.server_sessions() if s["joined"]}

    def reload(self):
        """Drops the local commands and goes on from the server's state (another device synced first)."""
        status, reply = self.call("GET", f"/players/{self.id}")
        assert status == 200, reply
        self._adopt(reply["state"])
        self.api.stats.add("reloads")

    def resume(self):
        """What a device does when the player comes back to it: send what it has, and go on from the server's
        state if another device played in the meantime. Returns True if it reloaded."""
        status, reply = self.sync()
        if status == 409 and reply.get("status") == "out_of_order" and not reply.get("sameDevice", True):
            self.reload()
            return True
        assert status == 200, (status, reply)
        status, reply = self.call("GET", f"/players/{self.id}")
        assert status == 200, reply
        if reply["sequence"] != self.model["m_totalCommandsExecuted"]:
            self.reload()
            return True
        return False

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

    def session(self, session_id):
        return session_of(self.model, session_id)

    def sessions(self):
        """The sessions the player is in and that are not over: {id: entry}."""
        return {entry["id"]: entry for entry in self.model["m_sessions"]}

    def actions_applied(self, session_id):
        """How many actions of the session this copy has applied (the index of the next one)."""
        return self.session(session_id)["model"]["m_totalCommandsExecuted"]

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
            elif (status == 409 and reply.get("status") == "out_of_order" and reply["serverSequence"] > self.pending[0]["m_sequenceNumber"]
                  and reply.get("sameDevice", True)):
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

    def server_sessions(self):
        status, reply = self.call("GET", f"/players/{self.id}/multiplayer")
        assert status == 200, reply
        return reply["sessions"]

    def server_session(self, session_id, from_index=0):
        status, reply = self.call("GET", f"/players/{self.id}/multiplayer/{session_id}?from={from_index}")
        assert status == 200, reply
        return reply

    def wait(self, seconds=1):
        """Long poll the inbox; the messages only say "look again", the content comes from the multiplayer endpoints."""
        status, reply = self.call("GET", f"/players/{self.id}/inbox?wait={seconds}")
        return reply.get("messages", []) if status == 200 else []

    def post_action(self, session_id, action):
        """Posts an action until the server answers. A lost reply is detected by finding our action at its index."""
        index = action["m_sequenceNumber"]
        while True:
            try:
                status, reply = self.api.call("POST", f"/players/{self.id}/multiplayer/{session_id}/actions", {"action": action}, self.token)
            except Lost:
                continue
            taken = (reply.get("status") == "wrong_index" and reply["actions"] > index) or reply.get("status") == "session_finished"
            if status == 409 and taken:
                posted = self.server_session(session_id, index)["actionList"]
                if posted and posted[0]["index"] == index and posted[0]["action"] == action:
                    self.api.stats.add("actions recovered")
                    return 200, {"status": "accepted", "recovered": True}
            return status, reply

    # ---- multiplayer ----

    def join(self, info):
        """Joins a session the server created (from GET .../multiplayer or a session message)."""
        ok = self.issue("JoinSession", m_sessionID=info["sessionId"], m_players=info["players"])
        assert ok, f"player {self.id} could not join session {info['sessionId']}"
        self.joined.add(info["sessionId"])

    def catch_up(self):
        """Joins new sessions and applies the actions this client missed (the others', and its own posted from another
        device). Returns the actions applied as (session id, {"index", "seat", "action"}). A finished session the
        player never joined (another device played it and never synced) is joined and replayed too, or what it gave
        the player would be lost."""
        applied = []
        for info in self.server_sessions():
            if info["sessionId"] not in self.joined and (info["result"] == "ongoing" or not info["joined"]):
                self.join(info)
        for session_id in list(self.sessions()):
            for posted in self.server_session(session_id, self.actions_applied(session_id))["actionList"]:
                ok = self.issue("ApplySessionAction", m_sessionID=session_id, m_seat=posted["seat"], m_action=posted["action"])
                assert ok, f"player {self.id}: the server's action {posted} does not apply locally"
                applied.append((session_id, posted))
        return applied

    def action(self, session_id, command_id, **fields):
        """A session command for the next index of this client's copy of the session."""
        entry = self.session(session_id)
        self.timestamp = max(self.timestamp, self.clock(), entry["model"]["m_timestamp"])
        return {"m_modelID": session_id, "m_timestamp": self.timestamp, "m_sequenceNumber": entry["model"]["m_totalCommandsExecuted"],
                "m_commandID": command_id, **fields}

    def act(self, session_id, command_id, send=True, **fields):
        """Applies an action of this player's seat locally, then posts it. Returns (executed locally, post reply or None,
        the action)."""
        seat = self.session(session_id)["seat"]
        action = self.action(session_id, command_id, **fields)
        ok = self.issue("ApplySessionAction", m_sessionID=session_id, m_seat=seat, m_action=action)
        posted = self.post_action(session_id, action) if send and ok else None
        return ok, posted, action

    # ---- the sample game (game_chess): its session command and whose turn it is ----

    def move(self, session_id, mover, target, promotion=QUEEN, send=True):
        return self.act(session_id, "ChessMove", send, moverIndex=mover, targetIndex=target, promotionType=promotion)

    def chess_move(self, session_id, mover, target, promotion=QUEEN, index=None):
        """A ChessMove action for this client's copy of the session (or for `index`), not applied."""
        action = self.action(session_id, "ChessMove", moverIndex=mover, targetIndex=target, promotionType=promotion)
        return action if index is None else {**action, "m_sequenceNumber": index}

    def is_white(self, session_id):
        return self.session(session_id)["seat"] == 0

    def my_turn(self, session_id):
        entry = self.session(session_id)
        return entry is not None and entry["model"]["totalMoves"] % 2 == entry["seat"]
