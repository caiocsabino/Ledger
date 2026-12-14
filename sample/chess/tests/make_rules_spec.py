#!/usr/bin/env python3
"""Writes rules_spec.json: scenarios + expected results. Expectations are computed by the Python build and then
REVIEWED BY HAND (see the 'why' strings); the C++ and Java builds must reproduce every value exactly."""
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "..", "..", "python")); sys.path.insert(0, os.path.join(here, "..", "build", "python"))
import chess_gen as g
from ledger import LedgerManager

CEILING = 10 ** 13   # rules tests configure this ceiling in every language
SPEC_PERFT = [
    ("startpos", "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", 4, 197281),
    ("kiwipete", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", 3, 97862),
    ("position3", "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", 4, 43238),
    ("position4", "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", 3, 9467),
    ("position5", "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", 3, 62379),
    ("position6", "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", 3, 89890),
]

def mv(ts, uci, **kw): d = {"ts": ts, "op": "move", "uci": uci}; d.update(kw); return d

GAMES = [
 ("fools_mate", "black mates in 2: checkmate, black wins", None,
  [mv(2000, "f2f3"), mv(3000, "e7e5"), mv(4000, "g2g4"), mv(5000, "d8h4")]),
 ("scholars_mate", "white mates: checkmate, white wins", None,
  [mv(2000, "e2e4"), mv(3000, "e7e5"), mv(4000, "f1c4"), mv(5000, "b8c6"), mv(6000, "d1h5"), mv(7000, "g8f6"), mv(8000, "h5f7")]),
 ("stalemate", "Qe7-f7 leaves black Kh8 (white Kg6) without moves and not in check", {"fen": "7k/4Q3/6K1/8/8/8/8/8 w - - 0 1", "w": 600000, "b": 600000},
  [mv(2000, "e7f7")]),
 ("castling_and_rights", "both sides castle kingside; rights KQkq all gone", None,
  [mv(2000, "e2e4"), mv(3000, "e7e5"), mv(4000, "g1f3"), mv(5000, "b8c6"), mv(6000, "f1c4"), mv(7000, "g8f6"), mv(8000, "e1g1"), mv(9000, "f8c5"), mv(10000, "d2d3"), mv(11000, "e8g8")]),
 ("castle_through_attacked_square_fails", "Rf8 attacks f1: O-O passes through it (illegal); O-O-O is fine", {"fen": "5rk1/8/8/8/8/8/8/R3K2R w KQ - 0 1", "w": 600000, "b": 600000},
  [mv(2000, "e1g1", expect="failed"), mv(3000, "e1c1")]),
 ("castle_out_of_check_fails", "king in check from the e-file: neither castling is legal", {"fen": "4r1k1/8/8/8/8/8/8/R3K2R w KQ - 0 1", "w": 600000, "b": 600000},
  [mv(2000, "e1g1", expect="failed"), mv(3000, "e1c1", expect="failed")]),
 ("en_passant", "black d7d5 next to white pawn on e5: exd6 e.p. removes the d5 pawn", None,
  [mv(2000, "e2e4"), mv(3000, "a7a6"), mv(4000, "e4e5"), mv(5000, "d7d5"), mv(6000, "e5d6")]),
 ("promotion", "a7a8q promotes to a white queen (fen shows Q on a8)", {"fen": "8/P6k/8/8/8/8/8/K7 w - - 0 1", "w": 600000, "b": 600000},
  [mv(2000, "a7a8q")]),
 ("promotion_missing_piece_fails", "a pawn reaching the last rank without a promotion piece is illegal", {"fen": "8/P6k/8/8/8/8/8/K7 w - - 0 1", "w": 600000, "b": 600000},
  [mv(2000, "a7a8", expect="failed")]),
 ("insufficient_material", "Bxa3 leaves K+B vs K: draw (K+B vs K+P is not dead)", {"fen": "4k3/8/8/8/8/p7/8/2B1K3 w - - 0 1", "w": 600000, "b": 600000},
  [mv(2000, "c1a3")]),
 ("fifty_move_rule", "halfmove clock reaches 100 after Ra1-a2: draw", {"fen": "4k3/8/8/8/8/8/8/R3K3 w - - 99 80", "w": 600000, "b": 600000},
  [mv(2000, "a1a2")]),
 ("threefold_repetition", "start position occurs three times after 8 plies", None,
  [mv(2000, "g1f3"), mv(3000, "g8f6"), mv(4000, "f3g1"), mv(5000, "f6g8"), mv(6000, "g1f3"), mv(7000, "g8f6"), mv(8000, "f3g1"), mv(9000, "f6g8")]),
 ("clock_accounting", "60s+2s: white spends 10000 -> 52000; black spends 3000 -> 59000; elapsed 13000", None,
  [{"ts": 2000, "op": "new", "base": 60000, "inc": 2000}, mv(12000, "e2e4"), mv(15000, "e7e5")]),
 ("flag_fall_on_move", "move arrives after white's 1s clock expired: no move is made, black wins on time", None,
  [{"ts": 2000, "op": "new", "base": 1000, "inc": 0}, mv(3500, "e2e4")]),
 ("flag_fall_on_tick", "tick after the side to move ran out of time", None,
  [{"ts": 2000, "op": "new", "base": 5000, "inc": 0}, mv(3000, "e2e4"), {"ts": 20000, "op": "tick"}]),
 ("tick_before_flag_only_charges_time", "a tick while the clock still runs does not end the game, it only charges the elapsed time", None,
  [{"ts": 2000, "op": "tick"}, {"ts": 100000, "op": "tick"}]),
 ("timeout_vs_no_mating_material", "black (K+R) flags but white has only K+N which cannot mate: draw", {"fen": "4k3/r7/8/8/8/8/8/4K2N b - - 0 1", "w": 600000, "b": 1000},
  [{"ts": 5000, "op": "tick"}]),
 ("timeout_with_mating_material", "black (lone K) flags while white has K+R: white wins", {"fen": "4k3/8/8/8/8/8/8/R3K3 b - - 0 1", "w": 600000, "b": 1000},
  [{"ts": 5000, "op": "tick"}]),
 ("resign", "white resigns: black wins", None, [mv(2000, "e2e4"), {"ts": 3000, "op": "resign", "color": 1}]),
 ("resign_wrong_color_fails", "a command may not resign an invalid color", None, [{"ts": 2000, "op": "resign", "color": 0, "expect": "failed"}]),
 ("illegal_moves_fail_without_effect", "failed commands leave the position alone (but consume a sequence number)", None,
  [mv(2000, "e2e5", expect="failed"), mv(3000, "e7e5", expect="failed"), mv(4000, "zzzz", expect="failed"), mv(5000, "e2e4")]),
 ("moves_after_game_over_fail", "no moves once checkmate happened", None,
  [mv(2000, "f2f3"), mv(3000, "e7e5"), mv(4000, "g2g4"), mv(5000, "d8h4"), mv(6000, "a2a3", expect="failed")]),
 ("new_game_after_game_over", "a new game can be started; counters restart, gamesPlayed grows", None,
  [mv(2000, "f2f3"), mv(3000, "e7e5"), mv(4000, "g2g4"), mv(5000, "d8h4"), {"ts": 6000, "op": "new", "base": 30000, "inc": 0}, mv(7000, "e2e4")]),
 ("bad_new_game_params_fail", "clock limits are enforced", None,
  [{"ts": 2000, "op": "new", "base": 5, "inc": 0, "expect": "failed"}, {"ts": 3000, "op": "new", "base": 60000, "inc": 99999999, "expect": "failed"}]),
 ("timestamp_regression_rejected", "ts below the model timestamp is rejected and leaves the model untouched", None,
  [mv(5000, "e2e4"), mv(4000, "e7e5", expect="regression"), mv(6000, "e7e5")]),
 ("timestamp_too_large_rejected", "ts above the accepted ceiling is rejected", None,
  [mv(2000, "e2e4"), mv(20000000000000, "e7e5", expect="toolarge"), mv(3000, "e7e5")]),
 ("wrong_model_rejected", "command for another model id is rejected", None,
  [mv(2000, "e2e4", wrongModel=True, expect="mismatch"), mv(2000, "e2e4")]),
 ("sequence_mismatch_rejected", "claimed sequence number must equal the executed count", None,
  [mv(2000, "e2e4", seq=5, expect="seqmismatch"), mv(2000, "e2e4", seq=0), mv(3000, "e7e5", seq=1)]),
 ("setup_invalid_fen_fails", "invalid FEN is refused, position unchanged", None,
  [{"ts": 2000, "op": "setup", "fen": "not a fen", "white": 1000, "black": 1000, "expect": "failed"},
   {"ts": 2500, "op": "setup", "fen": "8/8/8/8/8/8/8/8 w - - 0 1", "white": 1000, "black": 1000, "expect": "failed"},
   mv(3000, "e2e4")]),
]

def run(setup, steps):
    m = g.create_model(1, 1000)
    mgr = LedgerManager(); mgr.initialize_with_model(m); mgr.set_max_accepted_timestamp(CEILING)
    if setup:
        assert mgr.issue_command_ex(g.SetupPositionCommand(1, setup["fen"], setup["w"], setup["b"]), 1500) == 0
    names = {0: "executed", 1: "failed", 2: "norm", 3: "mismatch", 4: "regression", 5: "toolarge", 6: "seqmismatch"}
    got = []
    for s in steps:
        mid = 2 if s.get("wrongModel") else 1
        op = s["op"]
        if op == "move": c = g.MoveCommand(mid, m.parseUci(s["uci"]))
        elif op == "resign": c = g.ResignCommand(mid, s["color"])
        elif op == "tick": c = g.TickCommand(mid)
        elif op == "new": c = g.NewGameCommand(mid, s["base"], s["inc"])
        elif op == "setup": c = g.SetupPositionCommand(mid, s["fen"], s["white"], s["black"])
        r = mgr.issue_command_ex(c, s["ts"], s.get("seq", -1))
        got.append(names[r])
    v = m.view()
    return {"fen": v.fen(), "status": v.getStatus(), "result": v.getResult(), "moveCount": v.getMoveCount(),
            "totalElapsed": v.getTotalElapsed(), "white": v.clockOf(1), "black": v.clockOf(-1), "gamesPlayed": v.getGamesPlayed(),
            "moveTimes": [v.getMoveTime(i) for i in range(v.getMoveCount())], "sequence": v.get_total_commands_executed()}, got

def main():
    spec = {"ceiling": CEILING, "perft": [{"name": n, "fen": f, "depth": d, "nodes": c} for n, f, d, c in SPEC_PERFT], "games": []}
    for name, why, setup, steps in GAMES:
        exp, got = run(setup, steps)
        for s, r in zip(steps, got):
            want = s.get("expect", "executed")
            assert r == want, "%s: step %r gave %s, wanted %s" % (name, s, r, want)
        spec["games"].append({"name": name, "why": why, "setup": setup, "steps": steps, "expect": exp})
        print("%-34s status=%d result=%d moves=%d elapsed=%-6d wc=%-6d bc=%-6d %s" % (name, exp["status"], exp["result"], exp["moveCount"], exp["totalElapsed"], exp["white"], exp["black"], exp["fen"]))
    json.dump(spec, open(os.path.join(here, "rules_spec.json"), "w"), indent=1)

main()
