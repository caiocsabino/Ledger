"""Python emitter: LRL -> modules on the Python ledger framework (ledger/python).

    logic/game_logic.py    consts, classes, the player and session models, their commands, GAME (a ledger.Game)
    data/game_data.py      the data class, data() and load_data()
    server/game_server.py  REFEREE (a ledger.Referee, or None), only used by the server's workers
"""
import keyword
from lrl_front import is_list, elem, is_prim, is_ref
from emit_common import cap, json_keys

RESERVED = set(keyword.kwlist) | {"list", "str", "len", "abs", "min", "max", "int", "id", "type", "set", "dict", "sum", "range",
                                  "map", "filter", "all", "any", "object", "bool", "float", "chr", "ord", "idiv", "imod", "ix", "self",
                                  "json_str", "copy", "data", "json", "req", "to_int", "to_long", "to_bool", "to_str", "to_list"}

def mangle(n):
    return n + "_" if n in RESERVED else n

class PyEmitter:
    def __init__(self, mod, source_name):
        self.mod = mod
        self.src = source_name
        self.out = []
        self.cls = None
        self.player, self.session, self.data, self.referee = mod.player_model, mod.session_model, mod.data, mod.referee

    def text(self):
        text = "\n".join(self.out) + "\n"
        self.out = []
        return text

    # ------------------------------------------------------------ expressions
    def lit_default(self, t):
        if t in ("int", "long"): return "0"
        if t == "bool": return "False"
        if t == "string": return '""'
        if is_list(t): return "[]"
        return "%s()" % t

    def e(self, n):
        k = n.kind
        if k in ("int", "long"): return str(n.val)
        if k == "bool": return "True" if n.val else "False"
        if k == "str": return repr(n.val)
        if k == "name":
            if n.res == "field": return "self._" + n.name
            if n.res in ("const", "class"): return n.name
            return mangle(n.name)
        if k == "field": return "%s._%s" % (self.e(n.obj), n.name)
        if k == "index": return "%s[ix(%s)]" % (self.e(n.obj), self.e(n.idx))
        if k == "un":
            if n.op == "!": return "(not %s)" % self.e(n.e)
            return "(%s%s)" % (n.op, self.e(n.e))
        if k == "bin":
            a, b, op = self.e(n.l), self.e(n.r), n.op
            if op == "&&": return "(%s and %s)" % (a, b)
            if op == "||": return "(%s or %s)" % (a, b)
            if op == "/": return "idiv(%s, %s)" % (a, b)
            if op == "%": return "imod(%s, %s)" % (a, b)
            return "(%s %s %s)" % (a, op, b)
        if k == "cond": return "(%s if %s else %s)" % (self.e(n.a), self.e(n.c), self.e(n.b))
        if k == "listlit": return "[%s]" % ", ".join(self.e(x) for x in n.elems)
        if k == "new": return self.new(n)
        if k == "call": return self.call(n)
        raise AssertionError(k)

    def new(self, n):
        t = n.nty
        if is_list(t):
            if not n.args: return "[]"
            return "[%s] * %s" % (self.e(n.args[1]), self.e(n.args[0]))
        c = self.mod.cls(t)
        if c.kind == "notification":
            return "%s(self.view(), %s)" % (t, ", ".join(self.e(a) for a in n.args))
        return "%s()" % t

    def copy_list(self, expr, t):
        if is_ref(elem(t)): return "[x.copy() for x in %s]" % expr
        return "list(%s)" % expr

    def call(self, n):
        b = getattr(n, "builtin", None)
        args = [self.e(a) for a in n.args]
        if b == "notify":
            return "self._notify_clients(%s)" % args[0]
        if b == "data":
            return "data()"
        if b == "copy":
            return "%s.copy()" % ("self" if n.obj is None else self.e(n.obj))
        if b and b.startswith("list."):
            o = self.e(n.obj)
            m = b[5:]
            if m == "size": return "len(%s)" % o
            if m == "add": return "%s.append(%s)" % (o, args[0])
            if m == "clear": return "%s.clear()" % o
            if m == "removeLast": return "%s.pop()" % o
            if m == "copy": return self.copy_list(o, n.obj.ty)
        if b == "str": return "str(%s)" % args[0]
        if b == "len": return "len(%s)" % args[0]
        if b == "charCode": return "ord(%s[%s])" % (args[0], args[1])
        if b == "substring": return "%s[%s:%s]" % tuple(args)
        if b in ("abs", "min", "max"): return "%s(%s)" % (b, ", ".join(args))
        if b in ("toInt", "toLong"): return "int(%s)" % args[0]
        m = n.method
        name = mangle(m.name)
        if m.static:
            return "%s.%s(%s)" % (n.target_cls.name, name, ", ".join(args))
        target = "self" if n.obj is None else self.e(n.obj)
        return "%s.%s(%s)" % (target, name, ", ".join(args))

    # ------------------------------------------------------------ statements
    def w(self, ind, line):
        self.out.append("    " * ind + line)

    def block(self, stmts, ind):
        if not stmts:
            self.w(ind, "pass"); return
        for s in stmts: self.stmt(s, ind)

    def stmt(self, s, ind):
        k = s.kind
        if k == "var":
            init = self.e(s.init) if s.init is not None else self.lit_default(s.vty)
            self.w(ind, "%s = %s" % (mangle(s.name), init))
        elif k == "assign":
            t = self.e(s.target)
            if s.op == "=": self.w(ind, "%s = %s" % (t, self.e(s.expr)))
            elif s.op == "/=": self.w(ind, "%s = idiv(%s, %s)" % (t, t, self.e(s.expr)))
            elif s.op == "%=": self.w(ind, "%s = imod(%s, %s)" % (t, t, self.e(s.expr)))
            else: self.w(ind, "%s %s %s" % (t, s.op, self.e(s.expr)))
        elif k == "expr":
            self.w(ind, self.e(s.expr))
        elif k == "if":
            self.w(ind, "if %s:" % self.e(s.cond)); self.block(s.then, ind + 1)
            els = s.els
            while els is not None:
                if len(els) == 1 and els[0].kind == "if":
                    n = els[0]
                    self.w(ind, "elif %s:" % self.e(n.cond)); self.block(n.then, ind + 1)
                    els = n.els
                else:
                    self.w(ind, "else:"); self.block(els, ind + 1); els = None
        elif k == "while":
            self.w(ind, "while %s:" % self.e(s.cond)); self.block(s.body, ind + 1)
        elif k == "for":
            self.w(ind, "for %s in range(%s, %s):" % (mangle(s.var), self.e(s.lo), self.e(s.hi))); self.block(s.body, ind + 1)
        elif k == "return":
            self.w(ind, "return" if s.expr is None else "return %s" % self.e(s.expr))
        elif k == "break": self.w(ind, "break")
        elif k == "continue": self.w(ind, "continue")

    # ------------------------------------------------------------ serialization helpers
    def ser(self, t, v, d=1):
        if t in ("int", "long"): return "str(%s)" % v
        if t == "bool": return "('true' if %s else 'false')" % v
        if t == "string": return "json_str(%s)" % v
        if is_list(t):
            x = "x%d" % d
            return "('[' + ','.join(%s for %s in %s) + ']')" % (self.ser(elem(t), x, d + 1), x, v)
        return "%s.to_json()" % v

    def deser(self, t, v, d=1):
        if t == "int": return "to_int(%s)" % v
        if t == "long": return "to_long(%s)" % v
        if t == "bool": return "to_bool(%s)" % v
        if t == "string": return "to_str(%s)" % v
        if is_list(t):
            x = "x%d" % d
            return "[%s for %s in to_list(%s)]" % (self.deser(elem(t), x, d + 1), x, v)
        return "%s.from_dict(%s)" % (t, v)

    def fields_json_expr(self, c, after_header=False):
        return ["'%s\"%s\":' + %s" % ("," if (i or after_header) else "", f.name, self.ser(f.ty, "self._" + f.name))
                for i, f in enumerate(c.fields)]

    def copy_expr(self, t, v):
        if is_list(t):
            return self.copy_list(v, t)
        if is_prim(t): return v
        return "%s.copy()" % v

    def load_lines(self, c, ind):
        self.w(ind, "only_keys(d, (%s))" % "".join('"%s", ' % k for k in json_keys(c)))
        for f in c.fields: self.w(ind, "self._%s = %s" % (f.name, self.deser(f.ty, 'req(d, "%s")' % f.name)))

    # ------------------------------------------------------------ declarations
    def method(self, m, ind, name=None):
        name = name or mangle(m.name)
        params = ", ".join(mangle(pn) for pt, pn in m.params)
        if m.static:
            self.w(ind, "@staticmethod")
            self.w(ind, "def %s(%s):" % (name, params))
        else:
            self.w(ind, "def %s(%s):" % (name, ("self, " + params) if params else "self"))
        self.block(m.body, ind + 1)
        self.w(ind, "")

    def field_inits(self, c, ind):
        for f in c.fields:
            init = self.e(f.init) if f.init is not None else self.lit_default(f.ty)
            self.w(ind, "self._%s = %s" % (f.name, init))

    def gen_class(self, c):
        self.w(0, "class %s:" % c.name)
        self.w(1, "def __init__(self):")
        if c.fields: self.field_inits(c, 2)
        else: self.w(2, "pass")
        self.w(0, "")
        self.w(1, "def copy(self):")
        self.w(2, "c = %s.__new__(%s)" % (c.name, c.name))
        for f in c.fields:
            self.w(2, "c._%s = %s" % (f.name, self.copy_expr(f.ty, "self._" + f.name)))
        self.w(2, "return c")
        self.w(0, "")
        self.w(1, "def to_json(self):")
        parts = self.fields_json_expr(c)
        self.w(2, "return '{' + %s + '}'" % (" + ".join(parts) if parts else "''"))
        self.w(0, "")
        self.w(1, "@staticmethod")
        self.w(1, "def from_dict(d):")
        self.w(2, "if type(d) is not dict:")
        self.w(3, 'raise JsonError("expected object")')
        self.w(2, "self = %s()" % c.name)
        self.load_lines(c, 2)
        self.w(2, "return self")
        self.w(0, "")
        for m in c.methods: self.method(m, 1)
        self.w(0, "")

    def gen_notification(self, c):
        self.w(0, "class %s(LedgerNotification):" % c.name)
        self.w(1, 'ID = "%s"' % c.name)
        self.w(0, "")
        params = "".join(", " + mangle(f.name) for f in c.fields)
        self.w(1, "def __init__(self, model%s):" % params)
        self.w(2, 'LedgerNotification.__init__(self, "%s", model)' % c.name)
        for f in c.fields: self.w(2, "self._%s = %s" % (f.name, mangle(f.name)))
        self.w(0, "")
        for f in c.fields:
            self.w(1, "def get%s(self):" % cap(f.name)); self.w(2, "return self._%s" % f.name); self.w(0, "")
        self.w(1, "def describe(self):")
        terms = ['"%s"' % c.name]
        for f in c.fields:
            v = "self._" + f.name
            terms.append("str(%s)" % v if f.ty != "bool" else '("1" if %s else "0")' % v)
        self.w(2, "return " + ' + "|" + '.join(terms))
        self.w(0, "")
        self.w(0, "")

    def gen_command(self, c):
        session = c.role == "session"
        base = "LedgerSessionCommand" if session else "LedgerCommand"
        self.w(0, "class %s(%s):" % (c.name, base))
        self.w(1, 'COMMAND_ID = "%s"' % c.name)
        self.w(0, "")
        params = "".join(", %s=None" % mangle(f.name) for f in c.fields)
        self.w(1, "def __init__(self, model_id=0%s):" % params)
        self.w(2, '%s.__init__(self, model_id, "%s")' % (base, c.name))
        for f in c.fields:
            default = self.e(f.init) if f.init is not None else self.lit_default(f.ty)
            self.w(2, "self._%s = %s if %s is None else %s" % (f.name, default, mangle(f.name), mangle(f.name)))
        self.w(0, "")
        for f in c.fields:
            self.w(1, "def get%s(self):" % cap(f.name)); self.w(2, "return self._%s" % f.name); self.w(0, "")
        self.w(1, "def serialize(self):")
        parts = self.fields_json_expr(c, after_header=True)
        self.w(2, "return self._header_json() + %s + '}'" % (" + ".join(parts) if parts else "''"))
        self.w(0, "")
        self.w(1, "@staticmethod")
        self.w(1, "def from_dict(d):")
        self.w(2, "self = %s()" % c.name)
        self.load_lines(c, 2)
        self.w(2, "return self._restore_header(d)")
        self.w(0, "")
        self.w(1, "def _execute(self, model, timestamp, sequence):")
        self.w(2, "return self.execute(model, %stimestamp, sequence)" % ("self._seat, " if session else ""))
        self.w(0, "")
        self.method(c.method("execute"), 1)
        self.w(0, "")

    def gen_model(self, c):
        player = c.role == "player"
        view = c.name + "View"
        self.w(0, "class %s(%s):" % (view, "LedgerPlayerModelView" if player else "LedgerModelView"))
        self.w(1, '"""Read-only facade: only the const methods of %s."""' % c.name)
        self.w(0, "")
        for m in c.methods:
            if m.const and not m.static:
                params = ", ".join(mangle(pn) for pt, pn in m.params)
                self.w(1, "def %s(self%s):" % (mangle(m.name), (", " + params) if params else ""))
                self.w(2, "return self._m.%s(%s)" % (mangle(m.name), params)); self.w(0, "")
        self.w(1, "pass"); self.w(0, ""); self.w(0, "")
        base = "LedgerPlayerModel" if player else "LedgerModel"
        self.w(0, "class %s(%s):" % (c.name, base))
        self.w(1, "def __init__(self):")
        self.w(2, "%s.__init__(self)" % base)
        self.field_inits(c, 2)
        self.w(0, "")
        self.w(1, "def view(self):")
        self.w(2, "if self._view is None:")
        self.w(3, "self._view = %s(self)" % view)
        self.w(2, "return self._view")
        self.w(0, "")
        self.w(1, "def serialize(self):")
        parts = self.fields_json_expr(c, after_header=True)
        prefix = "self._player_json_prefix()" if player else "self._ledger_json_prefix()"
        self.w(2, "return %s + %s + '}'" % (prefix, " + ".join(parts) if parts else "''"))
        self.w(0, "")
        self.w(1, "@staticmethod")
        self.w(1, "def from_dict(d):")
        self.w(2, "if type(d) is not dict:")
        self.w(3, 'raise JsonError("expected object")')
        self.w(2, "self = %s()" % c.name)
        if player:
            self.w(2, "self._restore_player(d, %s)" % ("%s.from_dict" % self.session.name if self.session else "_no_sessions"))
        else:
            self.w(2, "self._restore_ledger_from(d)")
        self.load_lines(c, 2)
        self.w(2, "return self")
        self.w(0, "")
        if player and self.session:
            self.w(1, "def _session_changed(self, session, seat):")
            self.w(2, "return self.sessionChanged(session, seat)"); self.w(0, "")
            if c.method("sessionJoined"):
                self.w(1, "def _session_joined(self, session, seat):")
                self.w(2, "self.sessionJoined(session, seat)"); self.w(0, "")
        for m in c.methods: self.method(m, 1)
        self.w(0, "")

    def gen_game(self):
        p, s, d = self.player.name, self.session, self.data.name
        self.w(0, "# ---------------------------------------------------------------- what the framework uses")
        self.w(0, "PLAYER_COMMANDS = {%s}" % ", ".join('"%s": %s' % (c.name, c.name) for c in self.mod.of("command", "player")))
        self.w(0, "SESSION_COMMANDS = {%s}" % ", ".join('"%s": %s' % (c.name, c.name) for c in self.mod.of("command", "session")))
        self.w(0, "CHEAT_COMMANDS = {%s}" % ", ".join('"%s"' % c.name for c in self.mod.of("command") if c.cheat))
        self.w(0, ""); self.w(0, "")
        self.w(0, "def _no_sessions(d):"); self.w(1, 'raise JsonError("this game has no sessions")'); self.w(0, ""); self.w(0, "")
        self.w(0, "class GameImpl(Game):")
        self.w(1, "def default_data_json(self):"); self.w(2, "return %s().to_json()" % d); self.w(0, "")
        self.w(1, "def load_data(self, d):"); self.w(2, "load_data(d)"); self.w(0, "")
        self.w(1, "def create_player(self, player_id):")
        self.w(2, "player = %s()" % p); self.w(2, "player._restore_ledger(player_id, 0, 0)"); self.w(2, "player.initialSetup()"); self.w(2, "return player")
        self.w(0, "")
        self.w(1, "def load_player(self, d):"); self.w(2, "return %s.from_dict(d)" % p); self.w(0, "")
        self.w(1, "def create_game_command(self, d):")
        self.w(2, 'cls = PLAYER_COMMANDS.get(to_str(req(d, "m_commandID")))')
        self.w(2, "return None if cls is None else cls.from_dict(d)"); self.w(0, "")
        if s:
            self.w(1, "def has_sessions(self):"); self.w(2, "return True"); self.w(0, "")
            self.w(1, "def create_session(self, session_id, seats):")
            self.w(2, "session = %s()" % s.name); self.w(2, "session._restore_ledger(session_id, 0, 0)"); self.w(2, "session.initialSetup(seats)")
            self.w(2, "return session"); self.w(0, "")
            self.w(1, "def load_session(self, d):"); self.w(2, "return %s.from_dict(d)" % s.name); self.w(0, "")
            self.w(1, "def create_session_command(self, d):")
            self.w(2, "try:")
            self.w(3, 'cls = SESSION_COMMANDS.get(to_str(req(d, "m_commandID")))')
            self.w(3, 'return (None, "unknown command id") if cls is None else (cls.from_dict(d), None)')
            self.w(2, "except JsonError as e:")
            self.w(3, 'return None, "command invalid: %s" % e')
            self.w(0, "")
        self.w(0, ""); self.w(0, "GAME = GameImpl()")

    # ------------------------------------------------------------ files
    def header(self):
        self.w(0, "# GENERATED by generator/build_models.py from %s -- do not edit." % self.src)

    def logic(self):
        self.header()
        self.w(0, "from ledger import (Game, LedgerCommand, LedgerModel, LedgerModelView, LedgerNotification, LedgerPlayerModel,")
        self.w(0, "                    LedgerPlayerModelView, LedgerSessionCommand)")
        self.w(0, "from lrl_support import idiv, imod, ix, json_str, JsonError, to_int, to_long, to_bool, to_str, req, to_list, only_keys")
        self.w(0, "from game_data import %s, data, load_data" % self.data.name)
        self.w(0, "")
        for k in self.mod.consts:
            self.w(0, "%s = %s" % (k.name, self.e(k.expr)))
        self.w(0, ""); self.w(0, "")
        for k in self.mod.of("class"): self.gen_class(k)
        for k in self.mod.of("notification"): self.gen_notification(k)
        if self.session:
            self.gen_model(self.session)
            for k in self.mod.of("command", "session"): self.gen_command(k)
        self.gen_model(self.player)
        for k in self.mod.of("command", "player"): self.gen_command(k)
        self.gen_game()
        return self.text()

    def data_file(self):
        self.header()
        self.w(0, "from lrl_support import json_str, JsonError, to_int, to_long, to_bool, to_str, req, to_list, only_keys")
        self.w(0, ""); self.w(0, "")
        self.gen_class(self.data)
        self.w(0, "_current = [%s()]" % self.data.name); self.w(0, ""); self.w(0, "")
        self.w(0, "def data():"); self.w(1, '"""The values of the worker\'s data version (read-only for the rules)."""'); self.w(1, "return _current[0]")
        self.w(0, ""); self.w(0, "")
        self.w(0, "def load_data(d):"); self.w(1, "_current[0] = %s.from_dict(d)" % self.data.name)
        return self.text()

    def server(self):
        self.header()
        r = self.referee
        if not r:
            self.w(0, "from game_logic import GAME  # noqa: F401")
            self.w(0, ""); self.w(0, "REFEREE = None")
            return self.text()
        self.w(0, "from ledger import Referee")
        self.w(0, "from game_logic import *  # noqa: F401,F403")
        self.w(0, "from game_logic import GAME  # noqa: F401")
        self.w(0, ""); self.w(0, "")
        self.w(0, "class %s(Referee):" % r.name)
        self.w(1, "def seats(self):"); self.w(2, "return self.seats_()"); self.w(0, "")
        self.w(1, "def can_act(self, session, seat):"); self.w(2, "return self.canAct(session, seat)"); self.w(0, "")
        self.w(1, "def result(self, session):"); self.w(2, "return self.result_(session)"); self.w(0, "")
        for m in r.methods:
            name = {"seats": "seats_", "result": "result_"}.get(m.name)
            self.method(m, 1, name)
        self.w(0, ""); self.w(0, "REFEREE = %s()" % r.name)
        return self.text()

def emit(mod, source_name):
    e = PyEmitter(mod, source_name)
    return {"logic": {"game_logic.py": e.logic()}, "data": {"game_data.py": e.data_file()}, "server": {"game_server.py": e.server()}}
