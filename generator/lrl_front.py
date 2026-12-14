"""LRL (Ledger Rules Language) front end: lexer, parser, type + const checker.

LRL is a tiny statically typed, C-like language for deterministic game rules. One source file is
translated to C++, Java and Python by the emitters in this folder. See ../README.md.

Types : int (32 bit), long (64 bit), bool, string, list<T> (T = int|long|bool|string|class), classes.
There is no null, no floating point, no maps. Integer '/' truncates toward zero, '%' keeps the sign
of the dividend (C semantics) in all three targets. Integer overflow is not allowed.
"""
import re, sys

class LrlError(Exception):
    pass

KEYWORDS = {"module", "const", "class", "static", "new", "if",
            "else", "while", "for", "in", "return", "break", "continue", "true", "false", "list"}
PRIMS = {"int", "long", "bool", "string"}

TOKEN_RE = re.compile(r"""
    (?P<ws>\s+|//[^\n]*|/\*.*?\*/)
  | (?P<num>\d+L?)
  | (?P<str>"(?:\\.|[^"\\])*")
  | (?P<id>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>\.\.|<<=|>>=|<<|>>|<=|>=|==|!=|&&|\|\||\+\+|--|\+=|-=|\*=|/=|%=|[-+*/%<>=!&|^~?:;,.(){}\[\]])
""", re.X | re.S)

class Tok:
    def __init__(self, kind, val, line):
        self.kind, self.val, self.line = kind, val, line
    def __repr__(self):
        return "%s(%r)@%d" % (self.kind, self.val, self.line)

def lex(src):
    toks, pos, line = [], 0, 1
    while pos < len(src):
        m = TOKEN_RE.match(src, pos)
        if not m:
            raise LrlError("line %d: unexpected character %r" % (line, src[pos]))
        kind = m.lastgroup
        text = m.group()
        if kind != "ws":
            if kind == "id" and text in KEYWORDS:
                kind = "kw"
            toks.append(Tok(kind, text, line))
        line += text.count("\n")
        pos = m.end()
    toks.append(Tok("eof", "", line))
    return toks

class N:
    """Generic AST node."""
    def __init__(self, kind, **kw):
        self.kind = kind
        self.ty = None
        self.line = 0
        self.__dict__.update(kw)
    def __repr__(self):
        return "N(%s)" % ", ".join("%s=%r" % kv for kv in self.__dict__.items() if kv[0] not in ("line",))

# ------------------------------------------------------------------ types
def is_list(t): return t.startswith("list<")
def elem(t): return t[5:-1]
def is_prim(t): return t in PRIMS
def is_num(t): return t in ("int", "long")
def is_ref(t, classes=None): return is_list(t) or (t not in PRIMS and t != "void")

class Field:
    def __init__(self, ty, name, init, line):
        self.ty, self.name, self.init, self.line = ty, name, init, line

class Method:
    def __init__(self, name, ret, params, const, static, body, line):
        self.name, self.ret, self.params, self.const, self.static, self.body, self.line = name, ret, params, const, static, body, line

class ClassDecl:
    def __init__(self, kind, name, cheat, line):
        self.kind, self.name, self.cheat, self.line = kind, name, cheat, line
        self.fields, self.methods = [], []
    def method(self, name):
        for m in self.methods:
            if m.name == name:
                return m
        return None
    def field(self, name):
        for f in self.fields:
            if f.name == name:
                return f
        return None

class ConstDecl:
    def __init__(self, ty, name, expr, line):
        self.ty, self.name, self.expr, self.line = ty, name, expr, line

class Module:
    def __init__(self):
        self.name = ""
        self.consts, self.classes = [], []
    def cls(self, name):
        for c in self.classes:
            if c.name == name:
                return c
        return None
    def const(self, name):
        for c in self.consts:
            if c.name == name:
                return c
        return None

