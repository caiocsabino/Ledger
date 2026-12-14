"""Python port of the ledger (LedgerModel / LedgerCommand / LedgerNotification / LedgerManager).

Semantics match the C++ framework in cpp/include/ledger (including the fixes): the manager is the
only code that executes commands, rejected commands never consume a sequence number, the model id,
timestamp regression, timestamp ceiling and expected sequence number are all checked.

Read-only access: the manager hands out *views* (LedgerModelView subclasses generated per game)
that expose only const methods. Mutating methods exist on the model but clients never get the model.
"""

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

    def _ledger_json_prefix(self):
        return '{"m_modelID":%d,"m_timestamp":%d,"m_totalCommandsExecuted":%d' % (self._model_id, self._timestamp, self._total)

    def view(self):
        raise NotImplementedError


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
        return '{"m_modelID":%d,"m_timestamp":%d,"m_sequenceNumber":%d,"m_commandID":"%s"' % (
            self._model_id, self._timestamp, self._sequence, self._command_id)

    def _execute(self, model, timestamp, sequence):
        return False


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
