#!/usr/bin/env python3
"""Python chess console client: plays against the server with local-first commands and batched sync.

usage: client_main.py [--port 8082] [--model 1] [--moves 60] [--batch 5] [--seed 1]
                      [--scenario random|foolsmate|timeout] [--shuffle] [--dup] [--tamper] [--verbose]
Exit code 0 iff final client and server state hashes match.
"""
import argparse, json, os, random, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "..", "..", "python")); sys.path.insert(0, os.path.join(here, "..", "build", "python"))
import chess_gen as g
from ledger import LedgerListener
from sync import ClientLedger, state_hash
from service import http_transport

PIECES = {0: ".", 1: "P", 2: "N", 3: "B", 4: "R", 5: "Q", 6: "K"}


def board(view):
    rows = []
    for r in range(7, -1, -1):
        row = ""
        for f in range(8):
            p = view.pieceAt(r * 8 + f)
            c = PIECES[abs(p)]
            row += (c if p > 0 else c.lower()) + " "
        rows.append("%d %s" % (r + 1, row))
    rows.append("  a b c d e f g h")
    return "\n".join(rows)


class Printer(LedgerListener):
    def __init__(self, verbose): self.verbose = verbose; self.count = {}
    def on_ledger_event(self, event_id, n):
        self.count[event_id] = self.count.get(event_id, 0) + 1
        if self.verbose: print("  event", n.describe())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8082); ap.add_argument("--model", type=int, default=1)
    ap.add_argument("--moves", type=int, default=60); ap.add_argument("--batch", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1); ap.add_argument("--scenario", default="random")
    ap.add_argument("--shuffle", action="store_true"); ap.add_argument("--dup", action="store_true")
    ap.add_argument("--tamper", action="store_true"); ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    now = 1_000_000
    cl = ClientLedger(g, http_transport("127.0.0.1", a.port), a.model, now)
    cl.connect(now)
    pr = Printer(a.verbose)
    cl.add_listener(pr)
    synced_ok = 0
    def flush():
        nonlocal synced_ok
        order = (lambda c: rng.sample(c, len(c))) if a.shuffle else None
        ok = cl.sync(order=order, dup=a.dup, tamper=("deadbeefdeadbeef" if a.tamper else None))
        synced_ok += 1 if ok else 0
        if a.verbose: print("sync:", "in sync" if ok else "RESYNC", [(r["seq"], r["status"]) for r in cl.last_results])
    v = cl.view()
    if a.scenario == "foolsmate":
        script = ["f2f3", "e7e5", "g2g4", "d8h4"]
        for i, u in enumerate(script):
            now += 1500; cl.issue(g.MoveCommand(a.model, v.parseUci(u)), now)
    elif a.scenario == "timeout":
        now += 650_000; cl.issue(g.TickCommand(a.model), now)
    else:
        for i in range(a.moves):
            v = cl.view()
            if v.getStatus() != 0: break
            legal = v.legalMoves()
            if not legal: break
            now += rng.randint(200, 20000)
            cl.issue(g.MoveCommand(a.model, rng.choice(legal)), now)
            if (i + 1) % a.batch == 0: flush()
    flush()
    if not a.tamper: pass
    st, text = cl.transport("GET", "/state?model=%d" % a.model, "")
    srv = json.loads(text)
    mine = state_hash(cl.model.serialize())
    v = cl.view()
    print(board(v))
    print("fen:", v.fen())
    print("status=%d result=%d moves=%d elapsed=%dms white=%dms black=%dms" % (
        v.getStatus(), v.getResult(), v.getMoveCount(), v.getTotalElapsed(), v.remainingTime(1, now), v.remainingTime(-1, now)))
    print("events:", dict(sorted(pr.count.items())), "resyncs:", cl.resyncs, "server_hash:", srv["hash"], "client_hash:", mine)
    ok = srv["hash"] == mine
    print("IN SYNC" if ok else "OUT OF SYNC")
    return 0 if ok else 1

sys.exit(main())
