"""Python port of the ledger (LedgerModel / LedgerCommand / LedgerNotification / LedgerManager), the player model with
its multiplayer sessions, and the commands every game has (SelectDataAndVersion, JoinSession, ApplySessionAction).

Semantics match the C++ framework in ledger/cpp/include/ledger: the manager is the only code that executes commands,
rejected commands never consume a sequence number, the model id, timestamp regression, timestamp ceiling and expected
sequence number are all checked. The JSON is byte for byte the C++ one.

Read-only access: the manager hands out *views* (LedgerModelView subclasses generated per game) that expose only
const methods. Mutating methods exist on the model but clients never get the model.
"""

import json

from lrl_support import JsonError, json_str, only_keys, req, to_list, to_long, to_int, to_str, to_uint32, read_command_header

MAX_U64 = (1 << 64) - 1


class IssueResult:
    EXECUTED = 0
    FAILED = 1
    REJECTED_NO_MODEL = 2
    REJECTED_MODEL_MISMATCH = 3
    REJECTED_TIMESTAMP_REGRESSION = 4
    REJECTED_TIMESTAMP_TOO_LARGE = 5
    REJECTED_SEQUENCE_MISMATCH = 6

    @staticmethod
    def consumes_sequence_number(result):
        return result in (IssueResult.EXECUTED, IssueResult.FAILED)


class LedgerListener:
    def on_ledger_event(self, event_id, notification):
        raise NotImplementedError


class LedgerNotification:
    def __init__(self, event_id, model_view):
        self._id = event_id
        self._model = model_view

    def get_id(self):
        return self._id

    def get_model(self):
        return self._model

    def describe(self):
        return self._id


class LedgerModelView:
    """Read-only facade. Generated subclasses add the game's const methods."""

    def __init__(self, model):
        object.__setattr__(self, "_m", model)

    def __setattr__(self, name, value):
        raise AttributeError("model views are read-only")

    def get_model_id(self):
        return self._m._model_id

    def get_timestamp(self):
        return self._m._timestamp

    def get_total_commands_executed(self):
        return self._m._total

    def add_listener(self, listener):
        self._m._add_listener(listener)

    def remove_listener(self, listener):
        return self._m._remove_listener(listener)


class LedgerPlayerModelView(LedgerModelView):
    def get_created_logic_version(self):
        return self._m._created_logic_version

    def get_created_data_version(self):
        return self._m._created_data_version

    def get_logic_version(self):
        return self._m._logic_version

    def get_data_version(self):
        return self._m._data_version

    def get_sessions(self):
        """[(session id, own seat, players in seat order, session view)]"""
        return [(s.id, s.seat, list(s.players), s.model.view()) for s in self._m._sessions]


class LedgerModel:
    def __init__(self):
        self._model_id = 0
        self._timestamp = 0
        self._total = 0
        self._listeners = []
        self._view = None

    # ---- const API
    def get_model_id(self):
        return self._model_id

    def get_timestamp(self):
        return self._timestamp

    def get_total_commands_executed(self):
        return self._total

    def _add_listener(self, listener):
        if listener not in self._listeners:
            self._listeners.append(listener)

    def _remove_listener(self, listener):
        if listener in self._listeners:
            self._listeners.remove(listener)
            return True
        return False

    # ---- used by generated code and the manager only
    def _notify_clients(self, notification):
        for listener in list(self._listeners):
            listener.on_ledger_event(notification.get_id(), notification)

    def _restore_ledger(self, model_id, timestamp, total):
        self._model_id, self._timestamp, self._total = model_id, timestamp, total

    def _restore_ledger_from(self, d):
        model_id, timestamp, total = to_uint32(req(d, "m_modelID")), to_long(req(d, "m_timestamp")), to_long(req(d, "m_totalCommandsExecuted"))
        if timestamp < 0 or total < 0:
            raise JsonError("bad ledger header")
        self._restore_ledger(model_id, timestamp, total)

    def _ledger_json_prefix(self):
        return '{"m_modelID":%d,"m_timestamp":%d,"m_totalCommandsExecuted":%d' % (self._model_id, self._timestamp, self._total)

    def serialize(self):
        raise NotImplementedError

    def view(self):
        raise NotImplementedError


