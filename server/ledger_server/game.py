"""What the server knows about the chess commands: the referee's move command, and the checks for player commands
that carry facts from outside the player (a match the server created, a move the opponent posted).

The binaries replay a player's commands, but a replay only proves they are consistent with each other. These checks
prove the outside facts are real. Each one gets only the commands that executed: a command that failed changed nothing.

A check returns None when the command is fine, or (status, reason):
    "move_not_posted"   the player's own move is not on the server yet: not cheating, post it and sync again
    "desync"            the command contradicts the server's records: the player is flagged
"""

MOVE_FIELDS = {"whiteTurn": bool, "moverIndex": int, "targetIndex": int, "promotionType": int}


def parse_move(body):
    """The move fields of a posted move, or None if they are missing or have the wrong type."""
    if not isinstance(body, dict) or any(type(body.get(k)) is not t for k, t in MOVE_FIELDS.items()):
        return None
    return {k: body[k] for k in MOVE_FIELDS}


def referee_command(match_id, sequence, timestamp, move):
    """The ChessMoveCommand the server applies to its own copy of the match."""
    return {"m_modelID": match_id, "m_timestamp": timestamp, "m_sequenceNumber": sequence, "m_commandID": "ChessMoveCommand",
            "m_whiteTurn": move["whiteTurn"], "m_moverIndex": move["moverIndex"], "m_targetIndex": move["targetIndex"],
            "m_promotionType": move["promotionType"]}


class CommandChecks:
    """Checks one sync's executed commands, in order. `joined` collects the matches the player starts in this sync."""

    def __init__(self, storage, player_id):
        self.storage, self.player_id = storage, player_id
        self.matches, self.moves, self.joined = {}, {}, []

    def _match(self, match_id):
        if match_id not in self.matches:
            self.matches[match_id] = self.storage.get_match(match_id)
        return self.matches[match_id]

    def check(self, command):
        check = CHECKS.get(command.get("m_commandID"))
        return check(self, command) if check else None

    def initiate_match(self, c):
        match = self._match(c.get("m_matchUID"))
        me = self.player_id
        if match is None or me not in (match["white_id"], match["black_id"]):
            return "desync", f"match {c.get('m_matchUID')} does not exist for this player"
        enemy = match["black_id"] if me == match["white_id"] else match["white_id"]
        if c.get("m_enemyUID") != enemy or c.get("m_whiteStarterUID") != match["white_id"]:
            return "desync", f"match {match['id']} has other players or colors"
        # a match is started once: starting it again would replay its moves and give its points again
        joined_column = "white_joined" if me == match["white_id"] else "black_joined"
        if match[joined_column] or match["id"] in self.joined:
            return "desync", f"match {match['id']} was already started"
        self.joined.append(match["id"])
        return None

    def apply_move(self, c):
        match = self._match(c.get("m_matchUID"))
        if match is None:
            return "desync", f"match {c.get('m_matchUID')} does not exist"
        ply = c.get("m_ply")
        key = (match["id"], ply)
        if key not in self.moves:
            self.moves[key] = self.storage.get_match_move(match["id"], ply)
        posted = self.moves[key]
        if posted is None:
            white_ply = ply % 2 == 0
            if white_ply == (self.player_id == match["white_id"]):
                return "move_not_posted", f"move {ply} of match {match['id']} was not posted"
            return "desync", f"move {ply} of match {match['id']} was never made by the opponent"
        if any(c.get("m_" + k) != posted[k] for k in MOVE_FIELDS):
            return "desync", f"move {ply} of match {match['id']} differs from the one on the server"
        return None


CHECKS = {
    "PlayerInitiateMatchCommand": CommandChecks.initiate_match,
    "ApplyMoveToMatchCommand": CommandChecks.apply_move,
}
