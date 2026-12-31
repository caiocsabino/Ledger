"""LRL (Ledger Rules Language) front end: lexer, parser, type + const checker.

LRL is a tiny statically typed, C-like language for deterministic game rules. A game is written once and
translated to C++, Java and Python by the emitters in this folder. See ../README.md.

Types : int (32 bit), long (64 bit), bool, string, list<T> (T = int|long|bool|string|class), classes.
There is no null, no floating point, no maps. Integer '/' truncates toward zero, '%' keeps the sign
of the dividend (C semantics) in all three targets. Integer overflow is not allowed.

A compile unit is one logic version + one data version + the logic version's server rules, possibly in several
files each (parse_files):

    player model P   { ... }   exactly one: the state the server stores for each player
    session model S  { ... }   at most one: the state shared by the players of a multiplayer session
    command C        { bool execute(P player, long timestamp, long sequence) }          changes a player
    session command A{ bool execute(S session, int seat, long timestamp, long sequence) } an action in a session
    data D           { fields with defaults }   exactly one: the tunable values, read with data().field
    referee R        { const int seats(); const bool canAct(S s, int seat); const string result(S s); }
                     server-only rules of a session (required with a session model)
"""
import re, sys

class LrlError(Exception):
    pass

KEYWORDS = {"module", "const", "class", "static", "new", "if",
            "else", "while", "for", "in", "return", "break", "continue", "true", "false", "list"}
PRIMS = {"int", "long", "bool", "string"}
DECL_KINDS = ("class", "model", "command", "notification", "data", "referee")

TOKEN_RE = re.compile(r"""
    (?P<ws>\s+|//[^\n]*|/\*.*?\*/)
  | (?P<num>\d+L?)
  | (?P<str>"(?:\\.|[^"\\])*")
  | (?P<id>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>\.\.|<<=|>>=|<<|>>|<=|>=|==|!=|&&|\|\||\+\+|--|\+=|-=|\*=|/=|%=|[-+*/%<>=!&|^~?:;,.(){}\[\]])
""", re.X | re.S)

class Line(int):
    """A line number that remembers its file (prints as file:line in errors)."""
    def __new__(cls, n, file=""):
        x = int.__new__(cls, n); x.file = file; return x
    def where(self):
        return "%s:%d" % (self.file, self) if self.file else "line %d" % self

def where(node):
    line = getattr(node, "line", 0)
    return line.where() if isinstance(line, Line) else "line %d" % line

class Tok:
    def __init__(self, kind, val, line):
        self.kind, self.val, self.line = kind, val, line
    def __repr__(self):
        return "%s(%r)@%d" % (self.kind, self.val, self.line)

def lex(src, file=""):
    toks, pos, line = [], 0, 1
    while pos < len(src):
        m = TOKEN_RE.match(src, pos)
        if not m:
            raise LrlError("%s: unexpected character %r" % (Line(line, file).where(), src[pos]))
        kind = m.lastgroup
        text = m.group()
        if kind != "ws":
            if kind == "id" and text in KEYWORDS:
                kind = "kw"
            toks.append(Tok(kind, text, Line(line, file)))
        line += text.count("\n")
        pos = m.end()
    toks.append(Tok("eof", "", Line(line, file)))
    return toks

class N:
    """Generic AST node."""
    def __init__(self, kind, **kw):
        self.kind = kind
        self.ty = None
        self.line = 0
        self.__dict__.update(kw)
    def __repr__(self):
        return "N(%s)" % self.kind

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
    """kind: class | model | command | notification | data | referee; role: player | session for models and commands."""
    def __init__(self, kind, name, cheat, line, role=None):
        self.kind, self.name, self.cheat, self.line, self.role = kind, name, cheat, line, role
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
        self.origin = {}  # declaration name -> "logic" | "data" | "server" (which folder it came from)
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
    def of(self, kind, role=None):
        return [c for c in self.classes if c.kind == kind and (role is None or c.role == role)]
    @property
    def player_model(self):
        found = self.of("model", "player")
        return found[0] if found else None
    @property
    def session_model(self):
        found = self.of("model", "session")
        return found[0] if found else None
    @property
    def data(self):
        found = self.of("data")
        return found[0] if found else None
    @property
    def referee(self):
        found = self.of("referee")
        return found[0] if found else None