class SessionEntry:
    """A multiplayer session the player is in: its own copy of the session model every player of it shares."""

    def __init__(self, session_id, seat, players, model):
        self.id, self.seat, self.players, self.model = session_id, seat, players, model


class LedgerPlayerModel(LedgerModel):
    """Base of a game's player model: the logic/data versions that created it and that it uses now, and its sessions.
    JSON: the ledger header, m_createdLogicVersion, m_createdDataVersion, m_logicVersion, m_dataVersion,
    m_sessions: [{"id", "seat", "players", "model"}], then the game's fields."""

    def __init__(self):
        LedgerModel.__init__(self)
        self._created_logic_version = ""
        self._created_data_version = ""
        self._logic_version = ""
        self._data_version = ""
        self._sessions = []

    def get_logic_version(self):
        return self._logic_version

    def get_data_version(self):
        return self._data_version

    def init_versions(self, logic_version, data_version):
        """Called once, when the server creates the player."""
        self._created_logic_version = self._logic_version = logic_version
        self._created_data_version = self._data_version = data_version

    def find_session(self, session_id):
        for entry in self._sessions:
            if entry.id == session_id:
                return entry
        return None

    # the game's rules for its sessions (generated from sessionJoined / sessionChanged)
    def _session_joined(self, session, seat):
        pass

    def _session_changed(self, session, seat):
        return True

    def _player_json_prefix(self):
        out = [self._ledger_json_prefix(), ',"m_createdLogicVersion":', json_str(self._created_logic_version),
               ',"m_createdDataVersion":', json_str(self._created_data_version), ',"m_logicVersion":', json_str(self._logic_version),
               ',"m_dataVersion":', json_str(self._data_version), ',"m_sessions":[']
        out.append(",".join('{"id":%d,"seat":%d,"players":[%s],"model":%s}' % (s.id, s.seat, ",".join(str(p) for p in s.players), s.model.serialize())
                            for s in self._sessions))
        out.append("]")
        return "".join(out)

    def _restore_player(self, d, load_session):
        self._restore_ledger_from(d)
        self._created_logic_version = to_str(req(d, "m_createdLogicVersion"))
        self._created_data_version = to_str(req(d, "m_createdDataVersion"))
        self._logic_version = to_str(req(d, "m_logicVersion"))
        self._data_version = to_str(req(d, "m_dataVersion"))
        self._sessions = []
        for s in to_list(req(d, "m_sessions")):
            only_keys(s, ("id", "seat", "players", "model"))
            entry = SessionEntry(to_uint32(req(s, "id")), to_int(req(s, "seat")), [to_uint32(p) for p in to_list(req(s, "players"))],
                                 load_session(req(s, "model")))
            if not 0 <= entry.seat < len(entry.players) or entry.model.get_model_id() != entry.id:
                raise JsonError("bad session")
            self._sessions.append(entry)


class LedgerCommand:
    def __init__(self, model_id, command_id):
        self._model_id = model_id
        self._command_id = command_id
        self._timestamp = 0
        self._sequence = -1

    def get_command_id(self):
        return self._command_id

    def get_model_id(self):
        return self._model_id

    def get_timestamp(self):
        return self._timestamp

    def get_sequence_number(self):
        return self._sequence

    def _header_json(self):
        return '{"m_modelID":%d,"m_timestamp":%d,"m_sequenceNumber":%d,"m_commandID":%s' % (
            self._model_id, self._timestamp, self._sequence, json_str(self._command_id))

    def _restore_header(self, d):
        self._model_id, self._timestamp, self._sequence = read_command_header(d)
        return self

    def serialize(self):
        raise NotImplementedError

    def _execute(self, model, timestamp, sequence):
        return False