# ------------------------------------------------------------------ parser
class Parser:
    def __init__(self, src):
        self.t = lex(src)
        self.i = 0

    def peek(self, k=0): return self.t[self.i + k]
    def next(self):
        tok = self.t[self.i]; self.i += 1; return tok
    def err(self, msg, tok=None):
        tok = tok or self.peek()
        raise LrlError("line %d: %s (near %r)" % (tok.line, msg, tok.val))
    def at(self, val): return self.peek().val == val and self.peek().kind in ("op", "kw", "id")
    def accept(self, val):
        if self.at(val):
            self.i += 1; return True
        return False
    def expect(self, val):
        if not self.accept(val): self.err("expected %r" % val)
    def ident(self):
        tok = self.next()
        if tok.kind != "id": self.err("expected identifier", tok)
        return tok.val

    def parse_type(self):
        tok = self.next()
        if tok.val == "list":
            self.expect("<"); e = self.parse_type(); self.expect(">")
            if is_list(e): self.err("nested lists are not supported", tok)
            return "list<%s>" % e
        if tok.kind == "id" or tok.val in ("class",):
            return tok.val
        self.err("expected type", tok)

    def is_type_start(self):
        tok = self.peek()
        if tok.val == "list": return True
        return tok.kind == "id"

    def parse_module(self):
        m = Module()
        self.expect("module"); m.name = self.ident(); self.expect(";")
        while self.peek().kind != "eof":
            tok = self.peek()
            if tok.val == "const":
                self.next()
                ty = self.parse_type(); name = self.ident(); self.expect("="); e = self.parse_expr(); self.expect(";")
                m.consts.append(ConstDecl(ty, name, e, tok.line))
                continue
            cheat = self.accept("cheat")
            kind = self.next()
            if kind.val not in ("class", "model", "command", "notification"):
                self.err("expected class/model/command/notification", kind)
            c = ClassDecl(kind.val, self.ident(), cheat, kind.line)
            self.expect("{")
            while not self.accept("}"):
                self.parse_member(c)
            m.classes.append(c)
        return m

    def parse_member(self, c):
        line = self.peek().line
        const = self.accept("const")
        static = self.accept("static")
        ty = "void" if self.peek().val == "void" else None
        if ty: self.next()
        else: ty = self.parse_type()
        name = self.ident()
        if self.at("("):
            self.next()
            params = []
            if not self.accept(")"):
                while True:
                    pt = self.parse_type(); pn = self.ident(); params.append((pt, pn))
                    if self.accept(")"): break
                    self.expect(",")
            body = self.parse_block()
            c.methods.append(Method(name, ty, params, const, static, body, line))
        else:
            if const or static: self.err("fields cannot be const/static")
            init = None
            if self.accept("="): init = self.parse_expr()
            self.expect(";")
            c.fields.append(Field(ty, name, init, line))

    def parse_block(self):
        self.expect("{")
        stmts = []
        while not self.accept("}"):
            stmts.append(self.parse_stmt())
        return stmts

    def parse_stmt(self):
        tok = self.peek()
        line = tok.line
        if tok.val == "if":
            self.next(); self.expect("("); c = self.parse_expr(); self.expect(")")
            th = self.parse_block(); el = None
            if self.accept("else"):
                el = [self.parse_stmt()] if self.at("if") else self.parse_block()
            return N("if", cond=c, then=th, els=el, line=line)
        if tok.val == "while":
            self.next(); self.expect("("); c = self.parse_expr(); self.expect(")")
            return N("while", cond=c, body=self.parse_block(), line=line)
        if tok.val == "for":
            self.next(); v = self.ident(); self.expect("in"); lo = self.parse_expr(); self.expect(".."); hi = self.parse_expr()
            return N("for", var=v, lo=lo, hi=hi, body=self.parse_block(), line=line)
        if tok.val == "return":
            self.next(); e = None
            if not self.at(";"): e = self.parse_expr()
            self.expect(";"); return N("return", expr=e, line=line)
        if tok.val == "break": self.next(); self.expect(";"); return N("break", line=line)
        if tok.val == "continue": self.next(); self.expect(";"); return N("continue", line=line)
        # declaration: type ident ('=' expr)? ';'
        if self.is_type_start():
            save = self.i
            try:
                ty = self.parse_type()
                if self.peek().kind == "id" and self.peek(1).val in ("=", ";"):
                    name = self.ident(); init = None
                    if self.accept("="): init = self.parse_expr()
                    self.expect(";")
                    return N("var", vty=ty, name=name, init=init, line=line)
            except LrlError:
                pass
            self.i = save
        e = self.parse_expr()
        if self.peek().val in ("=", "+=", "-=", "*=", "/=", "%="):
            op = self.next().val; rhs = self.parse_expr(); self.expect(";")
            return N("assign", target=e, op=op, expr=rhs, line=line)
        if self.peek().val in ("++", "--"):
            op = self.next().val; self.expect(";")
            return N("assign", target=e, op="+=" if op == "++" else "-=", expr=N("int", val=1, line=line), line=line)
        self.expect(";")
        return N("expr", expr=e, line=line)

    # expressions, C precedence
    LEVELS = [["||"], ["&&"], ["|"], ["^"], ["&"], ["==", "!="], ["<", "<=", ">", ">="], ["<<", ">>"], ["+", "-"], ["*", "/", "%"]]

    def parse_expr(self):
        c = self.parse_bin(0)
        if self.at("?"):
            line = self.next().line
            a = self.parse_expr(); self.expect(":"); b = self.parse_expr()
            return N("cond", c=c, a=a, b=b, line=line)
        return c

    def parse_bin(self, lvl):
        if lvl == len(self.LEVELS): return self.parse_unary()
        l = self.parse_bin(lvl + 1)
        while self.peek().kind == "op" and self.peek().val in self.LEVELS[lvl]:
            tok = self.next(); r = self.parse_bin(lvl + 1)
            l = N("bin", op=tok.val, l=l, r=r, line=tok.line)
        return l

    def parse_unary(self):
        tok = self.peek()
        if tok.kind == "op" and tok.val in ("!", "-", "~"):
            self.next(); return N("un", op=tok.val, e=self.parse_unary(), line=tok.line)
        return self.parse_postfix()

    def parse_args(self):
        args = []
        if not self.accept(")"):
            while True:
                args.append(self.parse_expr())
                if self.accept(")"): break
                self.expect(",")
        return args

    def parse_postfix(self):
        e = self.parse_primary()
        while True:
            tok = self.peek()
            if tok.val == "." and tok.kind == "op":
                self.next(); name = self.ident()
                if self.accept("("):
                    e = N("call", obj=e, name=name, args=self.parse_args(), line=tok.line)
                else:
                    e = N("field", obj=e, name=name, line=tok.line)
            elif tok.val == "[" and tok.kind == "op":
                self.next(); idx = self.parse_expr(); self.expect("]")
                e = N("index", obj=e, idx=idx, line=tok.line)
            else:
                return e

    def parse_primary(self):
        tok = self.next()
        if tok.kind == "num":
            if tok.val.endswith("L"): return N("long", val=int(tok.val[:-1]), line=tok.line)
            return N("int", val=int(tok.val), line=tok.line)
        if tok.kind == "str":
            return N("str", val=bytes(tok.val[1:-1], "utf-8").decode("unicode_escape"), line=tok.line)
        if tok.val in ("true", "false"): return N("bool", val=tok.val == "true", line=tok.line)
        if tok.val == "(" and tok.kind == "op":
            e = self.parse_expr(); self.expect(")"); return e
        if tok.val == "[" and tok.kind == "op":
            elems = []
            if not self.accept("]"):
                while True:
                    elems.append(self.parse_expr())
                    if self.accept("]"): break
                    self.expect(",")
            return N("listlit", elems=elems, line=tok.line)
        if tok.val == "new":
            ty = self.parse_type(); self.expect("(")
            return N("new", nty=ty, args=self.parse_args(), line=tok.line)
        if tok.kind == "id":
            if self.accept("("):
                return N("call", obj=None, name=tok.val, args=self.parse_args(), line=tok.line)
            return N("name", name=tok.val, line=tok.line)
        self.err("unexpected token", tok)

