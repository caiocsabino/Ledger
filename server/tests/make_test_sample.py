"""Writes testSample/opera_game.json: two players from their creation until they finished one full game.

    python make_test_sample.py

The game is Morphy's "Opera Game" (Paris 1858, 17.Rd8#): captures, a queenside castle and a checkmate.
Everything is run offline with the local workers (logic 1.0.0, data 2026_12_28), with fixed ids and timestamps,
so the file only changes if the game logic does. test_server.py plays it through the server and checks it."""

import json
import os
import sys

import chess

from ledger_client import HERE, LocalGame, command, session_of

LOGIC, DATA = "1.0.0", "2026_12_28"
WHITE_ID, BLACK_ID, SESSION_ID = 101, 102, 7
FIRST_TIMESTAMP = 1767225600  # 2026-01-01T00:00:00Z, one second per command
OPERA_GAME = ("e4 e5 Nf3 d6 d4 Bg4 dxe5 Bxf3 Qxf3 dxe5 Bc4 Nf6 Qb3 Qe7 Nc3 c6 Bg5 b5 Nxb5 cxb5 Bxb5+ Nbd7 O-O-O Rd8 "
              "Rxd7 Rxd7 Rd1 Qe6 Bxd7+ Nxd7 Qb8+ Nxb8 Rd8#")
PROMOTION = {chess.KNIGHT: 4, chess.BISHOP: 2, chess.ROOK: 3, chess.QUEEN: 5}
OUTPUT = os.path.join(HERE, "testSample", "opera_game.json")


class SamplePlayer:
    def __init__(self, game, player_id):
        self.game, self.id = game, player_id
        self.initial_state = self.state = game.new_player(LOGIC, DATA, player_id)
        self.commands = []

    def issue(self, timestamp, command_id, **fields):
        cmd = command(json.loads(self.state), command_id, timestamp, **fields)
        self.state, executed = self.game.run(self.state, [cmd])
        assert executed[0], f"player {self.id}: {cmd} did not execute"
        self.commands.append(cmd)


def make(game):
    white, black = SamplePlayer(game, WHITE_ID), SamplePlayer(game, BLACK_ID)
    clock = iter(range(FIRST_TIMESTAMP, FIRST_TIMESTAMP + 10000))
    players = [WHITE_ID, BLACK_ID]  # seat 0 plays white
    white.issue(next(clock), "JoinSession", m_sessionID=SESSION_ID, m_players=players)
    black.issue(next(clock), "JoinSession", m_sessionID=SESSION_ID, m_players=players)

    board, actions = chess.Board(), []
    for index, san in enumerate(OPERA_GAME.split()):
        m = board.parse_san(san)
        seat = 0 if board.turn == chess.WHITE else 1
        action = {"m_modelID": SESSION_ID, "m_timestamp": next(clock), "m_sequenceNumber": index, "m_commandID": "ChessMove",
                  "moverIndex": m.from_square, "targetIndex": m.to_square, "promotionType": PROMOTION.get(m.promotion, 5)}
        board.push(m)
        actions.append({"index": index, "seat": seat, "san": san, "action": action})
        # the mover applies it first, the opponent when the server sends it
        for player in (white, black) if seat == 0 else (black, white):
            player.issue(next(clock), "ApplySessionAction", m_sessionID=SESSION_ID, m_seat=seat, m_action=action)
    assert board.is_checkmate()

    for player in (white, black):
        assert session_of(json.loads(player.state), SESSION_ID) is None, "the session should be over"
    return {
        "description": "Two players from creation until one full game (Morphy's Opera Game, white mates on move 17). "
                       "Made by make_test_sample.py; ids are replaced by the server's when played through it.",
        "logicVersion": LOGIC, "dataVersion": DATA, "sessionId": SESSION_ID, "result": "white",
        "actions": actions,
        "players": {
            role: {"id": p.id, "seat": seat, "initialState": p.initial_state, "commands": p.commands, "finalState": p.state,
                   "totalPoints": json.loads(p.state)["totalPoints"]}
            for seat, (role, p) in enumerate((("white", white), ("black", black)))},
    }


def main():
    game = LocalGame()
    try:
        sample = make(game)
    finally:
        game.stop()
    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    with open(OUTPUT, "w") as f:
        json.dump(sample, f, indent=1)
        f.write("\n")
    print(f"wrote {OUTPUT}: {len(sample['actions'])} actions, points white {sample['players']['white']['totalPoints']}, "
          f"black {sample['players']['black']['totalPoints']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