# ------------------------------------------------------------------ parser
class Parser:
    def __init__(self, src, file=""):
        self.t = lex(src, file)
        self.i = 0

    def peek(self, k=0): return self.t[self.i + k]
    def next(self):
        tok = self.t[self.i]; self.i += 1; return tok
    def err(self, msg, tok=None):
        tok = tok or self.peek()
        raise LrlError("%s: %s (near %r)" % (tok.line.where() if isinstance(tok.line, Line) else "line %d" % tok.line, msg, tok.val))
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

    def parse_module(self, m=None):
        m = m or Module()
        self.expect("module"); name = self.ident(); self.expect(";")
        m.name = m.name or name
        while self.peek().kind != "eof":
            tok = self.peek()
            if tok.val == "const":
                self.next()
                ty = self.parse_type(); name = self.ident(); self.expect("="); e = self.parse_expr(); self.expect(";")
                m.consts.append(ConstDecl(ty, name, e, tok.line))
                continue
            cheat = self.accept("cheat")
            role = None
            if self.peek().val in ("player", "session") and self.peek(1).val in ("model", "command"):
                role = self.next().val
            kind = self.next()
            if kind.val not in DECL_KINDS:
                self.err("expected class, player model, session model, command, session command, notification, data or referee", kind)
            if kind.val == "model" and role is None:
                self.err("a model is a 'player model' or a 'session model'", kind)
            if kind.val == "command":
                role = role or "player"
            if cheat and kind.val != "command":
                self.err("only commands can be cheat commands", kind)
            c = ClassDecl(kind.val, self.ident(), cheat, kind.line, role)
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

# ------------------------------------------------------------------ mutation analysis
LIST_MUTATORS = {"add", "clear", "removeLast"}

def walk_nodes(node, fn):
    if isinstance(node, list):
        for x in node: walk_nodes(x, fn)
        return
    if node is None or not hasattr(node, "kind"):
        return
    fn(node)
    for k, v in node.__dict__.items():
        if k in ("ty", "kind", "line", "method", "target_cls"):
            continue
        if isinstance(v, list):
            for x in v:
                if hasattr(x, "kind"): walk_nodes(x, fn)
        elif hasattr(v, "kind"):
            walk_nodes(v, fn)

def mutated_fixpoint(mod):
    """For every user method: the set of reference parameter names its body may modify (transitively).
    C++ passes those as T& and the others as const T&; the checker lets a const method pass its state only to
    parameters that are never modified."""
    meths = [(c, m) for c in mod.classes for m in c.methods]
    mut = {id(m): set() for c, m in meths}

    def root(e):
        while e is not None and e.kind in ("index", "field"): e = e.obj
        return e.name if e is not None and e.kind == "name" else None

    changed = True
    while changed:
        changed = False
        for c, m in meths:
            names = {pn for pt, pn in m.params if is_ref(pt)}
            found = set()
            def visit(n):
                if n.kind == "assign":
                    r = root(n.target)
                    if r in names: found.add(r)
                if n.kind == "call":
                    b = getattr(n, "builtin", None)
                    if b in ("list.add", "list.clear", "list.removeLast"):
                        r = root(n.obj)
                        if r in names: found.add(r)
                    cm = getattr(n, "method", None)
                    if cm is not None:
                        if not cm.const and n.obj is not None:
                            r = root(n.obj)
                            if r in names: found.add(r)
                        for i, a in enumerate(n.args):
                            if i < len(cm.params) and cm.params[i][1] in mut[id(cm)] and a.kind in ("name", "field", "index"):
                                r = root(a)
                                if r in names: found.add(r)
            walk_nodes(m.body, visit)
            if not found <= mut[id(m)]:
                mut[id(m)] |= found; changed = True
    return mut