class LedgerSessionCommand(LedgerCommand):
    """Base of the commands of a session model. The seat is the player who acts (set before the command runs)."""

    def __init__(self, session_id, command_id):
        LedgerCommand.__init__(self, session_id, command_id)
        self._seat = 0

    def get_seat(self):
        return self._seat

    def set_seat(self, seat):
        self._seat = seat


class LedgerManager:
    def __init__(self):
        self._model = None
        self._max_accepted_timestamp = MAX_U64 - 1

    def initialize_with_model(self, model):
        self._model = model

    def get_model(self):
        return self._model.view() if self._model is not None else None

    def set_max_accepted_timestamp(self, value):
        self._max_accepted_timestamp = value

    def issue_command_ex(self, command, timestamp, expected_sequence=-1):
        model = self._model
        if command is None or model is None:
            return IssueResult.REJECTED_NO_MODEL
        if command.get_model_id() != model.get_model_id():
            return IssueResult.REJECTED_MODEL_MISMATCH
        if timestamp < model.get_timestamp():
            return IssueResult.REJECTED_TIMESTAMP_REGRESSION
        if timestamp > self._max_accepted_timestamp or timestamp >= MAX_U64:
            return IssueResult.REJECTED_TIMESTAMP_TOO_LARGE
        sequence = model.get_total_commands_executed()
        if expected_sequence != -1 and expected_sequence != sequence:
            return IssueResult.REJECTED_SEQUENCE_MISMATCH

        command._timestamp = timestamp
        command._sequence = sequence
        ok = command._execute(model, timestamp, sequence)
        model._total += 1                      # the command is part of the ledger now, success or not
        if ok:
            model._timestamp = timestamp
        return IssueResult.EXECUTED if ok else IssueResult.FAILED

    def issue_command(self, command, timestamp):
        return self.issue_command_ex(command, timestamp) == IssueResult.EXECUTED


# ---------------------------------------------------------------- what a game gives the framework

class Game:
    """Implemented by the generated game_logic module (GAME)."""

    def default_data_json(self):
        raise NotImplementedError

    def load_data(self, d):
        """Loads a data version's values (raises JsonError)."""
        raise NotImplementedError

    def create_player(self, player_id):
        raise NotImplementedError

    def load_player(self, d):
        raise NotImplementedError

    def create_game_command(self, d):
        """One of the game's own player commands, or None if the ID is not one of them (raises JsonError)."""
        raise NotImplementedError

    def has_sessions(self):
        return False

    def create_session(self, session_id, seats):
        return None

    def load_session(self, d):
        raise JsonError("this game has no sessions")

    def create_session_command(self, d):
        """(command, error)"""
        return None, "this game has no sessions"

    def create_command(self, d):
        """Any player command, the built-in ones and the game's: (command, error)."""
        try:
            command_id = to_str(req(d, "m_commandID"))
            if command_id == SelectDataAndVersionCommand.COMMAND_ID:
                return SelectDataAndVersionCommand.from_dict(d), None
            if command_id == JoinSessionCommand.COMMAND_ID:
                return JoinSessionCommand.from_dict(self, d), None
            if command_id == ApplySessionActionCommand.COMMAND_ID:
                action, error = self.create_session_command(req(d, "m_action"))
                if action is None:
                    return None, "m_action: " + error
                return ApplySessionActionCommand.from_dict(self, d, action), None
            command = self.create_game_command(d)
            if command is None:
                return None, "unknown command id"
            return command, None
        except JsonError as e:
            return None, "command invalid: %s" % e


class Referee:
    """The server's rules for a session (the generated game_server module's REFEREE)."""

    def seats(self):
        raise NotImplementedError

    def can_act(self, session, seat):
        raise NotImplementedError

    def result(self, session):
        """"ongoing" while the session goes on, then how it ended."""
        raise NotImplementedError


# ---------------------------------------------------------------- built-in commands

