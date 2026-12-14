#!/usr/bin/env python3
"""Black-box conformance suite for the chess ledger servers (C++, Java, Python).

usage: conformance.py --ports 8080,8081,8082 [--seed 7]
Every check runs against every server; a local Python reference model predicts the expected state hash, and the
canonical /state bodies of all servers must be byte-identical.
"""
import argparse, http.client, json, os, random, sys, time
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "..", "..", "python")); sys.path.insert(0, os.path.join(here, "..", "build", "python"))
import chess_gen as g
from ledger import LedgerManager
from sync import state_hash

passed = failed = 0
failures = []

def ok(cond, label, detail=""):
    global passed, failed
    if cond: passed += 1
    else:
        failed += 1; failures.append("%s %s" % (label, detail)); print("  FAIL", label, detail)

class Api:
    def __init__(self, port, name): self.port, self.name = port, name
    def call(self, method, path, body=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            data = raw if raw is not None else (json.dumps(body) if body is not None else None)
            c.request(method, path, body=data.encode() if isinstance(data, str) else data)
            r = c.getresponse(); text = r.read().decode("utf-8", "replace")
            return r.status, text
        except (ConnectionError, http.client.HTTPException, OSError) as e:
            return -1, str(e)
        finally:
            c.close()
    def new(self, mid, ts=1000): return self.call("POST", "/new", {"modelId": mid, "timestamp": ts})
    def state(self, mid): return self.call("GET", "/state?model=%d" % mid)
    def sync(self, mid, cmds, cs=None, ch=None):
        b = {"modelId": mid, "commands": cmds}
        if cs is not None: b["clientSeq"] = cs
        if ch is not None: b["clientHash"] = ch
        return self.call("POST", "/sync", b)

def J(text):
    try: return json.loads(text)
    except ValueError: return None

class Ref:
    """Local reference model (the generated Python game) used to predict expected hashes."""
    def __init__(self, mid, now=1000):
        self.m = g.create_model(mid, now); self.mgr = LedgerManager(); self.mgr.initialize_with_model(self.m)
        self.mgr.set_max_accepted_timestamp(10 ** 13)
    def apply(self, cmd, ts): return self.mgr.issue_command_ex(cmd, ts, cmd.get_sequence_number() if cmd.get_sequence_number() >= 0 else -1)
    def hash(self): return state_hash(self.m.serialize())
    def seq(self): return self.m.get_total_commands_executed()
    def view(self): return self.m.view()

def mvcmd(mid, ts, seq, move): return {"m_modelID": mid, "m_timestamp": ts, "m_sequenceNumber": seq, "m_commandID": "MoveCommand", "move": move}

def statuses(text):
    r = J(text); return [x["status"] for x in r["results"]] if r else None

# ---------------------------------------------------------------------------- tests (one server)
def t_basic_lifecycle(api, base):
    mid = base + 1
    st, t = api.call("GET", "/health"); ok(st == 200 and J(t) == {"ok": True}, "health")
    st, t = api.new(mid); r = J(t)
    ok(st == 200 and r["seq"] == 0 and r["ok"], "new model 200", t[:100])
    ref = Ref(mid)
    ok(r["hash"] == ref.hash(), "initial hash equals reference", "%s vs %s" % (r["hash"], ref.hash()))
    st, t = api.new(mid); ok(st == 409, "duplicate /new is 409", str(st))
    st, t = api.state(mid); ok(st == 200 and J(t)["hash"] == ref.hash(), "state after new")
    return ref

def t_input_validation(api, base):
    mid = base + 2
    bad_new = [("not json", "{{{"), ("array root", "[1]"), ("empty", ""), ("model string", '{"modelId":"1","timestamp":0}'),
               ("model float", '{"modelId":1.5,"timestamp":0}'), ("model negative", '{"modelId":-1,"timestamp":0}'),
               ("model too big", '{"modelId":4294967296,"timestamp":0}'), ("model huge", '{"modelId":99999999999999999999,"timestamp":0}'),
               ("ts missing", '{"modelId":5}'), ("ts negative", '{"modelId":5,"timestamp":-1}'), ("ts above ceiling", '{"modelId":5,"timestamp":10000000000001}'),
               ("ts float", '{"modelId":5,"timestamp":1e3}'), ("nan", '{"modelId":5,"timestamp":NaN}'), ("deep nesting", "[" * 5000 + "]" * 5000),
               ("null", "null"), ("leading zero", '{"modelId":01,"timestamp":0}')]
    for name, raw in bad_new:
        st, t = api.call("POST", "/new", raw=raw); ok(st == 400, "/new rejects %s" % name, "status %s" % st)
    st, t = api.call("POST", "/new", raw="x" * (2 << 20)); ok(st in (413, -1), "/new rejects 2MB body", str(st))
    ok(api.call("GET", "/health")[0] == 200, "server alive after bad inputs")
    for path in ["/state", "/state?model=", "/state?model=abc", "/state?model=-1", "/state?model=99999999999999999999", "/state?model=424242", "/nothing"]:
        st, t = api.call("GET", path); ok(st == 404, "GET %s is 404" % path, str(st))
    st, t = api.call("DELETE", "/state?model=1"); ok(st == 404, "unknown method/route 404", str(st))
    st, t = api.call("POST", "/sync", raw="oops"); ok(st == 400, "/sync bad json 400")
    st, t = api.call("POST", "/sync", {"modelId": 424242, "commands": []}); ok(st == 404, "/sync unknown model 404")
    st, t = api.call("POST", "/sync", {"modelId": "x", "commands": []}); ok(st == 404, "/sync bad modelId type 404")
    api.new(mid)
    for name, body in [("commands missing", {"modelId": mid}), ("commands not array", {"modelId": mid, "commands": {}}),
                       ("too many", {"modelId": mid, "commands": [{}] * 1001})]:
        st, t = api.call("POST", "/sync", body); ok(st == 400, "/sync %s -> 400" % name, str(st))

def t_command_validation(api, base):
    mid = base + 3; api.new(mid); ref = Ref(mid)
    mv = ref.view().parseUci("e2e4")
    good = mvcmd(mid, 2000, 0, mv)
    def one(cmd):
        st, t = api.sync(mid, [cmd]); r = J(t); return (r["results"][0]["status"] if r and r.get("results") else "HTTP %s" % st)
    cases = [("not an object", 5, "invalid"), ("unknown id", dict(good, m_commandID="Nope"), "invalid"),
             ("missing move", {k: v for k, v in good.items() if k != "move"}, "invalid"),
             ("move as string", dict(good, move="e2e4"), "invalid"), ("move float", dict(good, move=1.5), "invalid"),
             ("move too big", dict(good, move=2 ** 40), "invalid"), ("move null", dict(good, move=None), "invalid"),
             ("move bool", dict(good, move=True), "invalid"),
             ("missing header", {k: v for k, v in good.items() if k != "m_timestamp"}, "invalid"),
             ("negative ts", dict(good, m_timestamp=-5), "invalid"), ("seq below -1", dict(good, m_sequenceNumber=-2), "invalid"),
             ("no sequence (-1)", dict(good, m_sequenceNumber=-1), "invalid"),
             ("model id mismatch", dict(good, m_modelID=mid + 1), "rejected:model mismatch"),
             ("model id negative", dict(good, m_modelID=-1), "invalid"),
             ("cheat command", {"m_modelID": mid, "m_timestamp": 2000, "m_sequenceNumber": 0, "m_commandID": "SetupPositionCommand",
                                "fen": "8/8/8/8/8/8/8/K6k w - - 0 1", "whiteMs": 1000, "blackMs": 1000}, "rejected:cheat command"),
             ("ts too large", dict(good, m_timestamp=10 ** 13 + 1), "rejected:timestamp too large")]
    for name, cmd, want in cases:
        got = one(cmd); ok(got.startswith(want), "command %s -> %s" % (name, want), "got %s" % got)
    st, t = api.state(mid); ok(J(t)["seq"] == 0 and J(t)["hash"] == ref.hash(), "nothing above changed the model", t[:120])
    ok(one(good) == "executed", "valid command executes after all that")

def t_sequence_semantics(api, base):
    mid = base + 4; api.new(mid); ref = Ref(mid)
    v = ref.view()
    scratch = Ref(mid); ints = []
    for u in ("e2e4", "e7e5", "g1f3", "b8c6"):          # parseUci only knows moves legal in the *current* position
        ints.append(scratch.view().parseUci(u)); scratch.mgr.issue_command_ex(g.MoveCommand(mid, ints[-1]), 1000 + 1000 * len(ints))
    e2e4, e7e5, g1f3, b8c6 = ints
    c0, c1, c2, c3 = mvcmd(mid, 2000, 0, e2e4), mvcmd(mid, 3000, 1, e7e5), mvcmd(mid, 4000, 2, g1f3), mvcmd(mid, 5000, 3, b8c6)
    st, t = api.sync(mid, [c2]); ok(statuses(t) == ["buffered"], "future command is buffered", t[:150])
    st, t = api.sync(mid, [c2]); ok(statuses(t) == ["duplicate"], "buffered duplicate", t[:150])
    st, t = api.sync(mid, [dict(c2, move=e7e5)]); ok(statuses(t) == ["conflict"], "different content for a buffered sequence = conflict", t[:150])
    st, t = api.sync(mid, [c0]); ok(statuses(t) == ["executed"], "in-order command executes", t[:150])
    st, t = api.sync(mid, [c1]); ok(statuses(t) == ["executed", "executed"], "gap filled: buffered successor drains", t[:150])
    for c in (c0, c1, c2): ref.mgr.issue_command_ex(g.MoveCommand(mid, c["move"]), c["m_timestamp"])
    st, t = api.state(mid); ok(J(t)["seq"] == 3 and J(t)["hash"] == ref.hash(), "state after drain equals reference")
    st, t = api.sync(mid, [c0]); ok(statuses(t) == ["duplicate"], "replay of executed command is a duplicate")
    st, t = api.sync(mid, [dict(c0, move=g_other(v))]); ok(statuses(t) == ["conflict"], "other content for an executed sequence = conflict")
    st, t = api.sync(mid, [mvcmd(mid, 6000, 3, v.parseUci("a2a3"))]); ok(statuses(t) == ["failed"], "illegal command (black to move) is 'failed'", t[:150])
    st, t = api.state(mid); ok(J(t)["seq"] == 4, "failed command consumed a sequence number", t[:100])
    ref.mgr.issue_command_ex(g.MoveCommand(mid, v.parseUci("a2a3")), 6000)
    ok(J(t)["hash"] == ref.hash(), "hash after failed command equals reference")
    st, t = api.sync(mid, [mvcmd(mid, 3500, 4, b8c6)]); ok(statuses(t) == ["rejected:timestamp regression"], "timestamp regression rejected", t[:150])
    st, t = api.state(mid); ok(J(t)["seq"] == 4, "rejected command did not consume a sequence number")
    # claimed hash handling
    st, t = api.sync(mid, [], cs=4, ch=ref.hash()); ok(J(t)["inSync"] is True, "inSync true for matching seq+hash")
    st, t = api.sync(mid, [], cs=4, ch="0" * 16); ok(J(t)["inSync"] is False, "inSync false for wrong hash")
    st, t = api.sync(mid, [], cs=3, ch=ref.hash()); ok(J(t)["inSync"] is False, "inSync false for wrong seq")
    st, t = api.sync(mid, []); ok(J(t)["inSync"] is False, "inSync false when client sent nothing")

def g_other(view): return view.parseUci("d2d4")

def t_buffer_limits(api, base):
    mid = base + 5; api.new(mid)
    cmds = [mvcmd(mid, 2000 + i, 1000 + i, 0) for i in range(300)]
    out = []
    for i in range(0, 300, 100): out += statuses(api.sync(mid, cmds[i:i + 100])[1])
    ok(out.count("buffered") == 256 and out.count("rejected:pending buffer full") == 44, "pending buffer capped at 256",
       "buffered=%d full=%d" % (out.count("buffered"), out.count("rejected:pending buffer full")))
    st, t = api.state(mid); ok(J(t)["seq"] == 0, "buffering never touches the model")

def t_chess_flow(api, base):
    """A full game with clock accounting, driven in shuffled batches, compared to the reference after every batch."""
    mid = base + 6; api.new(mid); ref = Ref(mid); rng = random.Random(base)
    ts = 1000; seqn = 0
    for batch in range(12):
        cmds = []
        for _ in range(6):
            v = ref.view()
            if v.getStatus() != 0: break
            legal = v.legalMoves()
            ts += rng.randint(100, 30000)
            mv = rng.choice(legal)
            cmd = g.MoveCommand(mid, mv); res = ref.mgr.issue_command_ex(cmd, ts)
            cmds.append(json.loads(cmd.serialize()))
        rng.shuffle(cmds)
        if cmds and batch % 3 == 0: cmds.append(cmds[0])
        st, t = api.sync(mid, cmds, cs=ref.seq(), ch=ref.hash()); r = J(t)
        ok(st == 200 and r["inSync"] is True, "batch %d in sync with reference" % batch, t[:200])
        if ref.view().getStatus() != 0: break

def t_timeout_over_wire(api, base):
    mid = base + 7; api.new(mid); ref = Ref(mid)
    tick = g.TickCommand(mid); ref.mgr.issue_command_ex(tick, 700000)
    st, t = api.sync(mid, [json.loads(tick.serialize())], cs=ref.seq(), ch=ref.hash()); r = J(t)
    ok(r["inSync"] and ref.view().getStatus() == 7, "timeout via TickCommand agrees with reference", t[:160])
    mv = g.MoveCommand(mid, 0); ref.mgr.issue_command_ex(mv, 800000)
    st, t = api.sync(mid, [json.loads(mv.serialize())], cs=ref.seq(), ch=ref.hash()); ok(J(t)["inSync"], "moves after game over fail identically")

def t_concurrency(api, base):
    import threading
    mid = base + 8; api.new(mid); ref = Ref(mid)
    v = ref.view(); mv = v.parseUci("e2e4"); c0 = mvcmd(mid, 2000, 0, mv)
    results = []
    def worker(): results.append(statuses(api.sync(mid, [c0])[1]))
    ts = [threading.Thread(target=worker) for _ in range(16)]
    [t.start() for t in ts]; [t.join() for t in ts]
    flat = [s[0] for s in results if s]
    ok(flat.count("executed") == 1 and flat.count("duplicate") == 15, "16 racing identical commands: exactly one executes", str(flat))

TESTS = [t_basic_lifecycle, t_input_validation, t_command_validation, t_sequence_semantics, t_buffer_limits, t_chess_flow, t_timeout_over_wire, t_concurrency]

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--ports", required=True); ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    names = ["server:%s" % p for p in a.ports.split(",")]
    apis = [Api(int(p), n) for p, n in zip(a.ports.split(","), names)]
    base = (int(time.time()) % 100000) * 100 + a.seed * 1000000
    for api in apis:
        print("== %s" % api.name)
        for t in TESTS:
            before = failed
            try: t(api, base)
            except Exception as e:
                ok(False, "%s crashed" % t.__name__, repr(e))
            print("  %-24s %s" % (t.__name__, "ok" if failed == before else "FAILED"))
    if len(apis) > 1:
        print("== cross-language equality")
        for mid in [base + i for i in (1, 3, 4, 6, 7)]:
            bodies = [api.state(mid)[1] for api in apis]
            ok(len(set(bodies)) == 1, "state of model %d byte-identical on all servers" % mid,
               "; ".join("%s=%s" % (n, state_hash(b)) for n, b in zip(names, bodies)))
    print("\n%d passed, %d failed" % (passed, failed))
    sys.exit(1 if failed else 0)

main()