# ------------------------------------------------------------------ checker
BUILTIN_FUNCS = {"str", "len", "charCode", "substring", "abs", "min", "max", "toInt", "toLong"}
RESERVED_METHODS = {"copy", "serialize", "describe", "toJson", "fromJson", "to_json", "from_json", "view", "data"}

class Checker:
    def __init__(self, mod):
        self.mod = mod
        self.cls = None
        self.meth = None
        self.scopes = []
        self.pending_state_args = []  # (callee, param index, node): state passed by a const method, checked after the fixpoint

    def err(self, node, msg):
        ctx = "%s.%s" % (self.cls.name if self.cls else "?", self.meth.name if self.meth else "?")
        raise LrlError("%s (%s): %s" % (where(node), ctx, msg))

    def fail(self, node, msg):
        raise LrlError("%s: %s" % (where(node), msg))

    def check(self):
        names = set()
        for c in self.mod.classes:
            if c.name in names or c.name in PRIMS: self.fail(c, "duplicate/illegal class name %s" % c.name)
            names.add(c.name)
        for k in self.mod.consts:
            if k.name in names: self.fail(k, "duplicate name %s" % k.name)
            names.add(k.name)
        self.check_structure()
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
            for m in c.methods:
                self.check_method(c, m)
        self.check_contracts()
        mut = mutated_fixpoint(self.mod)
        for callee, index, node in self.pending_state_args:
            if callee.params[index][1] in mut[id(callee)]:
                self.fail(node, "a const method passes its state (or data) to %s, which modifies that parameter; pass a .copy()"
                          % callee.name)

    def check_structure(self):
        m = self.mod
        players, sessions = m.of("model", "player"), m.of("model", "session")
        if len(players) != 1: raise LrlError("exactly one 'player model' is required (found %d)" % len(players))
        if len(sessions) > 1: self.fail(sessions[1], "at most one 'session model'")
        if len(m.of("data")) != 1: raise LrlError("exactly one 'data' declaration is required (found %d)" % len(m.of("data")))
        if len(m.of("referee")) > 1: self.fail(m.of("referee")[1], "at most one referee")
        if sessions and not m.of("referee"): self.fail(sessions[0], "a session model needs a referee (the server's rules)")
        if m.of("referee") and not sessions: self.fail(m.of("referee")[0], "a referee needs a session model")
        if m.of("command", "session") and not sessions: self.fail(m.of("command", "session")[0], "session commands need a session model")

    def check_class_decls(self):
        for c in self.mod.classes:
            seen = set()
            for f in c.fields:
                if f.name in seen: self.fail(f, "duplicate field %s.%s" % (c.name, f.name))
                seen.add(f.name)
            for m in c.methods:
                if m.name in RESERVED_METHODS: self.fail(m, "method name %s.%s is reserved" % (c.name, m.name))
                if c.kind == "command" and m.name != "execute": self.fail(m, "commands may only define execute")
            if c.kind == "notification" and c.methods: self.fail(c, "notifications cannot have methods")
            if c.kind == "data":
                if c.methods: self.fail(c, "data has only fields (with their default values)")
                for f in c.fields:
                    if f.init is None: self.fail(f, "data field %s needs a default value" % f.name)
                    if not self.is_literal(f.init): self.fail(f, "data field %s: the default must be a literal (the data is built without the logic)" % f.name)
                    if not (is_prim(f.ty) or (is_list(f.ty) and is_prim(elem(f.ty)))):
                        self.fail(f, "data fields are primitives or lists of primitives")
            if c.kind == "referee":
                if c.fields: self.fail(c, "a referee has no fields (it only answers questions about a session)")
                for m in c.methods:
                    if not m.const or m.static: self.fail(m, "referee methods are const")

    def is_literal(self, e):
        if e.kind in ("int", "long", "bool", "str"): return True
        if e.kind == "un" and e.op == "-": return e.e.kind in ("int", "long")
        if e.kind == "listlit": return all(self.is_literal(x) for x in e.elems)
        if e.kind == "new": return is_list(e.nty) and all(self.is_literal(x) for x in e.args)
        return False

    def check_contracts(self):
        m = self.mod
        player, session, ref = m.player_model, m.session_model, m.referee
        def sig(meth): return [p[0] for p in meth.params]
        setup = player.method("initialSetup")
        if not setup or setup.const or setup.static or setup.ret != "void" or setup.params:
            self.fail(player, "player model %s needs 'void initialSetup()'" % player.name)
        if session:
            s = session.method("initialSetup")
            if not s or s.const or s.static or s.ret != "void" or sig(s) != ["int"]:
                self.fail(session, "session model %s needs 'void initialSetup(int seats)'" % session.name)
            changed = player.method("sessionChanged")
            if not changed or changed.const or changed.ret != "bool" or sig(changed) != [session.name, "int"]:
                self.fail(player, "player model needs 'bool sessionChanged(%s session, int seat)': called after every action "
                                  "in one of its sessions, false when the player leaves it" % session.name)
            joined = player.method("sessionJoined")
            if joined and (joined.const or joined.ret != "void" or sig(joined) != [session.name, "int"]):
                self.fail(joined, "'void sessionJoined(%s session, int seat)'" % session.name)
            for name, ret, params in (("seats", "int", []), ("canAct", "bool", [session.name, "int"]),
                                      ("result", "string", [session.name])):
                rm = ref.method(name)
                if not rm or rm.ret != ret or sig(rm) != params:
                    self.fail(ref, "referee needs 'const %s %s(%s)'" % (ret, name, ", ".join(params)))
        for c in m.of("command"):
            e = c.method("execute")
            want = [player.name, "long", "long"] if c.role == "player" else [session.name if session else "?", "int", "long", "long"]
            if not e or e.ret != "bool" or sig(e) != want:
                self.fail(c, "%s %s needs 'bool execute(%s)'" % ("command" if c.role == "player" else "session command", c.name,
                                                               ", ".join(want)))

    def valid_type(self, t, node, param=False):
        if t in PRIMS: return
        if is_list(t): return self.valid_type(elem(t), node)
        c = self.mod.cls(t)
        if c and c.kind == "class": return
        if param and c and c.kind == "model" and c.role == "session" and self.cls.kind in ("model", "referee", "command"): return
        self.fail(node, "unknown or unusable type %s" % t)

    def check_method(self, c, m):
        self.cls, self.meth = c, m
        self.scopes = [{}]
        for i, (pt, pn) in enumerate(m.params):
            if c.kind == "command" and i == 0:
                pass  # the model the command changes (checked by check_contracts)
            else:
                self.valid_type(pt, m, param=True)
            self.scopes[-1][pn] = ("param", pt)
        if m.ret != "void": self.valid_type(m.ret, m)
        if m.const and c.kind not in ("class", "model", "referee"): self.err(m, "const only in class/model/referee")
        self.block(m.body, new_scope=False)
        if m.ret != "void" and not self.always_returns(m.body):
            self.err(m, "not all paths return a value")

    def always_returns(self, body):
        for s in body:
            if s.kind == "return": return True
            if s.kind == "if" and s.els is not None and self.always_returns(s.then) and self.always_returns(s.els): return True
            if s.kind == "while" and s.cond.kind == "bool" and s.cond.val and not self.has_break(s.body): return True
        return False

    def has_break(self, body):
        """True if a break in body leaves this loop (a break inside an inner loop leaves that one)."""
        for s in body:
            if s.kind == "break": return True
            if s.kind == "if" and (self.has_break(s.then) or self.has_break(s.els or [])): return True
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
            self.expr(s.expr)
            if s.op == "=":
                self.assignable(s.expr, s.target.ty, s)
                self.no_alias(s.expr, s)
            else:
                if not is_num(s.target.ty) or not is_num(s.expr.ty): self.err(s, "compound assignment needs numbers")
            self.check_mutation(s.target, s)
        elif k == "expr":
            if s.expr.kind != "call": self.err(s, "only calls can be statements")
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
            if s.lo.ty != "int" or s.hi.ty != "int": self.err(s, "for bounds must be int")
            if self.lookup_local(s.var): self.err(s, "variable %s already declared" % s.var)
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
                e = e.obj
        return e.kind == "name" and getattr(e, "res", "") == "field"

    def is_data_ref(self, e):
        while e is not None and e.kind in ("index", "field"):
            e = e.obj
        return e is not None and e.kind == "call" and getattr(e, "builtin", "") == "data"

    def is_state_ref(self, e):
        """Bare reference to state (not a copy / fresh value)."""
        if e.kind == "name": return e.res == "field"
        if e.kind in ("field", "index"): return self.root_is_state(e) or self.is_data_ref(e)
        return False

    def no_alias(self, e, node):
        """Reference types (lists, classes) are values in C++ but references in Java/Python, so a
        stored reference must always come from a fresh object: new, .copy(), a call result or a literal."""
        if is_ref(e.ty) and e.kind not in ("new", "call", "listlit"):
            self.err(node, "assigning a list/object requires new, .copy() or a call result (copy semantics differ between targets)")
        if is_ref(e.ty) and e.kind == "call" and getattr(e, "builtin", "") == "data":
            self.err(node, "data() is read with data().field")

    def root_res(self, e):
        while e.kind in ("index", "field", "call"):
            e = e.obj
            if e is None: return ""
        return getattr(e, "res", "") if e.kind == "name" else ""

    def root_param(self, e):
        """The parameter an expression starts from, or None."""
        while e is not None and e.kind in ("index", "field", "call"):
            e = e.obj
        if e is not None and e.kind == "name" and getattr(e, "res", "") == "param":
            return e.name
        return None

    def read_only_param(self, name):
        """A session model passed to a player model, a referee or a helper is read-only: only a command's own model
        (the first parameter of execute) may change."""
        for i, (pt, pn) in enumerate(self.meth.params if self.meth else []):
            if pn == name:
                c = self.mod.cls(pt)
                is_model = c is not None and c.kind == "model"
                return is_model and not (self.cls.kind == "command" and i == 0)
        return False

    def check_mutation(self, target, node):
        if self.root_res(target) == "const": self.err(node, "constants are read-only")
        if self.is_data_ref(target): self.err(node, "data is read-only")
        if self.meth and self.meth.const and self.root_is_state(target):
            self.err(node, "const method modifies state")
        if self.meth and self.meth.static and self.root_is_state(target):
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
        if self.cls and self.cls.kind not in ("notification", "referee", "data"):
            f = self.cls.field(e.name)
            if f:
                if self.meth is None or not self.meth.static:
                    e.res, e.ty = "field", f.ty
                    return
                self.err(e, "static method cannot use field %s" % e.name)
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
        if c.kind == "data":
            if not self.is_data_ref(e): self.err(e, "data is read with data().field")
        elif c.name != self.cls.name: self.err(e, "fields of other classes are private; add a const accessor method")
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
                if self.cls.kind != "model" or self.meth is None or self.meth.const or self.meth.static:
                    self.err(e, "notify() only in non-const model methods")
                if len(e.args) != 1 or e.args[0].kind != "new": self.err(e, "notify(new Notification(...))")
                c = self.mod.cls(e.args[0].nty)
                if not c or c.kind != "notification": self.err(e, "notify needs a notification")
                e.ty = "void"; e.builtin = "notify"; return
            if n == "data":
                if e.args: self.err(e, "data() takes no arguments")
                e.builtin = "data"; e.ty = self.mod.data.name; return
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
        p = self.root_param(e.obj)
        if p is not None and not m.const and self.read_only_param(p):
            self.err(e, "%s is read-only here: only its const methods can be called" % p)

    def builtin(self, e):
        n, a = e.builtin, e.args
        def need(cnt):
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
        if n in LIST_MUTATORS:
            if self.root_res(e.obj) == "const": self.err(e, "constants are read-only")
            if self.is_data_ref(e.obj): self.err(e, "data is read-only")
            if self.meth is not None and self.meth.const and self.root_is_state(e.obj):
                self.err(e, "const method mutates state list")
            if self.meth is not None and self.meth.static and self.root_is_state(e.obj):
                self.err(e, "static method touches state")
            p = self.root_param(e.obj)
            if p is not None and self.read_only_param(p): self.err(e, "%s is read-only here" % p)
        if n == "add" and is_ref(el): self.no_alias(a[0], e)

    def check_call(self, e, m):
        if len(e.args) != len(m.params): self.err(e, "%s expects %d arguments" % (m.name, len(m.params)))
        for i, (a, (pt, pn)) in enumerate(zip(e.args, m.params)):
            self.assignable(a, pt, e)
            if is_ref(a.ty) and a.kind not in ("name", "field", "index"):
                self.err(e, "list/object arguments must be variables (they are passed by reference)")
            if is_ref(a.ty) and ((self.meth is not None and self.meth.const and self.is_state_ref(a)) or self.is_data_ref(a)):
                self.pending_state_args.append((m, i, e))
            p = self.root_param(a) if is_ref(a.ty) else None
            if p is not None and self.read_only_param(p):
                self.pending_state_args.append((m, i, e))
        e.ty = m.ret
        if self.meth is not None and self.meth.static and e.implicit and not m.static: self.err(e, "static calls instance")
        if e.implicit and self.meth is not None and self.meth.const and not m.static and not m.const:
            self.err(e, "const method calls non-const %s" % m.name)

