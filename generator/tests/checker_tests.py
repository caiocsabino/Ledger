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
data D { int Limit = 3; bool Flag = true; list<int> Steps = [1, 2]; }
player model M {
    Box b = new Box();
    int n = 0;
    list<int> ys = new list<int>();
    void initialSetup() { n = 1; }
    const int getN() { return n; }
    %s
}
command C { bool execute(M model, long timestamp, long sequence) { return true; } }
"""

# a game with multiplayer sessions: the session model, its commands, the hooks and the server's referee
SESSIONS = """module s;
data D { int Win = 3; }
session model Table {
    list<int> scores = new list<int>();
    int turn = 0;
    void initialSetup(int seats) { for i in 0..seats { scores.add(0); } }
    const int getTurn() { return turn; }
    const int seatCount() { return scores.size(); }
    void play(int seat) { scores[seat] = scores[seat] + 1; turn = (turn + 1) %% scores.size(); }
}
session command Play { int amount = 1; bool execute(Table table, int seat, long timestamp, long sequence) {
    if (table.getTurn() != seat) { return false; } table.play(seat); return true; } }
player model P {
    int points = 0;
    void initialSetup() { }
    void sessionJoined(Table table, int seat) { points = points + 0; }
    bool sessionChanged(Table table, int seat) { if (table.getTurn() == 0) { points = points + data().Win; } return true; }
}
referee R {
    const int seats() { return 4; }
    const bool canAct(Table table, int seat) { return table.getTurn() == seat; }
    const string result(Table table) { return "ongoing"; }
}
%s
"""

POSITIVE = [
    ("skeleton is valid", ""),
    ("const method may copy and mutate the copy", "const int ok() { Box c = b.copy(); c.set(4); return c.get(); }"),
    ("mutator may change fields", "void bump() { n = n + 1; b.set(n); }"),
    ("notify from non-const model method", "void ping() { notify(new Ping(n)); }"),
    ("data is read with data()", "const int limit() { return data().Limit + n; }"),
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
    ("assigning to data", "void bad() { data().Limit = 4; }", ""),
    ("adding to a data list", "void bad() { data().Steps.add(4); }", ""),
]

STRUCTURAL = [
    ("command with extra method", SKELETON.replace("return true; }", "return true; } int other() { return 1; }") % "", "only define execute"),
    ("missing initialSetup", SKELETON.replace("void initialSetup() { n = 1; }", "") % "", "initialSetup"),
    ("two player models", SKELETON % "" + "player model N { void initialSetup() { } }", "player model"),
    ("duplicate field", SKELETON.replace("int n = 0;", "int n = 0; int n = 1;") % "", "duplicate field"),
    ("wrong execute signature", SKELETON.replace("long sequence", "int sequence") % "", "needs 'bool execute"),
    ("no data", SKELETON.replace("data D { int Limit = 3; bool Flag = true; list<int> Steps = [1, 2]; }", "") % "", "data"),
    ("data field that is not a literal", SKELETON.replace("int Limit = 3;", "int Limit = 1 + 2;") % "", "literal"),
    ("data field of a class type", SKELETON.replace("bool Flag = true;", "Box Flag = new Box();") % "", "data"),
    ("data with a method", SKELETON.replace("list<int> Steps = [1, 2]; }", "list<int> Steps = [1, 2]; int f() { return 1; } }") % "", "data"),
]

SESSION_POSITIVE = [("a game with sessions is valid", "")]

SESSION_STRUCTURAL = [
    ("sessions without sessionChanged", SESSIONS.replace("bool sessionChanged(Table table, int seat)", "bool other(Table table, int seat)") % "",
     "sessionChanged"),
    ("session initialSetup without seats", SESSIONS.replace("void initialSetup(int seats) {", "void initialSetup() { int seats = 2;") % "",
     "initialSetup"),
    ("session command with a player signature", SESSIONS.replace("Table table, int seat, long timestamp", "Table table, long timestamp") % "",
     "execute"),
    ("a referee that changes the session", SESSIONS.replace("const bool canAct(Table table, int seat) { return table.getTurn() == seat; }",
                                                            "const bool canAct(Table table, int seat) { table.play(seat); return true; }") % "", ""),
    ("a referee method that is not const", SESSIONS.replace("const int seats()", "int seats()") % "", "const"),
    ("a referee with a field", SESSIONS.replace("referee R {", "referee R { int x = 0;") % "", "field"),
    ("a player hook that changes the session", SESSIONS.replace("points = points + 0;", "table.play(seat);") % "", ""),
    ("two session models", SESSIONS % "session model U { void initialSetup(int seats) { } }", "session model"),
    ("a session command without a session model", SKELETON % "" + "session command X { bool execute(M m, int seat, long t, long s) { return true; } }",
     "session"),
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
for name, body in SESSION_POSITIVE:
    err = check(SESSIONS % body)
    if err is not None: bad += 1; print("FAIL (should be accepted) %s: %s" % (name, err))
for name, src, frag in STRUCTURAL + SESSION_STRUCTURAL:
    err = check(src)
    if err is None: bad += 1; print("FAIL (should be rejected) %s" % name)
    elif frag not in err: bad += 1; print("FAIL %s: wrong message: %s" % (name, err))
total = len(POSITIVE) + len(NEGATIVE) + len(STRUCTURAL) + len(SESSION_POSITIVE) + len(SESSION_STRUCTURAL)
print("checker tests: %d cases, %s" % (total, "FAILED %d" % bad if bad else "all passed"))
sys.exit(1 if bad else 0)
