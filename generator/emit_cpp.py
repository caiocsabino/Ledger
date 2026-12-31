"""C++ emitter: LRL -> header-only code on the C++ ledger framework (ledger/cpp/include/ledger).

    logic/game_logic.h    consts, classes, the player and session models, their commands, the LedgerGame
    data/game_data.h      the data class and data()
    server/game_server.h  the referee (LedgerReferee), only built into the server's workers
"""
from lrl_front import is_list, elem, is_prim, is_ref, mutated_fixpoint
from emit_common import cap, json_keys

CPP_RESERVED = set("""alignas alignof and and_eq asm auto bitand bitor bool break case catch char class compl const constexpr const_cast
continue decltype default delete do double dynamic_cast else enum explicit export extern false float for friend goto if inline int long
mutable namespace new noexcept not not_eq nullptr operator or or_eq private protected public register reinterpret_cast return short signed
sizeof static static_assert static_cast struct switch template this thread_local throw true try typedef typeid typename union unsigned using
virtual void volatile wchar_t while xor xor_eq NULL EOF errno stdin stdout stderr data""".split())

def mangle(n): return n + "_" if n in CPP_RESERVED else n

def ct(t):
    if t == "int": return "int32_t"
    if t == "long": return "int64_t"
    if t == "bool": return "bool"
    if t == "string": return "std::string"
    if t == "void": return "void"
    if is_list(t): return "std::vector<%s>" % ct(elem(t))
    return t

def cstr(s):
    out = '"'
    for b in s.encode("utf-8"):
        ch = chr(b)
        if ch == '"': out += '\\"'
        elif ch == '\\': out += '\\\\'
        elif 32 <= b < 127 and ch != '?': out += ch
        else: out += "\\%03o" % b
    return out + '"'