# ------------------------------------------------------------------ entry points
def parse_files(groups):
    """groups: [(origin, [paths])] with origin logic | data | server. Returns the unchecked module."""
    mod = Module()
    for origin, paths in groups:
        for path in paths:
            with open(path, encoding="utf-8") as f:
                src = f.read()
            before = {c.name for c in mod.classes} | {k.name for k in mod.consts}
            Parser(src, path).parse_module(mod)
            for decl in mod.classes + mod.consts:
                if decl.name not in before and decl.name not in mod.origin:
                    mod.origin[decl.name] = origin
    for c in mod.classes:
        origin = mod.origin.get(c.name)
        if c.kind == "data" and origin != "data": c_err(c, "data declarations belong in the data folder")
        if c.kind == "referee" and origin != "server": c_err(c, "the referee belongs in the server folder")
        if c.kind not in ("data", "referee") and origin != "logic":
            c_err(c, "%s %s belongs in the logic folder (data has only 'data', server only 'referee')" % (c.kind, c.name))
    for k in mod.consts:
        if mod.origin.get(k.name) != "logic": c_err(k, "constants belong in the logic folder")
    return mod

def c_err(node, msg):
    raise LrlError("%s: %s" % (where(node), msg))

def check_unit(logic_files, data_files, server_files=()):
    mod = parse_files([("logic", logic_files), ("data", data_files), ("server", list(server_files))])
    Checker(mod).check()
    return mod

def parse_and_check(path):
    """A single file holding everything (tests and small examples)."""
    with open(path, encoding="utf-8") as f:
        src = f.read()
    mod = Parser(src, path).parse_module()
    for c in mod.classes + mod.consts:
        mod.origin[c.name] = "data" if getattr(c, "kind", "") == "data" else "server" if getattr(c, "kind", "") == "referee" else "logic"
    Checker(mod).check()
    return mod

if __name__ == "__main__":
    try:
        m = parse_and_check(sys.argv[1]) if len(sys.argv) == 2 else check_unit(*[a.split(",") for a in sys.argv[1:4]])
        print("ok: module %s, %d declarations" % (m.name, len(m.classes)))
    except LrlError as ex:
        print("LRL error:", ex); sys.exit(1)