class SelectDataAndVersionCommand(LedgerCommand):
    """Switches the player to another data and logic version; the worker that runs it stops after it."""
    COMMAND_ID = "SelectDataAndVersion"

    def __init__(self, player_id=0, data="", version=""):
        LedgerCommand.__init__(self, player_id, self.COMMAND_ID)
        self._data, self._version = data, version

    def get_data(self):
        return self._data

    def get_version(self):
        return self._version

    def serialize(self):
        return self._header_json() + ',"m_data":' + json_str(self._data) + ',"m_version":' + json_str(self._version) + "}"

    @staticmethod
    def from_dict(d):
        only_keys(d, ("m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID", "m_data", "m_version"))
        return SelectDataAndVersionCommand(0, to_str(req(d, "m_data")), to_str(req(d, "m_version")))._restore_header(d)

    def _execute(self, model, timestamp, sequence):
        if not isinstance(model, LedgerPlayerModel) or not self._data or not self._version:
            return False
        model._data_version, model._logic_version = self._data, self._version
        return True


class JoinSessionCommand(LedgerCommand):
    """The player joins a session the server created (m_players: the players in seat order, the player among them)."""
    COMMAND_ID = "JoinSession"

    def __init__(self, game, player_id=0, session_id=0, players=()):
        LedgerCommand.__init__(self, player_id, self.COMMAND_ID)
        self._game, self._session_id, self._players = game, session_id, list(players)

    def serialize(self):
        return self._header_json() + ',"m_sessionID":%d,"m_players":[%s]}' % (self._session_id, ",".join(str(p) for p in self._players))

    @staticmethod
    def from_dict(game, d):
        only_keys(d, ("m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID", "m_sessionID", "m_players"))
        return JoinSessionCommand(game, 0, to_uint32(req(d, "m_sessionID")), [to_uint32(p) for p in to_list(req(d, "m_players"))])._restore_header(d)

    def _execute(self, player, timestamp, sequence):
        if not isinstance(player, LedgerPlayerModel) or not self._game.has_sessions() or player.find_session(self._session_id):
            return False
        players = self._players
        if not players or len(players) > 1024 or len(set(players)) != len(players) or player.get_model_id() not in players:
            return False
        seat = players.index(player.get_model_id())
        session = self._game.create_session(self._session_id, len(players))
        if session is None:
            return False
        player._sessions.append(SessionEntry(self._session_id, seat, list(players), session))
        player._session_joined(session, seat)
        return True


class ApplySessionActionCommand(LedgerCommand):
    """Applies an action the server accepted (m_action, a session command with its own header) to the player's copy
    of the session; m_seat is the player who made it. Fails, changing nothing, if the action does not execute."""
    COMMAND_ID = "ApplySessionAction"

    def __init__(self, game, player_id=0, session_id=0, seat=0, action=None):
        LedgerCommand.__init__(self, player_id, self.COMMAND_ID)
        self._game, self._session_id, self._seat, self._action = game, session_id, seat, action

    def serialize(self):
        return self._header_json() + ',"m_sessionID":%d,"m_seat":%d,"m_action":%s}' % (self._session_id, self._seat, self._action.serialize())

    @staticmethod
    def from_dict(game, d, action):
        only_keys(d, ("m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID", "m_sessionID", "m_seat", "m_action"))
        return ApplySessionActionCommand(game, 0, to_uint32(req(d, "m_sessionID")), to_int(req(d, "m_seat")), action)._restore_header(d)

    def _execute(self, player, timestamp, sequence):
        if not isinstance(player, LedgerPlayerModel):
            return False
        entry = player.find_session(self._session_id)
        if entry is None or not 0 <= self._seat < len(entry.players):
            return False
        # the action runs on a copy: if it fails the session stays as it was
        session = self._game.load_session(json.loads(entry.model.serialize()))
        manager = LedgerManager()
        manager.initialize_with_model(session)
        self._action.set_seat(self._seat)
        if manager.issue_command_ex(self._action, self._action.get_timestamp(), self._action.get_sequence_number()) != IssueResult.EXECUTED:
            return False
        entry.model = session
        if not player._session_changed(session, entry.seat):
            player._sessions.remove(entry)
        return True
