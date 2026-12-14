#!/usr/bin/env python3
"""Negative tests for the LRL checker: const violations and other rule breaks must be rejected at generation time."""
import os, sys, tempfile
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, ".."))
from lrl_front import parse_and_check, LrlError

SKELETON = """module t;
class Box {
    int v = 0;
    list<int> xs = new list<int>();
    const int get() { return v; }
    void set(int x) { v = x; }
}
notification Ping { int n; }
model M {
    Box b = new Box();
    int n = 0;
    list<int> ys = new list<int>();
    void initialSetup(long timestamp) { n = 1; }
    const int getN() { return n; }
    %s
}
command C { bool execute(M model, long timestamp, long sequence) { return true; } }
"""

POSITIVE = [
    ("skeleton is valid", ""),
    ("const method may copy and mutate the copy", "const int ok() { Box c = b.copy(); c.set(4); return c.get(); }"),
    ("mutator may change fields", "void bump() { n = n + 1; b.set(n); }"),
    ("notify from non-const model method", "void ping() { notify(new Ping(n)); }"),
]

NEGATIVE = [
    ("const method assigns a field", "const int bad() { n = 5; return n; }", "const method modifies state"),
    ("const method calls a mutator on a field", "const int bad() { b.set(3); return 1; }", "const"),
    ("const method adds to a list field", "const int bad() { ys.add(1); return 1; }", "const"),
    ("const method assigns through an object field", "const int bad() { b.v = 3; return 1; }", ""),
    ("returning internal list", "const list<int> bad() { return ys; }", "do not return internal state"),
    ("returning internal object", "const Box bad() { return b; }", "do not return internal state"),
    ("reference alias without copy", "void bad() { Box q = b; q.set(1); }", "requires new"),
    ("static method touching state", "static int bad() { return n; }", "static"),
    ("type mismatch", 'int bad() { return "x"; }', "type mismatch"),
    ("unknown name", "int bad() { return nope; }", "unknown name"),
    ("private field of another class", "const int bad() { return b.v; }", "private"),
    ("notify from const method", "const int bad() { notify(new Ping(1)); return 1; }", "notify"),
    ("comparing lists", "const bool bad() { return ys == ys; }", "cannot compare"),
    ("missing return", "int bad() { if (n > 0) { return 1; } }", "not all paths return"),
    ("assigning to a constant", "void bad() { n = 1; }\n    const int K = 1;", ""),
    ("non-bool condition", "void bad() { if (n) { n = 1; } }", "condition must be bool"),
    ("double declaration", "void bad() { int a = 1; int a = 2; }", "already declared"),
    ("calling instance method from static", "static int bad() { return getN(); }", "static"),
]

STRUCTURAL = [
    ("command with extra method", SKELETON.replace("return true; }", "return true; } int other() { return 1; }") % "", "only define execute"),
    ("missing initialSetup", SKELETON.replace("void initialSetup(long timestamp) { n = 1; }", "") % "", "initialSetup"),
    ("two models", SKELETON % "" + "model N { void initialSetup(long timestamp) { } }", "exactly one model"),
    ("duplicate field", SKELETON.replace("int n = 0;", "int n = 0; int n = 1;") % "", "duplicate field"),
    ("wrong execute signature", SKELETON.replace("long sequence", "int sequence") % "", "needs 'bool execute"),
]

def check(src):
    with tempfile.NamedTemporaryFile("w", suffix=".lrl", delete=False) as f:
        f.write(src); path = f.name
    try:
        parse_and_check(path); return None
    except LrlError as e:
        return str(e)
    finally:
        os.unlink(path)

bad = 0
for name, body in POSITIVE:
    err = check(SKELETON % body)
    if err is not None: bad += 1; print("FAIL (should be accepted) %s: %s" % (name, err))
for name, body, frag in NEGATIVE:
    err = check(SKELETON % body)
    if err is None: bad += 1; print("FAIL (should be rejected) %s" % name)
    elif frag and frag not in err: bad += 1; print("FAIL %s: wrong message: %s" % (name, err))
for name, src, frag in STRUCTURAL:
    err = check(src)
    if err is None: bad += 1; print("FAIL (should be rejected) %s" % name)
    elif frag not in err: bad += 1; print("FAIL %s: wrong message: %s" % (name, err))
total = len(POSITIVE) + len(NEGATIVE) + len(STRUCTURAL)
print("checker tests: %d cases, %s" % (total, "FAILED %d" % bad if bad else "all passed"))
sys.exit(1 if bad else 0)
