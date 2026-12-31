"""The checks for the player commands that carry facts from outside the player: the multiplayer sessions the server
created (JoinSession) and the actions it accepted in them (ApplySessionAction). Nothing here knows the game: these two
commands are the framework's, every game has them (ledger/*/LedgerGame, ledger.py, Game.java).

The workers replay a player's commands, but a replay only proves they are consistent with each other and with the
game's rules. These checks prove the outside facts are real: a player cannot make up a session, sit in another seat,
join a session twice, or apply an action somebody else never made (or change it). The game's own rules for what an
action may do are the referee's (<game>/server), checked when the action is posted. Each check gets only the commands
that executed: a command that failed changed nothing.

A check returns None when the command is fine, or (status, reason):
    "action_not_posted"  the player's own action is not on the server yet: not cheating, post it and sync again
    "desync"             the command contradicts the server's records: the player is flagged
"""

JOIN_SESSION = "JoinSession"
APPLY_SESSION_ACTION = "ApplySessionAction"


class CommandChecks:
    """Checks one sync's executed commands, in order. `joined` collects the sessions the player joins in this sync."""

    def __init__(self, storage, player_id):
        self.storage, self.player_id = storage, player_id
        self.sessions, self.actions, self.joined = {}, {}, []

    def _session(self, session_id):
        if session_id not in self.sessions:
            self.sessions[session_id] = self.storage.get_mp_session(session_id) if type(session_id) is int else None
        return self.sessions[session_id]

    def check(self, command):
        check = CHECKS.get(command.get("m_commandID"))
        return check(self, command) if check else None

    def join_session(self, c):
        session = self._session(c.get("m_sessionID"))
        if session is None or self.player_id not in session["players"]:
            return "desync", f"session {c.get('m_sessionID')} does not exist for this player"
        if c.get("m_players") != session["players"]:
            return "desync", f"session {session['id']} has other players"
        # a session is joined once: joining it again would replay its actions (and whatever they give) again
        if session["joined"][session["players"].index(self.player_id)] or session["id"] in self.joined:
            return "desync", f"session {session['id']} was already joined"
        self.joined.append(session["id"])
        return None

    def apply_session_action(self, c):
        session = self._session(c.get("m_sessionID"))
        if session is None or self.player_id not in session["players"]:
            return "desync", f"session {c.get('m_sessionID')} does not exist for this player"
        action = c.get("m_action")
        index = action.get("m_sequenceNumber") if isinstance(action, dict) else None
        key = (session["id"], index)
        if key not in self.actions:
            self.actions[key] = self.storage.get_mp_action(session["id"], index)
        posted = self.actions[key]
        if posted is None:
            if c.get("m_seat") == session["players"].index(self.player_id):
                return "action_not_posted", f"action {index} of session {session['id']} was not posted"
            return "desync", f"action {index} of session {session['id']} was never made by seat {c.get('m_seat')}"
        if posted["seat"] != c.get("m_seat") or posted["action"] != action:
            return "desync", f"action {index} of session {session['id']} differs from the one on the server"
        return None


CHECKS = {
    JOIN_SESSION: CommandChecks.join_session,
    APPLY_SESSION_ACTION: CommandChecks.apply_session_action,
}
