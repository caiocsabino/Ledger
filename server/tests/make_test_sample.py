"""Writes testSample/opera_game.json: two players from their creation until they finished one full game.

    python make_test_sample.py

The game is Morphy's "Opera Game" (Paris 1858, 17.Rd8#): captures, a queenside castle and a checkmate.
Everything is run offline with the local binaries (logic 1.0.0, data 2026_12_28), with fixed ids and timestamps,
so the file only changes if the game logic does. test_server.py plays it through the server and checks it."""

import json
import os
import sys

import chess

from ledger_client import HERE, LocalGame, command, match_of

LOGIC, DATA = "1.0.0", "2026_12_28"
WHITE_ID, BLACK_ID, MATCH_ID = 101, 102, 7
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
    white.issue(next(clock), "PlayerInitiateMatchCommand", m_matchUID=MATCH_ID, m_enemyUID=BLACK_ID, m_whiteStarterUID=WHITE_ID)
    black.issue(next(clock), "PlayerInitiateMatchCommand", m_matchUID=MATCH_ID, m_enemyUID=WHITE_ID, m_whiteStarterUID=WHITE_ID)

    board, moves = chess.Board(), []
    for ply, san in enumerate(OPERA_GAME.split()):
        m = board.parse_san(san)
        move = {"ply": ply, "whiteTurn": board.turn == chess.WHITE, "moverIndex": m.from_square, "targetIndex": m.to_square,
                "promotionType": PROMOTION.get(m.promotion, 5), "san": san}
        board.push(m)
        moves.append(move)
        # the mover applies it first, the opponent when the server sends it
        for player in (white, black) if move["whiteTurn"] else (black, white):
            player.issue(next(clock), "ApplyMoveToMatchCommand", m_matchUID=MATCH_ID, m_ply=ply, m_whiteTurn=move["whiteTurn"],
                         m_moverIndex=move["moverIndex"], m_targetIndex=move["targetIndex"], m_promotionType=move["promotionType"])
    assert board.is_checkmate()

    for player in (white, black):
        assert match_of(json.loads(player.state), MATCH_ID) is None, "the match should be over"
    return {
        "description": "Two players from creation until one full game (Morphy's Opera Game, white mates on move 17). "
                       "Made by make_test_sample.py; ids are replaced by the server's when played through it.",
        "logicVersion": LOGIC, "dataVersion": DATA, "matchId": MATCH_ID, "result": "white",
        "moves": moves,
        "players": {
            role: {"id": p.id, "initialState": p.initial_state, "commands": p.commands, "finalState": p.state,
                   "totalPoints": json.loads(p.state)["m_totalPoints"]}
            for role, p in (("white", white), ("black", black))},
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
    print(f"wrote {OUTPUT}: {len(sample['moves'])} plies, points white {sample['players']['white']['totalPoints']}, "
          f"black {sample['players']['black']['totalPoints']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