class CppEmitter:
    def __init__(self, mod, src):
        self.mod, self.src, self.out = mod, src, []
        self.ns = mod.name
        self.mut = mutated_fixpoint(mod)
        self.tmp = 0
        self.player, self.session, self.data, self.referee = mod.player_model, mod.session_model, mod.data, mod.referee

    def w(self, ind, line): self.out.append("    " * ind + line)

    def text(self):
        text = "\n".join(self.out) + "\n"
        self.out = []
        return text

    # ------------------------------------------------------------ expressions
    def e(self, n):
        k = n.kind
        if k == "int": return str(n.val)
        if k == "long": return "%dLL" % n.val
        if k == "bool": return "true" if n.val else "false"
        if k == "str": return "std::string(%s)" % cstr(n.val)
        if k == "name":
            if n.res == "field": return "m_" + n.name
            if n.res in ("const", "class"): return n.name
            return mangle(n.name)
        if k == "field": return "%s.m_%s" % (self.e(n.obj), n.name)
        if k == "index": return "%s.at(%s)" % (self.e(n.obj), self.e(n.idx))
        if k == "un": return "(%s%s)" % (n.op, self.e(n.e))
        if k == "bin":
            a, b, op = self.e(n.l), self.e(n.r), n.op
            if op == "/": return "lrl::idiv(%s, %s)" % (a, b)
            if op == "%": return "lrl::imod(%s, %s)" % (a, b)
            return "(%s %s %s)" % (a, op, b)
        if k == "cond": return "(%s ? %s : %s)" % (self.e(n.c), self.e(n.a), self.e(n.b))
        if k == "listlit": return "%s{%s}" % (ct(n.ty), ", ".join(self.e(x) for x in n.elems))
        if k == "new": return self.new(n)
        if k == "call": return self.call(n)
        raise AssertionError(k)

    def new(self, n):
        t = n.nty
        if is_list(t):
            if not n.args: return "%s()" % ct(t)
            return "lrl::makeList<%s>(%s, %s)" % (ct(elem(t)), self.e(n.args[0]), self.e(n.args[1]))
        if self.mod.cls(t).kind == "notification":
            return "std::make_shared<const %s>(%s)" % (t, ", ".join(["std::shared_ptr<const LedgerModel>(shared_from_this())"] + [self.e(a) for a in n.args]))
        return "%s()" % t

    def call(self, n):
        b = getattr(n, "builtin", None)
        args = [self.e(a) for a in n.args]
        if b == "notify":
            return "NotifyClients(%s, %s)" % (cstr(n.args[0].nty), args[0])
        if b == "data":
            return "data()"
        if b == "copy":
            return "%s(%s)" % (n.ty, "*this" if n.obj is None else self.e(n.obj))
        if b and b.startswith("list."):
            o = self.e(n.obj); m = b[5:]
            if m == "size": return "((int32_t)%s.size())" % o
            if m == "add": return "%s.push_back(%s)" % (o, args[0])
            if m == "clear": return "%s.clear()" % o
            if m == "removeLast": return "lrl::popBack(%s)" % o
            if m == "copy": return "%s(%s)" % (ct(n.obj.ty), o)
        if b == "str": return "std::to_string(%s)" % args[0]
        if b == "len": return "((int32_t)%s.size())" % args[0]
        if b == "charCode": return "((int32_t)(unsigned char)%s.at(%s))" % (args[0], args[1])
        if b == "substring": return "lrl::substring(%s, %s, %s)" % tuple(args)
        if b in ("abs", "min", "max"): return "lrl::%s(%s)" % (b, ", ".join(args))
        if b == "toInt": return "static_cast<int32_t>(%s)" % args[0]
        if b == "toLong": return "static_cast<int64_t>(%s)" % args[0]
        m = n.method
        name = mangle(m.name)
        if m.static: return "%s::%s(%s)" % (n.target_cls.name, name, ", ".join(args))
        target = "" if n.obj is None else self.e(n.obj) + "."
        return "%s%s(%s)" % (target, name, ", ".join(args))

    # ------------------------------------------------------------ statements
    def default(self, t):
        return {"int": "0", "long": "0", "bool": "false", "string": 'std::string()'}.get(t, "%s()" % ct(t))

    def block(self, stmts, ind):
        for s in stmts: self.stmt(s, ind)

    def cond(self, n):
        """A condition without its outer parentheses (if ((a == b)) warns)."""
        text = self.e(n)
        if text.startswith("(") and text.endswith(")"):
            depth = 0
            for i, ch in enumerate(text):
                depth += ch == "("
                depth -= ch == ")"
                if depth == 0 and i < len(text) - 1:
                    return text
            return text[1:-1]
        return text

    def stmt(self, s, ind):
        k = s.kind
        if k == "var":
            init = self.e(s.init) if s.init is not None else self.default(s.vty)
            self.w(ind, "%s %s = %s;" % (ct(s.vty), mangle(s.name), init))
        elif k == "assign":
            t, val = self.e(s.target), self.e(s.expr)
            if s.op == "/=": self.w(ind, "%s = lrl::idiv(%s, %s);" % (t, t, val))
            elif s.op == "%=": self.w(ind, "%s = lrl::imod(%s, %s);" % (t, t, val))
            else: self.w(ind, "%s %s %s;" % (t, s.op, val))
        elif k == "expr": self.w(ind, self.e(s.expr) + ";")
        elif k == "if":
            self.w(ind, "if (%s) {" % self.cond(s.cond)); self.block(s.then, ind + 1)
            els = s.els
            while els is not None:
                if len(els) == 1 and els[0].kind == "if":
                    n = els[0]
                    self.w(ind, "} else if (%s) {" % self.cond(n.cond)); self.block(n.then, ind + 1); els = n.els
                else:
                    self.w(ind, "} else {"); self.block(els, ind + 1); els = None
            self.w(ind, "}")
        elif k == "while":
            self.w(ind, "while (%s) {" % self.cond(s.cond)); self.block(s.body, ind + 1); self.w(ind, "}")
        elif k == "for":
            self.tmp += 1; h = "hi%d" % self.tmp; v = mangle(s.var)
            self.w(ind, "for (int32_t %s = %s, %s = %s; %s < %s; %s++) {" % (v, self.e(s.lo), h, self.e(s.hi), v, h, v))
            self.block(s.body, ind + 1); self.w(ind, "}")
        elif k == "return": self.w(ind, "return;" if s.expr is None else "return %s;" % self.e(s.expr))
        elif k == "break": self.w(ind, "break;")
        elif k == "continue": self.w(ind, "continue;")

    # ------------------------------------------------------------ serialization
    def ser(self, out, t, v, d=1):
        if t in ("int", "long"): return "%s += std::to_string(%s);" % (out, v)
        if t == "bool": return '%s += (%s) ? "true" : "false";' % (out, v)
        if t == "string": return "lrl::jsonStr(%s, %s);" % (out, v)
        if is_list(t):
            i = "i%d" % d
            return ("%s += '['; for (size_t %s = 0; %s < %s.size(); %s++) { if (%s) %s += ','; %s } %s += ']';"
                    % (out, i, i, v, i, i, out, self.ser(out, elem(t), "%s[%s]" % (v, i), d + 1), out))
        return "%s.toJson(%s);" % (v, out)

    def deser(self, t, v, d=1):
        if t == "int": return "lrl::toInt(%s)" % v
        if t == "long": return "lrl::toLong(%s)" % v
        if t == "bool": return "lrl::toBool(%s)" % v
        if t == "string": return "lrl::toStr(%s)" % v
        if is_list(t):
            x = "x%d" % d
            return "lrl::readList<%s>(%s, [&](const lrl::Json& %s) { return %s; })" % (ct(elem(t)), v, x, self.deser(elem(t), x, d + 1))
        return "%s::fromJson(%s)" % (t, v)

    def field_ser_lines(self, c, ind, out="out", after_header=False):
        for i, f in enumerate(c.fields):
            sep = "," if (i or after_header) else ""
            self.w(ind, '%s += "%s\\"%s\\":";' % (out, sep, f.name))
            self.w(ind, self.ser(out, f.ty, "m_" + f.name))

    def field_load_lines(self, c, ind, target):
        self.w(ind, "lrl::onlyKeys(d, {%s});" % ", ".join('"%s"' % k for k in json_keys(c)))
        for f in c.fields:
            self.w(ind, '%sm_%s = %s;' % (target, f.name, self.deser(f.ty, 'lrl::req(d, "%s")' % f.name)))

    # ------------------------------------------------------------ methods
    def param_decl(self, m, pt, pn):
        if is_ref(pt):
            return ("%s& %s" if pn in self.mut[id(m)] else "const %s& %s") % (ct(pt), mangle(pn))
        if pt == "string": return "const std::string& %s" % mangle(pn)
        return "%s %s" % (ct(pt), mangle(pn))

    def method(self, m, ind, name=None):
        params = ", ".join(self.param_decl(m, pt, pn) for pt, pn in m.params)
        q = "static " if m.static else ""
        c = " const" if (m.const and not m.static) else ""
        self.w(ind, "%s%s %s(%s)%s {" % (q, ct(m.ret), name or mangle(m.name), params, c))
        self.block(m.body, ind + 1)
        self.w(ind, "}"); self.w(0, "")

    def field_decls(self, c, ind):
        for f in c.fields:
            init = self.e(f.init) if f.init is not None else self.default(f.ty)
            self.w(ind, "%s m_%s = %s;" % (ct(f.ty), f.name, init))

    def ctor_params(self, c):
        return "".join(", %s %s" % (ct(f.ty) if is_prim(f.ty) and f.ty != "string" else "const %s&" % ct(f.ty), mangle(f.name)) for f in c.fields)

    # ------------------------------------------------------------ declarations
    def gen_class(self, c):
        n = c.name
        self.w(0, "class %s {" % n); self.w(0, "public:")
        self.field_decls(c, 1); self.w(0, "")
        self.w(1, "void toJson(std::string& out) const {")
        self.w(2, "out += '{';"); self.field_ser_lines(c, 2); self.w(2, "out += '}';"); self.w(1, "}"); self.w(0, "")
        self.w(1, "static %s fromJson(const lrl::Json& d) {" % n)
        self.w(2, "lrl::obj(d);")
        self.w(2, "%s c;" % n)
        self.field_load_lines(c, 2, "c.")
        self.w(2, "return c;"); self.w(1, "}"); self.w(0, "")
        for m in c.methods: self.method(m, 1)
        self.w(0, "};"); self.w(0, "")

    def gen_notification(self, c):
        n = c.name
        self.w(0, "class %s : public LedgerNotification, public lrl::NotificationIface {" % n)
        self.w(0, "public:")
        inits = "".join(", m_%s(%s)" % (f.name, mangle(f.name)) for f in c.fields)
        self.w(1, "%s(std::shared_ptr<const LedgerModel> model%s) : LedgerNotification(%s, model)%s {}" % (n, self.ctor_params(c), cstr(n), inits))
        for f in c.fields: self.w(1, "%s get%s() const { return m_%s; }" % (ct(f.ty), cap(f.name), f.name))
        terms = [cstr(n)]
        for f in c.fields:
            terms.append('std::string(m_%s ? "1" : "0")' % f.name if f.ty == "bool" else "std::to_string(m_%s)" % f.name if f.ty != "string" else "m_%s" % f.name)
        self.w(1, "std::string describe() const override { return std::string() + %s; }" % ' + "|" + '.join(terms))
        self.w(0, "private:")
        for f in c.fields: self.w(1, "%s m_%s;" % (ct(f.ty), f.name))
        self.w(0, "};"); self.w(0, "")

    def gen_command(self, c):
        n = c.name
        m = c.method("execute")
        session = c.role == "session"
        base = "LedgerSessionCommand" if session else "LedgerCommand"
        model = (self.session if session else self.player).name
        self.w(0, "class %s : public %s {" % (n, base))
        self.w(0, "public:")
        self.w(1, "inline static const std::string COMMAND_ID = %s;" % cstr(n)); self.w(0, "")
        inits = "".join(", m_%s(%s)" % (f.name, mangle(f.name)) for f in c.fields)
        self.w(1, "%s(uint32_t modelID%s) : %s(modelID, COMMAND_ID)%s {}" % (n, self.ctor_params(c), base, inits))
        for f in c.fields: self.w(1, "%s get%s() const { return m_%s; }" % (ct(f.ty), cap(f.name), f.name))
        self.w(0, "")
        self.w(1, "std::string ToJson() const override {")
        self.w(2, "std::string out = lrl::commandHeaderJson(GetModelID(), GetTimestamp(), GetSequenceNumber(), COMMAND_ID);")
        self.field_ser_lines(c, 2, after_header=True)
        self.w(2, "out += '}';"); self.w(2, "return out;"); self.w(1, "}"); self.w(0, "")
        self.w(1, "static std::shared_ptr<%s> fromJson(const lrl::Json& d) {" % n)
        self.w(2, "std::shared_ptr<%s> c(new %s());" % (n, n))
        self.field_load_lines(c, 2, "c->")
        self.w(2, "uint32_t modelID; uint64_t timestamp; int64_t sequence;")
        self.w(2, "lrl::readCommandHeader(d, modelID, timestamp, sequence);")
        self.w(2, "c->RestoreHeader(modelID, timestamp, sequence);")
        self.w(2, "return c;"); self.w(1, "}"); self.w(0, "")
        self.w(0, "private:")
        self.w(1, "%s() : %s(0, COMMAND_ID) {}" % (n, base))
        self.field_decls(c, 1); self.w(0, "")
        self.w(1, "bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequence) override {")
        if session:
            self.w(2, "return execute(static_cast<%s&>(*model), GetSeat(), (int64_t)timestamp, sequence);" % model)
        else:
            self.w(2, "return execute(static_cast<%s&>(*model), (int64_t)timestamp, sequence);" % model)
        self.w(1, "}"); self.w(0, "")
        self.method(m, 1, "execute")
        self.w(0, "};"); self.w(0, "")

    def gen_model(self, c):
        n = c.name
        player = c.role == "player"
        base = "LedgerPlayerModel" if player else "LedgerModel"
        self.w(0, "class %s : public %s, public std::enable_shared_from_this<%s> {" % (n, base, n))
        for k in self.mod.of("command"): self.w(1, "friend class %s;" % k.name)
        self.w(1, "friend class GameImpl;")
        self.w(0, "public:")
        self.w(1, "std::string ToJson() const override {")
        self.w(2, "std::string out = %s();" % ("PlayerJsonPrefix" if player else "LedgerJsonPrefix"))
        self.field_ser_lines(c, 2, after_header=True); self.w(2, "out += '}';"); self.w(2, "return out;"); self.w(1, "}"); self.w(0, "")
        self.w(1, "static std::shared_ptr<%s> fromState(const lrl::Json& d) {" % n)
        self.w(2, "std::shared_ptr<%s> c = std::make_shared<%s>();" % (n, n))
        if player:
            if self.session:
                self.w(2, "c->RestorePlayer(d, [](const lrl::Json& s) { return std::shared_ptr<LedgerModel>(%s::fromState(s)); });" % self.session.name)
            else:
                self.w(2, 'c->RestorePlayer(d, [](const lrl::Json&) -> std::shared_ptr<LedgerModel> { throw lrl::JsonError("this game has no sessions"); });')
        else:
            self.w(2, "uint32_t modelID; uint64_t timestamp, total;")
            self.w(2, "lrl::readLedgerHeader(d, modelID, timestamp, total);")
            self.w(2, "c->RestoreLedger(modelID, timestamp, total);")
        self.field_load_lines(c, 2, "c->")
        self.w(2, "return c;"); self.w(1, "}"); self.w(0, "")
        for m in c.methods:
            if m.const or m.static: self.method(m, 1)
        if player and self.session:
            s = self.session.name
            self.w(0, "protected:")
            self.w(1, "bool SessionChanged(const LedgerModel& session, int32_t seat) override { return sessionChanged(static_cast<const %s&>(session), seat); }" % s)
            if c.method("sessionJoined"):
                self.w(1, "void SessionJoined(const LedgerModel& session, int32_t seat) override { sessionJoined(static_cast<const %s&>(session), seat); }" % s)
            self.w(0, "")
        self.w(0, "private:")
        self.field_decls(c, 1); self.w(0, "")
        for m in c.methods:
            if not (m.const or m.static): self.method(m, 1)
        self.w(0, "};"); self.w(0, "")

    def dispatch(self, cmds, ret, ind):
        self.w(ind, "try {")
        self.w(ind + 1, 'std::string id = lrl::toStr(lrl::req(lrl::obj(json), "m_commandID"));')
        for c in cmds:
            self.w(ind + 1, 'if (id == %s::COMMAND_ID) return %s::fromJson(json);' % (c.name, c.name))
        self.w(ind + 1, 'error = "unknown command id";')
        self.w(ind + 1, "return nullptr;")
        self.w(ind, '} catch (const lrl::JsonError& e) { error = std::string("command invalid: ") + e.what(); return nullptr; }')

    def gen_game(self):
        p, s, d = self.player.name, self.session, self.data.name
        self.w(0, "// ---------------------------------------------------------------- what the framework uses")
        self.w(0, "class GameImpl : public LedgerGame {")
        self.w(0, "public:")
        self.w(1, "std::string DefaultDataJson() const override { std::string out; %s().toJson(out); return out; }" % d)
        self.w(1, "void LoadData(const lrl::Json& json) const override { dataSlot() = std::make_shared<const %s>(%s::fromJson(json)); }" % (d, d))
        self.w(1, "std::shared_ptr<LedgerPlayerModel> CreatePlayer(uint32_t playerID) const override {")
        self.w(2, "std::shared_ptr<%s> player = std::make_shared<%s>();" % (p, p))
        self.w(2, "player->SetModelID(playerID);"); self.w(2, "player->initialSetup();"); self.w(2, "return player;"); self.w(1, "}")
        self.w(1, "std::shared_ptr<LedgerPlayerModel> LoadPlayer(const lrl::Json& state) const override { return %s::fromState(state); }" % p)
        self.w(1, "std::shared_ptr<LedgerCommand> CreateGameCommand(const lrl::Json& json, std::string& error) const override {")
        self.dispatch(self.mod.of("command", "player"), "LedgerCommand", 2)
        self.w(1, "}")
        if s:
            self.w(1, "bool HasSessions() const override { return true; }")
            self.w(1, "std::shared_ptr<LedgerModel> CreateSession(uint32_t sessionID, int32_t seats) const override {")
            self.w(2, "std::shared_ptr<%s> session = std::make_shared<%s>();" % (s.name, s.name))
            self.w(2, "session->SetModelID(sessionID);"); self.w(2, "session->initialSetup(seats);"); self.w(2, "return session;"); self.w(1, "}")
            self.w(1, "std::shared_ptr<LedgerModel> LoadSession(const lrl::Json& state) const override { return %s::fromState(state); }" % s.name)
            self.w(1, "std::shared_ptr<LedgerSessionCommand> CreateSessionCommand(const lrl::Json& json, std::string& error) const override {")
            self.dispatch(self.mod.of("command", "session"), "LedgerSessionCommand", 2)
            self.w(1, "}")
        cheats = [c.name for c in self.mod.of("command") if c.cheat]
        self.w(1, "static bool IsCheat(const std::string& id) { return %s; }" % (" || ".join('id == "%s"' % x for x in cheats) or "false"))
        self.w(0, "};"); self.w(0, "")

    # ------------------------------------------------------------ files
    def header(self, includes):
        self.w(0, "// GENERATED by generator/build_models.py from %s -- do not edit." % self.src)
        self.w(0, "#pragma once")
        for h in includes: self.w(0, "#include %s" % (h if h.startswith("<") else '"%s"' % h))
        self.w(0, "")

    def logic(self):
        self.header(["ledger/LedgerGame.h", "ledger/LedgerNotification.h", "ledger/LrlRuntime.h", "data/game_data.h", "<memory>", "<string>", "<vector>"])
        self.w(0, "namespace %s {" % self.ns); self.w(0, "")
        for k in self.mod.consts:
            self.w(0, "const %s %s = %s;" % (ct(k.ty), k.name, self.e(k.expr)))
        self.w(0, "")
        for k in self.mod.of("class"): self.gen_class(k)
        for k in self.mod.of("notification"): self.gen_notification(k)
        for k in self.mod.classes:
            if k.kind == "model" or k.kind == "command":
                self.w(0, "class %s;" % k.name)
        self.w(0, "")
        if self.session:
            self.gen_model(self.session)
            for k in self.mod.of("command", "session"): self.gen_command(k)
        self.gen_model(self.player)
        for k in self.mod.of("command", "player"): self.gen_command(k)
        self.gen_game()
        self.w(0, "} // namespace %s" % self.ns); self.w(0, "")
        self.w(0, "namespace ledger_generated {")
        self.w(0, "inline const LedgerGame& Game() { static %s::GameImpl game; return game; }" % self.ns)
        self.w(0, "}")
        return self.text()

    def data_file(self):
        c = self.data
        self.header(["ledger/LrlRuntime.h", "<memory>", "<string>"])
        self.w(0, "namespace %s {" % self.ns); self.w(0, "")
        self.w(0, "// read-only for the rules (data().field); the worker loads the values of its data version")
        self.gen_class(c)
        self.w(0, "inline std::shared_ptr<const %s>& dataSlot() { static std::shared_ptr<const %s> current = std::make_shared<const %s>(); return current; }" % (c.name, c.name, c.name))
        self.w(0, "inline const %s& data() { return *dataSlot(); }" % c.name); self.w(0, "")
        self.w(0, "} // namespace %s" % self.ns)
        return self.text()

    def server(self):
        self.header(["logic/game_logic.h"])
        r = self.referee
        self.w(0, "namespace %s {" % self.ns); self.w(0, "")
        if r:
            s = self.session.name
            self.w(0, "class %s : public LedgerReferee {" % r.name)
            self.w(0, "public:")
            self.w(1, "int32_t Seats() const override { return seats(); }")
            self.w(1, "bool CanAct(const LedgerModel& session, int32_t seat) const override { return canAct(static_cast<const %s&>(session), seat); }" % s)
            self.w(1, "std::string Result(const LedgerModel& session) const override { return result(static_cast<const %s&>(session)); }" % s)
            self.w(0, "")
            for m in r.methods: self.method(m, 1)
            self.w(0, "};"); self.w(0, "")
        self.w(0, "} // namespace %s" % self.ns); self.w(0, "")
        self.w(0, "namespace ledger_generated {")
        if r:
            self.w(0, "inline const LedgerReferee* Referee() { static %s::%s referee; return &referee; }" % (self.ns, r.name))
        else:
            self.w(0, "inline const LedgerReferee* Referee() { return nullptr; }")
        self.w(0, "}")
        return self.text()

def emit(mod, src):
    """{"logic": {path: text}, "data": {...}, "server": {...}} with paths relative to each folder."""
    e = CppEmitter(mod, src)
    return {"logic": {"game_logic.h": e.logic()}, "data": {"game_data.h": e.data_file()}, "server": {"game_server.h": e.server()}}
