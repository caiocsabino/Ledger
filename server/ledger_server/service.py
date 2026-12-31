"""What the server does, without HTTP: create players, sign in from any device, verify and replay syncs, matchmaking
and refereeing multiplayer sessions, and the admin tools (replay, recovery). Nothing here knows the game: its rules
are in the workers (generated from the game's LRL), and game.py checks the framework's session commands."""

import hashlib
import json
import secrets
import time

from . import game
from .builder import version_key
from .identity import Identities, IdentityError, normalize_email
from .storage import sequence_of
from .workers import BinaryError

MAX_COMMANDS_PER_SYNC = 10000
MAX_LABEL = 64
REPLAY_CHUNK = 5000          # commands per worker request when replaying a whole history
NO_TIME_LIMIT = 2 ** 64 - 2  # a replay accepts the timestamps the syncs already accepted


class ServiceError(Exception):
    def __init__(self, status, body):
        super().__init__(body)
        self.status, self.body = status, body


class GameService:
    def __init__(self, catalog, workers, storage, cache, new_player_logic=None, new_player_data=None, max_clock_skew=300,
                 identities=None, log=print):
        self.catalog, self.workers, self.storage, self.cache, self.log = catalog, workers, storage, cache, log
        self.identities = identities or Identities()
        self.new_player_logic = new_player_logic or catalog.latest_logic
        # A/B test: {data version: weight}; by default every new player gets the newest data
        self.new_player_data = new_player_data or {catalog.data_versions[-1]: 1}
        self.max_clock_skew = max_clock_skew
        for data in self.new_player_data:
            if not catalog.has(self.new_player_logic, data):
                raise RuntimeError(f"no worker for new players: logic {self.new_player_logic} + data {data}")

    def versions(self):
        return {"logicVersions": self.catalog.logic_versions, "dataVersions": self.catalog.data_versions,
                "latestLogicVersion": self.catalog.latest_logic,
                "runtime": self.catalog.runtime, "workers": sorted(f"{l}/{d}" for l, d in self.catalog.workers)}

    def data(self, data_version):
        if data_version not in self.catalog.data_versions:
            raise ServiceError(404, {"error": "unknown data version"})
        return self.catalog.data_json(data_version)

    # ---- players ----

    def _pick_data(self, player_id):
        """Deterministic weighted pick, so a player always lands in the same A/B group."""
        total = sum(self.new_player_data.values())
        point = int(hashlib.sha256(str(player_id).encode()).hexdigest(), 16) % total
        for data, weight in sorted(self.new_player_data.items()):
            if point < weight:
                return data
            point -= weight

    @staticmethod
    def _label(label):
        if label is None:
            return ""
        if not isinstance(label, str) or len(label) > MAX_LABEL:
            raise ServiceError(400, {"error": f"device must be a string of at most {MAX_LABEL} characters"})
        return label

    def _new_session(self, player_id, label, origin):
        token = secrets.token_urlsafe(32)
        session_id = self.storage.create_session(player_id, token, label, origin)
        self.cache.start_inbox(player_id, session_id)
        return {"token": token, "sessionId": session_id}

    def create_player(self, label=None, origin="created"):
        label = self._label(label)
        player_id = self.storage.reserve_player_id()
        logic, data = self.new_player_logic, self._pick_data(player_id)
        try:
            reply = self.workers.new_player(logic, data, player_id)
            if not reply.get("ok"):
                raise BinaryError(reply.get("error"))
        except Exception:
            self.storage.delete_player(player_id)
            raise
        self.storage.finish_player(player_id, logic, data, reply["playerModel"])
        return {"playerId": player_id, **self._new_session(player_id, label, origin), "logicVersion": logic, "dataVersion": data,
                "state": reply["playerModel"], "data": json.loads(self.catalog.data_json(data))}

    def authenticate(self, player_id, token):
        """The session id of this token, if it is a live session of this player."""
        return self.storage.authenticate(player_id, token)

    def _player(self, player_id):
        player = self.cache.get_player(player_id) or self.storage.get_player(player_id)
        if player is None:
            raise ServiceError(404, {"error": "unknown player"})
        return player

    def player_info(self, player_id):
        player = self._player(player_id)
        return {"playerId": player_id, "state": player["state"], "sequence": player["seq"], "flagged": bool(player["flagged"]),
                "createdLogicVersion": player["created_logic_version"], "createdDataVersion": player["created_data_version"],
                "logicVersion": player["logic_version"], "dataVersion": player["data_version"],
                **self._available(player)}

    def _available(self, player):
        """What the client should switch to with a SelectDataAndVersion command, when it differs from now."""
        return {"availableLogicVersion": self.catalog.latest_logic, "availableDataVersion": player["assigned_data_version"]}

    # ---- signing in from any device ----
    # A device without a token signs in with an identity linked to the player (POST /auth/login) and gets its own
    # session. It then loads the stored state (GET /players/<id>) and goes on from there: the sequence numbers make
    # sure only one device's commands are accepted for each position, the other one gets out_of_order and reloads.

    def _identity(self, provider, credential):
        if not isinstance(provider, str):
            raise ServiceError(400, {"error": "expected a provider"})
        try:
            return self.identities.verify(provider, credential)
        except IdentityError as e:
            raise ServiceError(e.status, {"status": "identity_refused", "reason": e.reason})

    def providers(self):
        return {"providers": self.identities.names()}

    def email_code(self, email):
        try:
            return self.identities.get("email").send_code(email)
        except IdentityError as e:
            raise ServiceError(e.status, {"status": "identity_refused", "reason": e.reason})

    def login(self, provider, credential, label=None, create=False):
        """A new session for the player linked to this identity. With create, a player is made and linked when
        the identity has none (the first sign-in on a fresh install)."""
        label = self._label(label)
        identity = self._identity(provider, credential)
        player_id = self.storage.find_identity(identity.provider, identity.subject)
        if player_id is not None:
            session = self._new_session(player_id, label, "login:" + identity.provider)
            return {"status": "signed_in", "playerId": player_id, **session, **self.player_info(player_id)}
        if not create:
            raise ServiceError(404, {"status": "no_player", "reason": "no player is linked to this identity"})
        created = self.create_player(label, "login:" + identity.provider)
        result = self.storage.link_identity(created["playerId"], identity.provider, identity.subject, identity.display)
        if result == "taken":
            # another device signed in with the same new identity at the same moment: use its player
            self.storage.delete_player(created["playerId"])
            return self.login(provider, credential, label, create=False)
        self.log(f"[auth] player {created['playerId']} created by {identity.provider} sign-in")
        return {"status": "created", **created}

    def link_identity(self, player_id, provider, credential):
        """Links an identity the player proves to have, so other devices can sign in to this player with it."""
        self._player(player_id)
        identity = self._identity(provider, credential)
        result = self.storage.link_identity(player_id, identity.provider, identity.subject, identity.display)
        if result == "taken":
            raise ServiceError(409, {"status": "identity_taken", "reason": "this identity signs in to another player"})
        if result == "provider_taken":
            raise ServiceError(409, {"status": "provider_taken",
                                     "reason": f"this player already has a {identity.provider} identity: unlink it first"})
        return {"status": result, "provider": identity.provider, "display": identity.display}

    def unlink_identity(self, player_id, provider):
        if not self.storage.unlink_identity(player_id, provider):
            raise ServiceError(404, {"error": f"no {provider} identity on this player"})
        return {"status": "unlinked", "provider": provider}

    def player_identities(self, player_id):
        return {"identities": [{"provider": i["provider"], "display": i["display"], "createdAt": i["created_at"]}
                               for i in self.storage.identities(player_id)]}

    def sessions(self, player_id, current):
        return {"sessions": [{"sessionId": x["id"], "device": x["label"], "origin": x["origin"], "createdAt": x["created_at"],
                              "lastSeenAt": x["last_seen_at"], "current": x["id"] == current}
                             for x in self.storage.sessions(player_id)]}

    def revoke_session(self, player_id, session_id, current):
        """Signs a device out (session_id), or every device but the current one (session_id None)."""
        if session_id is None:
            return {"status": "revoked", "count": self.storage.revoke_sessions(player_id, keep_id=current)}
        if not self.storage.revoke_sessions(player_id, session_id=session_id):
            raise ServiceError(404, {"error": "no such session"})
        self.cache.drop_inbox_cursor(session_id)
        return {"status": "revoked", "count": 1}

    # ---- running commands through the workers ----

    def _run(self, state, logic, data, commands, max_timestamp):
        """Applies the commands in order, moving to the next worker after every SelectDataAndVersion.

        Returns (state, logic, data, executed commands, error or None). The state is where the commands stopped.
        Raises ServiceError when a command switches to a version this server cannot run (not the player's fault)."""
        executed, remaining = [], commands
        while True:
            if not self.catalog.has(logic, data):
                raise ServiceError(503, {"error": f"logic {logic} with data {data} is not available"})
            reply = self.workers.simulate(logic, data, state, remaining[:REPLAY_CHUNK], max_timestamp)
            state = reply.get("playerModel") or state
            if not reply.get("ok"):
                return state, logic, data, executed, reply.get("error", "simulation failed")
            executed += [c for c, ok in zip(remaining, reply["executed"]) if ok]
            remaining = remaining[reply["applied"]:]
            target = reply.get("switchTo")
            if target:
                # SelectDataAndVersion: the state is saved by this worker, the next one continues the rest
                new_logic, new_data = target["version"], target["data"]
                if not self.catalog.has(new_logic, new_data):
                    raise ServiceError(409, {"status": "unknown_version", "logicVersion": new_logic, "dataVersion": new_data})
                if version_key(new_logic) < version_key(logic):
                    raise ServiceError(409, {"status": "logic_downgrade", "logicVersion": new_logic})
                logic, data = new_logic, new_data
            if not remaining:
                return state, logic, data, executed, None

    # ---- syncs ----

    def _out_of_order(self, player_id, server_seq, first_seq, session_id):
        """A resend after a lost reply, a gap, or another device of the player synced first. sameDevice tells the
        client which: true when every command the server has from first_seq on came from this session (drop those
        and send the rest), false when another device sent some (reload the stored state, the local commands are
        built on another history)."""
        body = {"status": "out_of_order", "serverSequence": server_seq}
        if session_id is not None and first_seq < server_seq:
            body["sameDevice"] = self.storage.synced_by(player_id, first_seq, server_seq) == {session_id}
        return ServiceError(409, body)

    def sync(self, player_id, commands, client_state, session_id=None):
        if not isinstance(commands, list) or not isinstance(client_state, str):
            raise ServiceError(400, {"error": "expected {\"commands\": [...], \"state\": \"<player model json>\"}"})
        if not commands:
            raise ServiceError(400, {"error": "no commands"})
        if len(commands) > MAX_COMMANDS_PER_SYNC:
            raise ServiceError(413, {"error": f"at most {MAX_COMMANDS_PER_SYNC} commands per sync"})
        for i, command in enumerate(commands):
            if not isinstance(command, dict) or type(command.get("m_sequenceNumber")) is not int:
                raise ServiceError(400, {"error": f"command {i} needs an integer m_sequenceNumber"})

        with self.cache.player_lock(player_id):
            player = self._player(player_id)
            if player["flagged"]:
                raise ServiceError(403, {"status": "flagged", "reason": player["flag_reason"]})

            # commands must continue exactly where the stored state stopped (a resend or a gap is not a desync)
            seq = player["seq"]
            if [c["m_sequenceNumber"] for c in commands] != list(range(seq, seq + len(commands))):
                raise self._out_of_order(player_id, seq, commands[0]["m_sequenceNumber"], session_id)

            # only the new commands are simulated, from the last verified state
            state, logic, data, executed, reason = self._run(
                player["state"], player["logic_version"], player["data_version"], commands, int(time.time()) + self.max_clock_skew)

            # commands with facts from outside the player must match the server's records (sessions, posted actions)
            checks = game.CommandChecks(self.storage, player_id)
            for command in executed if reason is None else []:
                problem = checks.check(command)
                if problem is None:
                    continue
                status, reason = problem
                if status != "desync":
                    raise ServiceError(409, {"status": status, "reason": reason})
                break

            if reason is None and state != client_state:
                reason = "state mismatch"

            self.cache.drop_player(player_id)
            if reason is not None:
                self.storage.flag_desync(player_id, seq, reason, commands, client_state, state, session_id)
                self.log(f"[sync] player {player_id} flagged: {reason}")
                raise ServiceError(409, {"status": "desync", "reason": reason})

            if not self.storage.commit_sync(player_id, seq, logic, data, state, commands, checks.joined, session_id):
                raise self._out_of_order(player_id, self.storage.get_player(player_id)["seq"], seq, session_id)
            player.update(state=state, logic_version=logic, data_version=data, seq=sequence_of(state))
            self.cache.set_player(player)
            return {"status": "ok", "sequence": player["seq"], "logicVersion": logic, "dataVersion": data, **self._available(player)}

    # ---- replay (admin) ----

    def replay(self, player_id):
        """Rebuilds the player from its creation with every stored command and compares it with the stored state.

        Changes nothing. It fails if a worker or data version the player used is gone, or if an old version's
        logic or data changed after it was published: published versions must never change."""
        started = time.time()
        try:
            player, commands = self.storage.history(player_id)
        except ValueError as e:  # a gap or a damaged batch in the stored commands
            return {"playerId": player_id, "status": "failed", "reason": str(e)}
        if player is None:
            raise ServiceError(404, {"error": "unknown player"})
        logic, data = player["created_logic_version"], player["created_data_version"]
        report = {"playerId": player_id, "commands": len(commands), "createdLogicVersion": logic, "createdDataVersion": data,
                  "storedSequence": player["seq"], "flagged": bool(player["flagged"])}

        reply = self.workers.new_player(logic, data, player_id)
        if not reply.get("ok"):
            return {**report, "status": "failed", "reason": f"creating the player: {reply.get('error')}"}
        try:
            state, logic, data, _, error = self._run(reply["playerModel"], logic, data, commands, NO_TIME_LIMIT)
        except ServiceError as e:
            return {**report, "status": "failed", "reason": e.body}
        report.update(logicVersion=logic, dataVersion=data, durationMs=int((time.time() - started) * 1000))
        if error is not None:
            return {**report, "status": "failed", "reason": error}
        if (state, logic, data) != (player["state"], player["logic_version"], player["data_version"]):
            return {**report, "status": "mismatch", "reason": "the replayed state differs from the stored state"}
        return {**report, "status": "ok", "sequence": sequence_of(state)}

    def _stored_player(self, player_id):
        player = self.storage.get_player(player_id)
        if player is None:
            raise ServiceError(404, {"error": "unknown player"})
        return player

    def admin_player(self, player_id):
        player = self._stored_player(player_id)
        return {"playerId": player_id, "flagged": bool(player["flagged"]), "flagReason": player["flag_reason"],
                "sequence": player["seq"], "logicVersion": player["logic_version"], "dataVersion": player["data_version"],
                "createdLogicVersion": player["created_logic_version"], "createdDataVersion": player["created_data_version"],
                "state": player["state"], "storage": self.storage.storage_stats(player_id),
                "sessions": self.storage.sessions(player_id, include_revoked=True),
                "identities": self.storage.identities(player_id), "adminActions": self.storage.admin_actions(player_id)}

    # ---- recovery (admin): the player lost every device and every identity ----

    def recover(self, player_id, body):
        """A new session for the player, for support to hand over, optionally signing every other device out
        (a lost or stolen device). The stored state is the verified one: the new device loads it and goes on."""
        body = body if isinstance(body, dict) else {}
        reason, revoke = body.get("reason"), body.get("revokeSessions", True)
        if not isinstance(reason, str) or not reason.strip():
            raise ServiceError(400, {"error": "a recovery needs a reason (it is kept in the audit log)"})
        if not isinstance(revoke, bool):
            raise ServiceError(400, {"error": "revokeSessions must be true or false"})
        player = self._stored_player(player_id)
        revoked = self.storage.revoke_sessions(player_id) if revoke else 0
        session = self._new_session(player_id, self._label(body.get("device", "recovery")), "recovery")
        self.storage.log_admin(player_id, "recover", {"reason": reason, "sessionId": session["sessionId"], "revokedSessions": revoked})
        self.log(f"[admin] player {player_id} recovered ({reason}), {revoked} sessions revoked")
        return {"status": "recovered", "playerId": player_id, **session, "revokedSessions": revoked,
                "sequence": player["seq"], "state": player["state"]}

    def admin_link_identity(self, player_id, body):
        """Links an identity support has checked by other means (the player has no device to prove it from)."""
        body = body if isinstance(body, dict) else {}
        provider, subject, reason = body.get("provider"), body.get("subject"), body.get("reason")
        if not all(isinstance(v, str) and v for v in (provider, subject, reason)):
            raise ServiceError(400, {"error": "expected provider, subject and reason"})
        if provider == "email":
            try:
                subject = normalize_email(subject)
            except IdentityError as e:
                raise ServiceError(400, {"error": e.reason})
        self._stored_player(player_id)
        owner = self.storage.find_identity(provider, subject)
        if owner is not None and owner != player_id:
            raise ServiceError(409, {"status": "identity_taken", "playerId": owner})
        replace = body.get("replace", False) is True
        if replace and owner is None:
            self.storage.unlink_identity(player_id, provider)
        result = self.storage.link_identity(player_id, provider, subject, body.get("display") or (subject if provider == "email" else None))
        if result == "taken":  # linked to another player in the meantime
            raise ServiceError(409, {"status": "identity_taken", "playerId": self.storage.find_identity(provider, subject)})
        if result == "provider_taken":
            raise ServiceError(409, {"status": "provider_taken", "reason": "pass \"replace\": true to replace it"})
        self.storage.log_admin(player_id, "link_identity", {"provider": provider, "subject": subject, "reason": reason, "replace": replace})
        return {"status": result, "provider": provider}

    def admin_unlink_identity(self, player_id, provider, reason):
        if not isinstance(reason, str) or not reason.strip():
            raise ServiceError(400, {"error": "expected a reason"})
        if not self.storage.unlink_identity(player_id, provider):
            raise ServiceError(404, {"error": f"no {provider} identity on this player"})
        self.storage.log_admin(player_id, "unlink_identity", {"provider": provider, "reason": reason})
        return {"status": "unlinked", "provider": provider}

    def find_player(self, provider, subject):
        """Support: which player does this Apple id / Google id / email address sign in to?"""
        if provider == "email":
            try:
                subject = normalize_email(subject)
            except IdentityError as e:
                raise ServiceError(400, {"error": e.reason})
        player_id = self.storage.find_identity(provider, subject)
        if player_id is None:
            raise ServiceError(404, {"error": "no player has this identity"})
        return {"playerId": player_id, "provider": provider}

    # ---- matchmaking ----

    def _active_player(self, player_id):
        player = self._player(player_id)
        if player["flagged"]:
            raise ServiceError(403, {"status": "flagged", "reason": player["flag_reason"]})
        return player

    @staticmethod
    def _queue(player):
        return f"{player['logic_version']}/{player['data_version']}"

    def request_match(self, player_id, request_id=None):
        """Groups players on the same logic and data version as the server has them (sync a version switch first)
        into a multiplayer session with as many players as the game's referee has seats. The seats follow the queue
        order. With a request id, a resent request (its reply was lost) is not queued again."""
        player = self._active_player(player_id)
        logic, data = player["logic_version"], player["data_version"]
        seats = self.catalog.seats(logic, data)
        if seats < 1:
            raise ServiceError(404, {"error": f"logic {logic} has no multiplayer sessions"})
        if request_id is not None:
            if not isinstance(request_id, str) or not 0 < len(request_id) <= 64:
                raise ServiceError(400, {"error": "requestId must be a short string"})
            if not self.cache.first_request(player_id, request_id):
                return {"status": "already_requested"}
        queue = self._queue(player)
        self.cache.enqueue(player_id, queue)
        players = self.cache.pop_group(queue, seats)
        if players is None:
            return {"status": "waiting"}
        session_id = self.storage.create_mp_session(players, logic, data)
        for seat, member in enumerate(players):
            self.cache.push(member, {"type": "session", "sessionId": session_id, "players": players, "seat": seat,
                                     "logicVersion": logic, "dataVersion": data})
        self.log(f"[session] {session_id} on {queue}: {players}")
        return {"status": "matched", "sessionId": session_id, "players": players} if player_id in players else {"status": "waiting"}

    def cancel_match_request(self, player_id):
        self.cache.dequeue(player_id, self._queue(self._player(player_id)))
        return {"status": "cancelled"}

    # ---- multiplayer sessions: the server's copy is the truth, clients can always catch up from it ----

    @staticmethod
    def _session_info(session, player_id):
        seat = session["players"].index(player_id)
        return {"sessionId": session["id"], "players": session["players"], "seat": seat, "logicVersion": session["logic_version"],
                "dataVersion": session["data_version"], "actions": session["actions"], "result": session["result"],
                "joined": session["joined"][seat]}

    def _player_session(self, player_id, session_id):
        session = self.storage.get_mp_session(session_id)
        if session is None or player_id not in session["players"]:
            raise ServiceError(404, {"error": "unknown session"})
        return session

    def multiplayer_sessions(self, player_id):
        self._player(player_id)
        return {"sessions": [self._session_info(s, player_id) for s in self.storage.player_mp_sessions(player_id)]}

    def multiplayer_session(self, player_id, session_id, from_index=0):
        session = self._player_session(player_id, session_id)
        return {**self._session_info(session, player_id), "actionList": self.storage.mp_actions(session_id, from_index)}

    def post_action(self, player_id, session_id, body):
        """Checks an action (a session command with its header: m_modelID = the session, m_sequenceNumber = its index,
        m_timestamp) with the server's copy of the session and the game's referee, stores it, then tells every player
        of the session. The player applies it with an ApplySessionAction command (before posting it, or after)."""
        self._active_player(player_id)
        session = self._player_session(player_id, session_id)
        action = body.get("action") if isinstance(body, dict) else None
        if not isinstance(action, dict) or type(action.get("m_sequenceNumber")) is not int or type(action.get("m_timestamp")) is not int:
            raise ServiceError(400, {"error": "expected {\"action\": a session command with m_modelID, m_timestamp, m_sequenceNumber, m_commandID}"})
        if action.get("m_modelID") != session_id:
            raise ServiceError(400, {"error": "the action's m_modelID must be the session id"})
        if session["result"] != "ongoing":
            raise ServiceError(409, {"status": "session_finished", "result": session["result"]})
        index = action["m_sequenceNumber"]
        if index != session["actions"]:
            raise ServiceError(409, {"status": "wrong_index", "actions": session["actions"]})
        timestamp = action["m_timestamp"]
        if timestamp < session["last_action_ts"] or timestamp > int(time.time()) + self.max_clock_skew:
            raise ServiceError(422, {"status": "bad_timestamp", "lastActionTimestamp": session["last_action_ts"]})

        seat = session["players"].index(player_id)
        reply = self.workers.session_action(session["logic_version"], session["data_version"], session["state"], session_id, seat, action)
        if not reply.get("ok"):
            if str(reply.get("error", "")).startswith("invalid action"):
                raise ServiceError(400, {"status": "invalid_action", "reason": reply["error"]})
            raise BinaryError(reply.get("error"))
        if not reply["executed"]:
            reason = reply.get("reason")
            if reason == "finished":
                raise ServiceError(409, {"status": "session_finished", "result": reply["result"]})
            if reason == "not_allowed":
                raise ServiceError(403, {"status": "not_allowed", "reason": "the referee does not let this seat act now"})
            raise ServiceError(422, {"status": "illegal_action"})
        if not self.storage.add_mp_action(session_id, index, seat, player_id, reply["action"], timestamp, reply["session"], reply["result"]):
            raise ServiceError(409, {"status": "wrong_index", "actions": self.storage.get_mp_session(session_id)["actions"]})

        for member in session["players"]:
            self.cache.push(member, {"type": "action", "sessionId": session_id, "index": index, "seat": seat})
        if reply["result"] != "ongoing":
            self.log(f"[session] {session_id} finished: {reply['result']}")
        return {"status": "accepted", "index": index, "seat": seat, "result": reply["result"], "action": json.loads(reply["action"])}

    def inbox(self, player_id, session_id, wait_s, after=None):
        """Every device of the player reads every message (one cursor per session)."""
        messages, cursor = self.cache.read_inbox(player_id, session_id, wait_s, after)
        return {"messages": messages, "cursor": cursor}
