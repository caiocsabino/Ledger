#!/usr/bin/env python3
"""Python rules test: runs tests/rules_spec.json against the generated Python game."""
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "..", "..", "python")); sys.path.insert(0, os.path.join(here, "..", "build", "python"))
import chess_gen as g
from ledger import LedgerManager

spec = json.load(open(sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "rules_spec.json")))
fails = 0
NAMES = {0: "executed", 1: "failed", 2: "norm", 3: "mismatch", 4: "regression", 5: "toolarge", 6: "seqmismatch"}

def check(label, ok, detail=""):
    global fails
    if not ok:
        fails += 1; print("FAIL %s %s" % (label, detail))

for t in spec["perft"]:
    p = g.Position.start()
    assert p.setFen(t["fen"])
    n = p.perft(t["depth"])
    check("perft " + t["name"], n == t["nodes"], "got %d want %d" % (n, t["nodes"]))

for gm in spec["games"]:
    m = g.create_model(1, 1000)
    mgr = LedgerManager(); mgr.initialize_with_model(m); mgr.set_max_accepted_timestamp(spec["ceiling"])
    if gm["setup"]:
        s = gm["setup"]; assert mgr.issue_command_ex(g.SetupPositionCommand(1, s["fen"], s["w"], s["b"]), 1500) == 0
    for i, s in enumerate(gm["steps"]):
        mid = 2 if s.get("wrongModel") else 1
        op = s["op"]
        if op == "move": c = g.MoveCommand(mid, m.parseUci(s["uci"]))
        elif op == "resign": c = g.ResignCommand(mid, s["color"])
        elif op == "tick": c = g.TickCommand(mid)
        elif op == "new": c = g.NewGameCommand(mid, s["base"], s["inc"])
        else: c = g.SetupPositionCommand(mid, s["fen"], s["white"], s["black"])
        r = NAMES[mgr.issue_command_ex(c, s["ts"], s.get("seq", -1))]
        check("%s step %d" % (gm["name"], i), r == s.get("expect", "executed"), "got %s" % r)
    v, e = m.view(), gm["expect"]
    got = {"fen": v.fen(), "status": v.getStatus(), "result": v.getResult(), "moveCount": v.getMoveCount(), "totalElapsed": v.getTotalElapsed(),
           "white": v.clockOf(1), "black": v.clockOf(-1), "gamesPlayed": v.getGamesPlayed(),
           "moveTimes": [v.getMoveTime(i) for i in range(v.getMoveCount())], "sequence": v.get_total_commands_executed()}
    for k in e:
        check("%s.%s" % (gm["name"], k), got[k] == e[k], "got %r want %r" % (got[k], e[k]))
    # the serialized model must survive a save/load round trip unchanged
    again = g.load_model(m.serialize())
    check(gm["name"] + " roundtrip", again.serialize() == m.serialize())

print("python rules test: %d perft, %d games, %s" % (len(spec["perft"]), len(spec["games"]), "FAILED %d" % fails if fails else "all passed"))
sys.exit(1 if fails else 0)
