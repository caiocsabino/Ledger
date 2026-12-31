"""Helpers shared by the emitters (the analyses they share, such as mutated_fixpoint, are in lrl_front)."""


def cap(name):
    return name[0].upper() + name[1:]


COMMAND_HEADER = ("m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID")
MODEL_HEADER = ("m_modelID", "m_timestamp", "m_totalCommandsExecuted")
PLAYER_HEADER = MODEL_HEADER + ("m_createdLogicVersion", "m_createdDataVersion", "m_logicVersion", "m_dataVersion", "m_sessions")


def json_keys(c):
    """Every key the JSON of a class, data, model or command may have: loading is strict, an unknown key rejects it
    (a command with a field its rules do not know is not the command the player ran)."""
    if c.kind == "command":
        header = COMMAND_HEADER
    elif c.kind == "model":
        header = PLAYER_HEADER if c.role == "player" else MODEL_HEADER
    else:
        header = ()
    return list(header) + [f.name for f in c.fields]
