"""Python emitter: LRL -> one module (generated_<module>.py)."""
import keyword
from lrl_front import is_list, elem, is_prim, is_ref
from emit_common import cap

RESERVED = set(keyword.kwlist) | {"list", "str", "len", "abs", "min", "max", "int", "id", "type", "set", "dict", "sum", "range",
                                  "map", "filter", "all", "any", "object", "bool", "float", "chr", "ord", "idiv", "imod", "ix", "self", "json_str", "copy"}

def mangle(n):
    return n + "_" if n in RESERVED else n

class PyEmitter:
    def __init__(self, mod, source_name):
        self.mod = mod
        self.src = source_name
        self.out = []
        self.cls = None
        self.meth = None

    # ------------------------------------------------------------ expressions
    def lit_default(self, t):
        if t in ("int", "long"): return "0"
        if t == "bool": return "False"
        if t == "string": return '""'
        return "None"

    def e(self, n):
        k = n.kind
        if k in ("int", "long"): return str(n.val)
        if k == "bool": return "True" if n.val else "False"
        if k == "str": return repr(n.val)
        if k == "name":
            if n.res == "field": return "self._" + n.name
            if n.res == "const": return n.name
            if n.res == "class": return n.name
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
    def ser(self, t, v):
        if t in ("int", "long"): return "str(%s)" % v
        if t == "bool": return "('true' if %s else 'false')" % v
        if t == "string": return "json_str(%s)" % v
        if is_list(t): return "('[' + ','.join(%s for x in %s) + ']')" % (self.ser(elem(t), "x"), v)
        return "%s.to_json()" % v

    def deser(self, t, v):
        if t == "int": return "to_int(%s)" % v
        if t == "long": return "to_long(%s)" % v
        if t == "bool": return "to_bool(%s)" % v
        if t == "string": return "to_str(%s)" % v
        if is_list(t): return "[%s for x in to_list(%s)]" % (self.deser(elem(t), "x"), v)
        return "%s.from_dict(%s)" % (t, v)

    def fields_json_expr(self, c):
        parts = []
        for i, f in enumerate(c.fields):
            parts.append("'%s\"%s\":' + %s" % ("," if (i or c.kind in ("model", "command")) else "", f.name, self.ser(f.ty, "self._" + f.name)))
        return parts

    def copy_expr(self, t, v):
        if is_list(t):
            return self.copy_list(v, t)
        if is_prim(t): return v
        return "%s.copy()" % v

    # ------------------------------------------------------------ classes
    def methods(self, c, ind=1):
        for m in c.methods:
            self.meth = m
            name = mangle(m.name)
            params = ", ".join(mangle(pn) for pt, pn in m.params)
            if m.static:
                self.w(ind, "@staticmethod")
                self.w(ind, "def %s(%s):" % (name, params))
            else:
                self.w(ind, "def %s(%s):" % (name, ("self, " + params) if params else "self"))
            self.block(m.body, ind + 1)
            self.w(ind, "")
        self.meth = None

    def field_inits(self, c, ind):
        for f in c.fields:
            self.cls = c
            init = self.e(f.init) if f.init is not None else self.lit_default(f.ty)
            self.w(ind, "self._%s = %s" % (f.name, init))

    def gen_class(self, c):
        self.cls = c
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
        self.w(1, "def _load(self, d):")
        for f in c.fields: self.w(2, "self._%s = %s" % (f.name, self.deser(f.ty, 'req(d, "%s")' % f.name)))
        self.w(2, "return self")
        self.w(0, "")
        self.w(1, "@staticmethod")
        self.w(1, "def from_dict(d):")
        self.w(2, "return %s()._load(d)" % c.name)
        self.w(0, "")
        self.methods(c)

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

    def gen_command(self, c):
        self.cls = c
        self.w(0, "class %s(LedgerCommand):" % c.name)
        self.w(1, 'COMMAND_ID = "%s"' % c.name)
        self.w(0, "")
        params = "".join(", %s=%s" % (mangle(f.name), self.lit_default(f.ty) if is_prim(f.ty) else "None") for f in c.fields)
        self.w(1, "def __init__(self, model_id=0%s):" % params)
        self.w(2, 'LedgerCommand.__init__(self, model_id, "%s")' % c.name)
        for f in c.fields: self.w(2, "self._%s = %s" % (f.name, mangle(f.name)))
        self.w(0, "")
        for f in c.fields:
            self.w(1, "def get%s(self):" % cap(f.name)); self.w(2, "return self._%s" % f.name); self.w(0, "")
        self.w(1, "def serialize(self):")
        parts = self.fields_json_expr(c)
        self.w(2, "return self._header_json() + %s + '}'" % (" + ".join(parts) if parts else "''"))
        self.w(0, "")
        self.w(1, "def _load(self, d):")
        for f in c.fields: self.w(2, "self._%s = %s" % (f.name, self.deser(f.ty, 'req(d, "%s")' % f.name)))
        self.w(2, "return self")
        self.w(0, "")
        self.w(1, "@staticmethod")
        self.w(1, "def from_dict(d):")
        self.w(2, "return %s()._load(d)" % c.name)
        self.w(0, "")
        m = c.method("execute")
        self.meth = m
        self.w(1, "def _execute(self, %s, %s, %s):" % tuple(mangle(p[1]) for p in m.params))
        self.block(m.body, 2)
        self.w(0, "")
        self.meth = None

    def gen_model(self, c):
        self.cls = c
        view = c.name + "View"
        self.w(0, "class %s(LedgerModelView):" % view)
        self.w(1, '"""Read-only facade: only the const methods of %s."""' % c.name)
        self.w(0, "")
        for m in c.methods:
            if m.const and not m.static:
                params = ", ".join(mangle(pn) for pt, pn in m.params)
                self.w(1, "def %s(self%s):" % (mangle(m.name), (", " + params) if params else ""))
                self.w(2, "return self._m.%s(%s)" % (mangle(m.name), params)); self.w(0, "")
        self.w(0, "")
        self.w(0, "class %s(LedgerModel):" % c.name)
        self.w(1, "def __init__(self):")
        self.w(2, "LedgerModel.__init__(self)")
        self.field_inits(c, 2)
        self.w(0, "")
        self.w(1, "def view(self):")
        self.w(2, "if self._view is None:")
        self.w(3, "self._view = %s(self)" % view)
        self.w(2, "return self._view")
        self.w(0, "")
        self.w(1, "def serialize(self):")
        parts = self.fields_json_expr(c)
        self.w(2, "return self._ledger_json_prefix() + %s + '}'" % (" + ".join(parts) if parts else "''"))
        self.w(0, "")
        self.w(1, "def load_state(self, d):")
        self.w(2, 'self._restore_ledger(to_long(req(d, "m_modelID")), to_long(req(d, "m_timestamp")), to_long(req(d, "m_totalCommandsExecuted")))')
        for f in c.fields: self.w(2, "self._%s = %s" % (f.name, self.deser(f.ty, 'req(d, "%s")' % f.name)))
        self.w(2, "return self")
        self.w(0, "")
        self.methods(c)

    def generate(self):
        self.w(0, "# GENERATED by generator/lrlgen.py from %s -- do not edit." % self.src)
        self.w(0, "import json")
        self.w(0, "from ledger import LedgerModel, LedgerModelView, LedgerCommand, LedgerNotification")
        self.w(0, "from lrl_support import idiv, imod, ix, json_str, JsonError, to_int, to_long, to_bool, to_str, req, to_list")
        self.w(0, "")
        self.cls = None
        for k in self.mod.consts:
            self.w(0, "%s = %s" % (k.name, self.e(k.expr)))
        self.w(0, "")
        self.w(0, "")
        for c in self.mod.classes:
            {"class": self.gen_class, "notification": self.gen_notification, "command": self.gen_command, "model": self.gen_model}[c.kind](c)
            self.w(0, "")
        model = [c for c in self.mod.classes if c.kind == "model"][0]
        cmds = [c for c in self.mod.classes if c.kind == "command"]
        self.w(0, "# ---------------------------------------------------------------- registry")
        self.w(0, "MODEL_CLASS = %s" % model.name)
        self.w(0, "COMMANDS = {%s}" % ", ".join('"%s": %s' % (c.name, c.name) for c in cmds))
        self.w(0, "CHEAT_COMMANDS = {%s}" % ", ".join('"%s"' % c.name for c in cmds if c.cheat))
        self.w(0, "")
        self.w(0, "def create_model(model_id, now):")
        self.w(1, "m = %s()" % model.name)
        self.w(1, "m._restore_ledger(model_id, now, 0)")
        self.w(1, "m.initialSetup(now)")
        self.w(1, "return m")
        self.w(0, "")
        self.w(0, "def load_model(text):")
        self.w(1, "return %s().load_state(json.loads(text))" % model.name)
        self.w(0, "")
        self.w(0, "def create_command(d):")
        self.w(1, '"""d: parsed JSON object. Returns (command, error)."""')
        self.w(1, "try:")
        self.w(2, 'cid = to_str(req(d, "m_commandID"))')
        self.w(2, "cls = COMMANDS.get(cid)")
        self.w(2, "if cls is None:")
        self.w(3, 'return None, "unknown command id"')
        self.w(2, 'model_id = to_long(req(d, "m_modelID"))')
        self.w(2, 'ts = to_long(req(d, "m_timestamp"))')
        self.w(2, 'seq = to_long(req(d, "m_sequenceNumber"))')
        self.w(2, "if model_id < 0 or model_id > 4294967295 or ts < 0 or seq < -1:")
        self.w(3, 'return None, "bad command header"')
        self.w(2, "cmd = cls.from_dict(d)")
        self.w(2, "cmd._model_id, cmd._timestamp, cmd._sequence = model_id, ts, seq")
        self.w(2, "return cmd, None")
        self.w(1, "except JsonError as ex:")
        self.w(2, 'return None, "command body invalid: %s" % ex')
        return "\n".join(self.out) + "\n"

def emit(mod, source_name):
    return PyEmitter(mod, source_name).generate()
