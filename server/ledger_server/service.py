"""What the server does, without HTTP: create players, verify syncs, matchmaking and move relay."""

import hashlib
import json
import secrets
import time

from . import game
from .builder import version_key
from .storage import sequence_of
from .workers import BinaryError

MAX_COMMANDS_PER_SYNC = 10000


class ServiceError(Exception):
    def __init__(self, status, body):
        super().__init__(body)
        self.status, self.body = status, body


class GameService:
    def __init__(self, catalog, workers, storage, cache, new_player_logic=None, new_player_data=None, max_clock_skew=300, log=print):
        self.catalog, self.workers, self.storage, self.cache, self.log = catalog, workers, storage, cache, log
        self.new_player_logic = new_player_logic or catalog.latest_logic
        # A/B test: {data version: weight}; by default every new player gets the newest data
        self.new_player_data = new_player_data or {catalog.data_versions[-1]: 1}
        self.max_clock_skew = max_clock_skew
        for data in self.new_player_data:
            if not catalog.has(self.new_player_logic, data):
                raise RuntimeError(f"no binary for new players: logic {self.new_player_logic} + data {data}")

    def versions(self):
        return {"logicVersions": self.catalog.logic_versions, "dataVersions": self.catalog.data_versions,
                "latestLogicVersion": self.catalog.latest_logic,
                "binaries": sorted(f"{l}/{d}" for l, d in self.catalog.binaries)}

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

    def create_player(self):
        token = secrets.token_urlsafe(32)
        player_id = self.storage.reserve_player_id(token)
        logic, data = self.new_player_logic, self._pick_data(player_id)
        try:
            reply = self.workers.new_player(logic, data, player_id)
            if not reply.get("ok"):
                raise BinaryError(reply.get("error"))
        except Exception:
            self.storage.delete_player(player_id)
            raise
        self.storage.finish_player(player_id, logic, data, reply["playerModel"])
        return {"playerId": player_id, "token": token, "logicVersion": logic, "dataVersion": data,
                "state": reply["playerModel"], "data": json.loads(self.catalog.data_json(data))}

    def _player(self, player_id):
        player = self.cache.get_player(player_id) or self.storage.get_player(player_id)
        if player is None:
            raise ServiceError(404, {"error": "unknown player"})
        return player

    def player_info(self, player_id):
        player = self._player(player_id)
        return {"playerId": player_id, "state": player["state"], "flagged": bool(player["flagged"]),
                "createdLogicVersion": player["created_logic_version"], "createdDataVersion": player["created_data_version"],
                "logicVersion": player["logic_version"], "dataVersion": player["data_version"],
                **self._available(player)}

    def _available(self, player):
        """What the client should switch to with a SelectDataAndVersion command, when it differs from now."""
        return {"availableLogicVersion": self.catalog.latest_logic, "availableDataVersion": player["assigned_data_version"]}

    # ---- syncs ----

    def sync(self, player_id, commands, client_state):
        if not isinstance(commands, list) or not isinstance(client_state, str):
            raise ServiceError(400, {"error": "expected {\"commands\": [...], \"state\": \"<player model json>\"}"})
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
            expected = list(range(seq, seq + len(commands)))
            if [c["m_sequenceNumber"] for c in commands] != expected:
                raise ServiceError(409, {"status": "out_of_order", "serverSequence": seq})

            state, logic, data = player["state"], player["logic_version"], player["data_version"]
            remaining, reason, executed = commands, None, []
            max_timestamp = int(time.time()) + self.max_clock_skew

            while True:
                if not self.catalog.has(logic, data):
                    raise ServiceError(503, {"error": f"logic {logic} with data {data} is not available"})
                reply = self.workers.simulate(logic, data, state, remaining, max_timestamp)
                state = reply.get("playerModel", state)
                if not reply.get("ok"):
                    reason = reply.get("error", "simulation failed")
                    break
                executed += [c for c, ok in zip(remaining, reply["executed"]) if ok]
                remaining = remaining[reply["applied"]:]
                target = reply.get("switchTo")
                if not target:
                    break
                # SelectDataAndVersion: the state is saved by this binary, the next one continues the rest
                new_logic, new_data = target["version"], target["data"]
                if not self.catalog.has(new_logic, new_data):
                    raise ServiceError(409, {"status": "unknown_version", "logicVersion": new_logic, "dataVersion": new_data})
                if version_key(new_logic) < version_key(logic):
                    raise ServiceError(409, {"status": "logic_downgrade", "logicVersion": new_logic})
                logic, data = new_logic, new_data

            # commands with facts from outside the player must match the server's records (matches, posted moves)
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

            if reason is not None:
                self.cache.drop_player(player_id)
                self.storage.flag_desync(player_id, reason, commands, client_state, state)
                self.log(f"[sync] player {player_id} flagged: {reason}")
                raise ServiceError(409, {"status": "desync", "reason": reason})

            self.cache.drop_player(player_id)
            if not self.storage.commit_sync(player_id, seq, logic, data, state, commands, client_state, checks.joined):
                raise ServiceError(409, {"status": "out_of_order", "serverSequence": self.storage.get_player(player_id)["seq"]})
            player.update(state=state, logic_version=logic, data_version=data, seq=sequence_of(state))
            self.cache.set_player(player)
            return {"status": "ok", "sequence": player["seq"], "logicVersion": logic, "dataVersion": data, **self._available(player)}

    # ---- matchmaking and moves ----

    def _active_player(self, player_id):
        player = self._player(player_id)
        if player["flagged"]:
            raise ServiceError(403, {"status": "flagged", "reason": player["flag_reason"]})
        return player

    @staticmethod
    def _queue(player):
        return f"{player['logic_version']}/{player['data_version']}"

    def request_match(self, player_id):
        """Pairs players on the same logic and data version as the server has them (sync a version switch first)."""
        player = self._active_player(player_id)
        queue = self._queue(player)
        self.cache.enqueue(player_id, queue)
        pair = self.cache.pop_pair(queue)
        if pair is None:
            return {"status": "waiting"}
        white, black = pair
        logic, data = player["logic_version"], player["data_version"]
        match_id = self.storage.create_match(white, black, logic, data)
        for me, enemy in ((white, black), (black, white)):
            self.cache.push(me, {"type": "match", "matchId": match_id, "enemyUID": enemy, "whiteStarterUID": white,
                                 "logicVersion": logic, "dataVersion": data})
        self.log(f"[match] {match_id} on {queue}: {white} (white) vs {black}")
        return {"status": "matched", "matchId": match_id} if player_id in pair else {"status": "waiting"}

    def cancel_match_request(self, player_id):
        self.cache.dequeue(player_id, self._queue(self._player(player_id)))
        return {"status": "cancelled"}

    def send_move(self, player_id, match_id, body):
        """Checks the move with the server's copy of the match, stores it, then sends it to the opponent."""
        self._active_player(player_id)
        match = self.storage.get_match(match_id)
        if match is None or player_id not in (match["white_id"], match["black_id"]):
            raise ServiceError(404, {"error": "unknown match"})
        move, ply = game.parse_move(body), body.get("ply") if isinstance(body, dict) else None
        if move is None or type(ply) is not int:
            raise ServiceError(400, {"error": "expected ply, whiteTurn, moverIndex, targetIndex and promotionType"})
        if match["result"] != "ongoing":
            raise ServiceError(409, {"status": "match_finished", "result": match["result"]})
        if ply != match["plies"]:
            raise ServiceError(409, {"status": "wrong_ply", "plies": match["plies"]})
        # a player only sends its own moves, on its own turn (even plies are white's)
        white = player_id == match["white_id"]
        if move["whiteTurn"] != white or (ply % 2 == 0) != white:
            raise ServiceError(403, {"error": "not your turn"})

        timestamp = max(int(time.time()), match["last_move_ts"])
        command = game.referee_command(match_id, ply, timestamp, move)
        reply = self.workers.match_move(match["logic_version"], match["data_version"], match["state"], match_id, command, timestamp)
        if not reply.get("ok"):
            raise BinaryError(reply.get("error"))
        if not reply["executed"]:
            raise ServiceError(422, {"status": "illegal_move"})
        if not self.storage.add_match_move(match_id, ply, player_id, move, timestamp, reply["match"], reply["result"]):
            raise ServiceError(409, {"status": "wrong_ply", "plies": self.storage.get_match(match_id)["plies"]})

        enemy = match["black_id"] if white else match["white_id"]
        self.cache.push(enemy, {"type": "move", "matchId": match_id, "ply": ply, "from": player_id, **move})
        if reply["result"] != "ongoing":
            self.log(f"[match] {match_id} finished: {reply['result']}")
        return {"status": "accepted", "ply": ply, "result": reply["result"]}

    def inbox(self, player_id, wait_s):
        return {"messages": self.cache.pop_all(player_id, wait_s)}