# ------------------------------------------------------------------ checker
LIST_MUTATORS = {"add", "clear", "removeLast"}
BUILTIN_FUNCS = {"str", "len", "charCode", "substring", "abs", "min", "max", "toInt", "toLong"}

class Checker:
    def __init__(self, mod):
        self.mod = mod
        self.cls = None
        self.meth = None
        self.scopes = []

    def err(self, node, msg):
        where = "%s.%s" % (self.cls.name if self.cls else "?", self.meth.name if self.meth else "?")
        raise LrlError("line %d (%s): %s" % (getattr(node, "line", 0), where, msg))

    def check(self):
        names = set()
        for c in self.mod.classes:
            if c.name in names or c.name in PRIMS: raise LrlError("duplicate/illegal class name %s" % c.name)
            names.add(c.name)
        self.check_class_decls()
        # constants
        self.cls = None
        for k in self.mod.consts:
            self.scopes = [{}]
            self.expr(k.expr)
            self.assignable(k.expr, k.ty, k.expr)
        for c in self.mod.classes:
            self.cls = c
            for f in c.fields:
                self.valid_type(f.ty, f)
                if f.init is not None:
                    self.scopes = [{}]; self.meth = None
                    self.expr(f.init); self.assignable(f.init, f.ty, f.init)
                elif not is_prim(f.ty) and c.kind != "command" and c.kind != "notification":
                    pass
            for m in c.methods:
                self.check_method(c, m)
        models = [c for c in self.mod.classes if c.kind == "model"]
        if len(models) != 1: raise LrlError("exactly one model is required")
        mm = models[0].method("initialSetup")
        if not mm or mm.const or mm.ret != "void" or [p[0] for p in mm.params] != ["long"]:
            raise LrlError("model needs 'void initialSetup(long timestamp)'")
        for c in self.mod.classes:
            if c.kind == "command":
                e = c.method("execute")
                if not e or e.ret != "bool" or [p[0] for p in e.params] != [models[0].name, "long", "long"]:
                    raise LrlError("command %s needs 'bool execute(%s model, long timestamp, long sequence)'" % (c.name, models[0].name))
            if c.kind == "notification" and c.methods: raise LrlError("notifications cannot have methods")

    def check_class_decls(self):
        reserved = {"copy", "serialize", "describe", "toJson", "fromJson", "to_json", "from_json"}
        for c in self.mod.classes:
            seen = set()
            for f in c.fields:
                if f.name in seen: raise LrlError("duplicate field %s.%s" % (c.name, f.name))
                seen.add(f.name)
            for m in c.methods:
                if m.name in reserved: raise LrlError("method name %s.%s is reserved" % (c.name, m.name))
                if c.kind in ("command",) and m.name != "execute": raise LrlError("commands may only define execute")

    def valid_type(self, t, node):
        if t in PRIMS: return
        if is_list(t): return self.valid_type(elem(t), node)
        c = self.mod.cls(t)
        if not c or c.kind != "class": raise LrlError("line %d: unknown or unusable type %s" % (node.line, t))

    def check_method(self, c, m):
        self.cls, self.meth = c, m
        self.scopes = [{}]
        for pt, pn in m.params:
            self.valid_type(pt, m) if c.kind != "command" or pt in PRIMS else None
            self.scopes[-1][pn] = ("param", pt)
        if m.ret != "void": self.valid_type(m.ret, m)
        if m.const and c.kind not in ("class", "model"): self.err(m, "const only in class/model")
        self.block(m.body, new_scope=False)
        if m.ret != "void" and not self.always_returns(m.body):
            self.err(m, "not all paths return a value")

    def always_returns(self, body):
        for s in body:
            if s.kind == "return": return True
            if s.kind == "if" and s.els is not None and self.always_returns(s.then) and self.always_returns(s.els): return True
        return False

    # ---- scopes
    def lookup_local(self, name):
        for sc in reversed(self.scopes):
            if name in sc: return sc[name]
        return None

    def block(self, stmts, new_scope=True):
        if new_scope: self.scopes.append({})
        for s in stmts: self.stmt(s)
        if new_scope: self.scopes.pop()

    def declare(self, node, name, ty):
        if self.lookup_local(name): self.err(node, "variable %s already declared" % name)
        if self.cls.field(name) and False: pass
        self.scopes[-1][name] = ("local", ty)

    # ---- statements
    def stmt(self, s):
        k = s.kind
        if k == "var":
            self.valid_type(s.vty, s)
            if s.init is None:
                if not is_prim(s.vty): self.err(s, "reference variables need an initializer")
            else:
                self.expr(s.init); self.assignable(s.init, s.vty, s)
                self.no_alias(s.init, s)
            self.declare(s, s.name, s.vty)
        elif k == "assign":
            self.expr(s.target)
            if s.target.kind not in ("name", "field", "index"): self.err(s, "bad assignment target")
            if s.target.kind == "name" and s.target.res in ("const", "class"): self.err(s, "cannot assign to constant")
            if s.target.kind == "name" and s.target.res == "param" and is_ref(s.target.ty) and False: pass
            self.expr(s.expr)
            if s.op == "=":
                self.assignable(s.expr, s.target.ty, s)
                self.no_alias(s.expr, s)
            else:
                if not is_num(s.target.ty) or not is_num(s.expr.ty): self.err(s, "compound assignment needs numbers")
            self.check_mutation(s.target, s)
        elif k == "expr":
            if s.expr.kind != "call" and not (s.expr.kind == "call"): self.err(s, "only calls can be statements")
            self.expr(s.expr, stmt=True)
        elif k == "if":
            self.expr(s.cond)
            if s.cond.ty != "bool": self.err(s, "condition must be bool")
            self.block(s.then)
            if s.els is not None: self.block(s.els)
        elif k == "while":
            self.expr(s.cond)
            if s.cond.ty != "bool": self.err(s, "condition must be bool")
            self.block(s.body)
        elif k == "for":
            self.expr(s.lo); self.expr(s.hi)
            if not is_num(s.lo.ty) or s.lo.ty != "int" or s.hi.ty != "int": self.err(s, "for bounds must be int")
            self.scopes.append({}); self.scopes[-1][s.var] = ("loopvar", "int")
            self.block(s.body, new_scope=False); self.scopes.pop()
        elif k == "return":
            if s.expr is None:
                if self.meth.ret != "void": self.err(s, "return value required")
            else:
                self.expr(s.expr)
                if self.meth.ret == "void": self.err(s, "void method returns a value")
                self.assignable(s.expr, self.meth.ret, s)
                if is_ref(s.expr.ty):
                    ex = s.expr
                    if ex.kind in ("field", "index") or (ex.kind == "name" and ex.res in ("field", "param", "const")):
                        self.err(s, "do not return internal state or parameters; return a local, new or .copy()")
        elif k in ("break", "continue"):
            pass
        else:
            self.err(s, "unknown statement")

    def root_is_state(self, e):
        """True if e denotes (part of) this object's state."""
        while e.kind in ("index", "field", "call"):
            if e.kind == "call":
                if e.obj is None: return False
                e = e.obj
            else:
                e = e.obj if e.kind == "index" else e.obj
        return e.kind == "name" and getattr(e, "res", "") == "field"

    def is_state_ref(self, e):
        """Bare reference to state (not a copy / fresh value)."""
        if e.kind == "name": return e.res == "field"
        if e.kind in ("field", "index"): return self.root_is_state(e)
        return False

    def no_alias(self, e, node):
        """Reference types (lists, classes) are values in C++ but references in Java/Python, so a
        stored reference must always come from a fresh object: new, .copy(), a call result or a literal."""
        if is_ref(e.ty) and e.kind not in ("new", "call", "listlit"):
            self.err(node, "assigning a list/object requires new, .copy() or a call result (copy semantics differ between targets)")

    def root_res(self, e):
        while e.kind in ("index", "field", "call"):
            e = e.obj if e.kind != "call" else e.obj
            if e is None: return ""
        return getattr(e, "res", "") if e.kind == "name" else ""

    def check_mutation(self, target, node):
        if self.root_res(target) == "const": self.err(node, "constants are read-only")
        if self.meth and self.meth.const and self.root_is_state(target):
            self.err(node, "const method modifies state")
        if self.cls.kind == "model" and self.meth and self.meth.static and self.root_is_state(target):
            self.err(node, "static method touches state")

    # ---- expressions
    def assignable(self, e, ty, node):
        t = e.ty
        if t == ty: return
        if ty == "long" and t == "int": return
        if is_list(ty) and getattr(e, "empty_list", False): return
        self.err(node, "type mismatch: %s vs %s" % (t, ty))

    def expr(self, e, stmt=False):
        k = e.kind
        if k == "int": e.ty = "int"
        elif k == "long": e.ty = "long"
        elif k == "bool": e.ty = "bool"
        elif k == "str": e.ty = "string"
        elif k == "name": self.name(e)
        elif k == "field": self.field(e)
        elif k == "index":
            self.expr(e.obj); self.expr(e.idx)
            if not is_list(e.obj.ty): self.err(e, "indexing a non-list")
            if e.idx.ty != "int": self.err(e, "index must be int")
            e.ty = elem(e.obj.ty)
        elif k == "un":
            self.expr(e.e)
            if e.op == "!":
                if e.e.ty != "bool": self.err(e, "! needs bool")
                e.ty = "bool"
            else:
                if not is_num(e.e.ty): self.err(e, "unary %s needs number" % e.op)
                e.ty = e.e.ty
        elif k == "bin": self.binop(e)
        elif k == "cond":
            self.expr(e.c); self.expr(e.a); self.expr(e.b)
            if e.c.ty != "bool": self.err(e, "?: condition must be bool")
            if e.a.ty == e.b.ty: e.ty = e.a.ty
            elif is_num(e.a.ty) and is_num(e.b.ty): e.ty = "long"
            else: self.err(e, "?: branches differ")
        elif k == "new": self.new(e)
        elif k == "listlit":
            for x in e.elems: self.expr(x)
            if not e.elems: self.err(e, "empty list literal; use new list<T>()")
            t = e.elems[0].ty
            for x in e.elems:
                if x.ty != t: self.err(e, "list literal element types differ")
            e.ty = "list<%s>" % t
        elif k == "call": self.call(e, stmt)
        else: self.err(e, "unknown expression %s" % k)

    def name(self, e):
        loc = self.lookup_local(e.name)
        if loc:
            e.res, e.ty = loc[0], loc[1]
            return
        if self.cls and self.cls.kind != "command" and self.cls.kind != "notification":
            f = self.cls.field(e.name)
            if f:
                if self.meth is None or not self.meth.static:
                    e.res, e.ty = "field", f.ty
                    return
                self.err(e, "static method cannot use field %s" % e.name)
        elif self.cls and self.cls.kind == "command" and self.cls.field(e.name):
            f = self.cls.field(e.name)
            e.res, e.ty = "field", f.ty
            return
        k = self.mod.const(e.name)
        if k:
            e.res, e.ty = "const", k.ty
            return
        c = self.mod.cls(e.name)
        if c:
            e.res, e.ty = "class", e.name
            return
        self.err(e, "unknown name %s" % e.name)

    def field(self, e):
        self.expr(e.obj)
        t = e.obj.ty
        c = self.mod.cls(t)
        if not c or e.obj.kind == "name" and e.obj.res == "class": self.err(e, "bad field access")
        if c.name != self.cls.name: self.err(e, "fields of other classes are private; add a const accessor method")
        f = c.field(e.name)
        if not f: self.err(e, "no field %s" % e.name)
        e.ty = f.ty

    def binop(self, e):
        self.expr(e.l); self.expr(e.r)
        a, b, op = e.l.ty, e.r.ty, e.op
        if op in ("&&", "||"):
            if a != "bool" or b != "bool": self.err(e, "%s needs bool" % op)
            e.ty = "bool"
        elif op in ("==", "!="):
            ok = a == b or (is_num(a) and is_num(b))
            if not ok or is_list(a) or (self.mod.cls(a) is not None): self.err(e, "cannot compare %s and %s" % (a, b))
            e.ty = "bool"
        elif op in ("<", "<=", ">", ">="):
            if not (is_num(a) and is_num(b)): self.err(e, "comparison needs numbers")
            e.ty = "bool"
        elif op == "+" and a == "string" and b == "string":
            e.ty = "string"
        elif op in ("+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>"):
            if not (is_num(a) and is_num(b)): self.err(e, "operator %s needs numbers (got %s, %s)" % (op, a, b))
            e.ty = "long" if "long" in (a, b) else "int"
            if op in ("<<", ">>"): e.ty = a
        else:
            self.err(e, "bad operator %s" % op)

    def new(self, e):
        t = e.nty
        if is_list(t):
            self.valid_type(t, e)
            for a in e.args: self.expr(a)
            if len(e.args) == 0: e.empty_list = True
            elif len(e.args) == 2:
                if e.args[0].ty != "int": self.err(e, "list size must be int")
                self.assignable(e.args[1], elem(t), e)
                if is_ref(elem(t)): self.err(e, "filled lists must hold primitives")
            else: self.err(e, "new list<T>() or new list<T>(n, value)")
            e.ty = t
            return
        c = self.mod.cls(t)
        if not c or c.kind not in ("class", "notification"): self.err(e, "cannot instantiate %s" % t)
        if c.kind == "class":
            if e.args: self.err(e, "classes are created with default values: new %s()" % t)
            for a in e.args: self.expr(a)
        else:
            if self.cls.kind != "model": self.err(e, "notifications are created by model methods")
            if len(e.args) != len(c.fields): self.err(e, "%s takes %d arguments" % (t, len(c.fields)))
            for a, f in zip(e.args, c.fields):
                self.expr(a); self.assignable(a, f.ty, e)
        e.ty = t

    def call(self, e, stmt):
        for a in e.args: self.expr(a)
        n = e.name
        if e.obj is None:
            if n == "notify":
                if self.cls.kind != "model" or self.meth.const: self.err(e, "notify() only in non-const model methods")
                if len(e.args) != 1 or e.args[0].kind != "new": self.err(e, "notify(new Notification(...))")
                c = self.mod.cls(e.args[0].nty)
                if not c or c.kind != "notification": self.err(e, "notify needs a notification")
                e.ty = "void"; e.builtin = "notify"; return
            if n in BUILTIN_FUNCS:
                e.builtin = n
                self.builtin(e); return
            if n == "copy" and not e.args and self.cls.kind == "class":
                e.builtin = "copy"; e.ty = self.cls.name; e.implicit_self = True; return
            # method of current class
            m = self.cls.method(n)
            if not m: self.err(e, "unknown function %s" % n)
            if not m.static and (self.meth is None or self.meth.static): self.err(e, "instance call from static context")
            e.target_cls, e.method, e.implicit = self.cls, m, True
            self.check_call(e, m)
            return
        # obj.method(...)
        if e.obj.kind == "name":
            self.name(e.obj)
        else:
            self.expr(e.obj)
        t = e.obj.ty
        if e.obj.kind == "name" and e.obj.res == "class":
            c = self.mod.cls(e.obj.name)
            m = c.method(n)
            if not m or not m.static: self.err(e, "no static method %s.%s" % (c.name, n))
            e.target_cls, e.method, e.implicit = c, m, False
            self.check_call(e, m)
            return
        if is_list(t):
            self.list_call(e); return
        if t == "string": self.err(e, "strings have no methods; use len/substring/charCode")
        c = self.mod.cls(t)
        if not c: self.err(e, "call on non-object")
        if n == "copy" and c.kind == "class":
            if e.args: self.err(e, "copy() takes no arguments")
            e.ty = t; e.builtin = "copy"; return
        m = c.method(n)
        if not m: self.err(e, "no method %s.%s" % (c.name, n))
        if m.static: self.err(e, "static method called on instance")
        e.target_cls, e.method, e.implicit = c, m, False
        self.check_call(e, m)
        # const rules
        if self.meth is not None and self.meth.const and not m.const and self.root_is_state(e.obj):
            self.err(e, "const method calls non-const %s.%s on state" % (c.name, n))
        if self.meth is not None and self.meth.const and not m.const and e.obj.kind == "name" and e.obj.res == "param" and False:
            pass

    def builtin(self, e):
        n, a = e.builtin, e.args
        def need(cnt, types=None):
            if len(a) != cnt: self.err(e, "%s takes %d arguments" % (n, cnt))
        if n == "str": need(1); e.ty = "string"; ok = is_num(a[0].ty)
        elif n == "len": need(1); e.ty = "int"; ok = a[0].ty == "string"
        elif n == "charCode": need(2); e.ty = "int"; ok = a[0].ty == "string" and a[1].ty == "int"
        elif n == "substring": need(3); e.ty = "string"; ok = a[0].ty == "string" and a[1].ty == "int" and a[2].ty == "int"
        elif n == "abs": need(1); ok = is_num(a[0].ty); e.ty = a[0].ty
        elif n in ("min", "max"): need(2); ok = is_num(a[0].ty) and is_num(a[1].ty); e.ty = "long" if "long" in (a[0].ty, a[1].ty) else "int"
        elif n == "toInt": need(1); ok = is_num(a[0].ty); e.ty = "int"
        elif n == "toLong": need(1); ok = is_num(a[0].ty); e.ty = "long"
        else: ok = False
        if not ok: self.err(e, "bad arguments for %s" % n)

    def list_call(self, e):
        n, a, t = e.name, e.args, e.obj.ty
        el = elem(t)
        e.builtin = "list." + n
        if n == "size": e.ty = "int"; ok = not a
        elif n == "add": e.ty = "void"; ok = len(a) == 1; (ok and self.assignable(a[0], el, e))
        elif n == "clear" or n == "removeLast": e.ty = "void"; ok = not a
        elif n == "copy": e.ty = t; ok = not a
        else: self.err(e, "unknown list method %s" % n)
        if not ok: self.err(e, "bad arguments for list.%s" % n)
        if n in LIST_MUTATORS and self.root_res(e.obj) == "const": self.err(e, "constants are read-only")
        if n in LIST_MUTATORS and self.meth is not None and self.meth.const and self.root_is_state(e.obj):
            self.err(e, "const method mutates state list")
        if n == "add" and is_ref(el): self.no_alias(a[0], e)

    def check_call(self, e, m):
        if len(e.args) != len(m.params): self.err(e, "%s expects %d arguments" % (m.name, len(m.params)))
        for a, (pt, pn) in zip(e.args, m.params):
            self.assignable(a, pt, e)
            if is_ref(a.ty) and a.kind not in ("name", "field", "index"):
                self.err(e, "list/object arguments must be variables (they are passed by reference)")
            if self.meth is not None and self.meth.const and is_ref(a.ty) and self.is_state_ref(a):
                self.err(e, "const method passes internal state as argument; use .copy()")
        e.ty = m.ret
        if self.meth is not None and self.meth.static and e.implicit and not m.static: self.err(e, "static calls instance")
        if e.implicit and self.meth is not None and self.meth.const and not m.static and not m.const:
            self.err(e, "const method calls non-const %s" % m.name)

def parse_and_check(path):
    src = open(path).read()
    mod = Parser(src).parse_module()
    Checker(mod).check()
    return mod

if __name__ == "__main__":
    try:
        m = parse_and_check(sys.argv[1])
        print("ok: module %s, %d classes" % (m.name, len(m.classes)))
    except LrlError as ex:
        print("LRL error:", ex); sys.exit(1)
