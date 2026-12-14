"""C++ emitter: LRL -> header-only <module>_gen.h built on the C++ ledger framework (cpp/include/ledger)."""
from lrl_front import is_list, elem, is_prim, is_ref
from emit_common import cap, walk_exprs

CPP_RESERVED = set("""alignas alignof and and_eq asm auto bitand bitor bool break case catch char class compl const constexpr const_cast
continue decltype default delete do double dynamic_cast else enum explicit export extern false float for friend goto if inline int long
mutable namespace new noexcept not not_eq nullptr operator or or_eq private protected public register reinterpret_cast return short signed
sizeof static static_assert static_cast struct switch template this thread_local throw true try typedef typeid typename union unsigned using
virtual void volatile wchar_t while xor xor_eq NULL EOF errno stdin stdout stderr""".split())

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

def mutated_fixpoint(mod):
    """For every user method: set of parameter names that its body may modify (transitively)."""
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
                            if i < len(cm.params) and cm.params[i][1] in mut[id(cm)] and a.kind == "name" and a.name in names:
                                found.add(a.name)
            walk_exprs(m.body, visit)
            if not found <= mut[id(m)]:
                mut[id(m)] |= found; changed = True
    return mut

class CppEmitter:
    def __init__(self, mod, src):
        self.mod, self.src, self.out = mod, src, []
        self.ns = mod.name
        self.mut = mutated_fixpoint(mod)
        self.tmp = 0

    def w(self, ind, line): self.out.append("    " * ind + line)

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
            return "std::make_shared<const %s>(%s)" % (t, ", ".join(["lrl::constModel(shared_from_this())"] + [self.e(a) for a in n.args]))
        return "%s()" % t

    def call(self, n):
        b = getattr(n, "builtin", None)
        args = [self.e(a) for a in n.args]
        if b == "notify":
            nt = n.args[0].nty
            return "NotifyClients(%s, %s)" % (cstr(nt), args[0])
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
            self.w(ind, "if (%s) {" % self.e(s.cond)); self.block(s.then, ind + 1)
            els = s.els
            while els is not None:
                if len(els) == 1 and els[0].kind == "if":
                    n = els[0]
                    self.w(ind, "} else if (%s) {" % self.e(n.cond)); self.block(n.then, ind + 1); els = n.els
                else:
                    self.w(ind, "} else {"); self.block(els, ind + 1); els = None
            self.w(ind, "}")
        elif k == "while":
            self.w(ind, "while (%s) {" % self.e(s.cond)); self.block(s.body, ind + 1); self.w(ind, "}")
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

    def field_ser_lines(self, c, ind, out="out"):
        for i, f in enumerate(c.fields):
            sep = "," if (i or c.kind in ("model", "command")) else ""
            self.w(ind, '%s += "%s\\"%s\\":";' % (out, sep, f.name))
            self.w(ind, self.ser(out, f.ty, "m_" + f.name))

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

    # ------------------------------------------------------------ classes
    def gen_class(self, c):
        n = c.name
        self.w(0, "class %s {" % n); self.w(0, "public:")
        self.field_decls(c, 1); self.w(0, "")
        self.w(1, "void toJson(std::string& out) const {")
        self.w(2, "out += '{';"); self.field_ser_lines(c, 2); self.w(2, "out += '}';"); self.w(1, "}"); self.w(0, "")
        self.w(1, "static %s fromJson(const lrl::Json& d) {" % n)
        self.w(2, "%s c;" % n)
        for f in c.fields: self.w(2, 'c.m_%s = %s;' % (f.name, self.deser(f.ty, 'lrl::req(d, "%s")' % f.name)))
        self.w(2, "return c;"); self.w(1, "}"); self.w(0, "")
        for m in c.methods: self.method(m, 1)
        self.w(0, "};"); self.w(0, "")

    def gen_notification(self, c):
        n = c.name
        self.w(0, "class %s : public LedgerNotification, public lrl::NotificationIface {" % n)
        self.w(0, "public:")
        params = "".join(", %s %s" % (ct(f.ty) if f.ty != "string" else "const std::string&", mangle(f.name)) for f in c.fields)
        inits = "".join(", m_%s(%s)" % (f.name, mangle(f.name)) for f in c.fields)
        self.w(1, "%s(std::shared_ptr<const LedgerModel> model%s) : LedgerNotification(%s, model)%s {}" % (n, params, cstr(n), inits))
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
        self.w(0, "class %s : public LedgerCommand, public lrl::CommandIface {" % n)
        self.w(0, "public:")
        params = "".join(", %s %s" % (ct(f.ty) if f.ty != "string" else "const std::string&", mangle(f.name)) for f in c.fields)
        inits = "".join(", m_%s(%s)" % (f.name, mangle(f.name)) for f in c.fields)
        self.w(1, "%s(uint32_t modelId%s) : LedgerCommand(modelId, %s)%s {}" % (n, params, cstr(n), inits))
        for f in c.fields: self.w(1, "%s get%s() const { return m_%s; }" % (ct(f.ty), cap(f.name), f.name))
        self.w(0, "")
        self.w(1, "std::string serialize() const override {")
        self.w(2, "std::string out;")
        self.w(2, 'out += "{\\"m_modelID\\":" + std::to_string(m_wire ? m_wireModel : GetModelID()) + ",\\"m_timestamp\\":" + std::to_string(m_wire ? m_wireTs : GetTimestamp()) + ",\\"m_sequenceNumber\\":" + std::to_string(m_wire ? m_wireSeq : GetSequenceNumber()) + ",\\"m_commandID\\":\\"%s\\"";' % n)
        self.field_ser_lines(c, 2)
        self.w(2, "out += '}';"); self.w(2, "return out;"); self.w(1, "}")
        self.w(1, "std::string ToJson() const override { return serialize(); }"); self.w(0, "")
        self.w(1, "static std::shared_ptr<LedgerCommand> fromJson(const lrl::Json& d) {")
        self.w(2, "std::shared_ptr<%s> c(new %s());" % (n, n))
        for f in c.fields: self.w(2, 'c->m_%s = %s;' % (f.name, self.deser(f.ty, 'lrl::req(d, "%s")' % f.name)))
        self.w(2, "return c;"); self.w(1, "}"); self.w(0, "")
        self.w(1, "void setWire(uint32_t modelId, uint64_t ts, int64_t seq) override { m_wire = true; m_modelID = modelId; m_wireModel = modelId; m_wireTs = ts; m_wireSeq = seq; }")
        self.w(1, "int64_t wireSequence() const override { return m_wire ? m_wireSeq : GetSequenceNumber(); }")
        self.w(1, "uint64_t wireTimestamp() const override { return m_wire ? m_wireTs : GetTimestamp(); }")
        self.w(1, "const std::string& commandId() const override { return GetCommandID(); }")
        self.w(0, "private:")
        self.w(1, "%s() : LedgerCommand(0, %s) {}" % (n, cstr(n)))
        self.w(1, "bool m_wire = false; uint32_t m_wireModel = 0; uint64_t m_wireTs = 0; int64_t m_wireSeq = -1;")
        self.field_decls(c, 1); self.w(0, "")
        mp = m.params
        self.w(1, "bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequence) override {")
        self.w(2, "return execute(static_cast<%s&>(*model), (int64_t)timestamp, sequence);" % self.model.name); self.w(1, "}"); self.w(0, "")
        self.method(m, 1, "execute")
        self.w(0, "};"); self.w(0, "")

    def gen_model(self, c, cmds):
        n = c.name
        self.w(0, "class %s : public LedgerModel, public std::enable_shared_from_this<%s> {" % (n, n))
        for k in cmds: self.w(0, "    friend class %s;" % k.name)
        self.w(0, "    friend struct Game;")
        self.w(0, "public:")
        self.w(1, "std::string serialize() const {")
        self.w(2, 'std::string out = "{\\"m_modelID\\":" + std::to_string(GetModelID()) + ",\\"m_timestamp\\":" + std::to_string(GetTimestamp()) + ",\\"m_totalCommandsExecuted\\":" + std::to_string(GetTotalCommandsExecuted());')
        self.field_ser_lines(c, 2); self.w(2, "out += '}';"); self.w(2, "return out;"); self.w(1, "}")
        self.w(1, "std::string ToJson() const override { return serialize(); }"); self.w(0, "")
        self.w(1, "static std::shared_ptr<%s> fromState(const lrl::Json& d) {" % n)
        self.w(2, "std::shared_ptr<%s> c = std::make_shared<%s>();" % (n, n))
        self.w(2, 'int64_t mid = lrl::toLong(lrl::req(d, "m_modelID")), ts = lrl::toLong(lrl::req(d, "m_timestamp")), total = lrl::toLong(lrl::req(d, "m_totalCommandsExecuted"));')
        self.w(2, 'if (mid < 0 || mid > 4294967295LL || ts < 0 || total < 0) throw lrl::JsonError("bad ledger header");')
        self.w(2, "c->SetModelID((unsigned int)mid); c->SetTimestamp((uint64_t)ts);")
        self.w(2, "while ((int64_t)c->GetTotalCommandsExecuted() < total) c->IncreaseCommandsExecutedCount();")
        for f in c.fields: self.w(2, 'c->m_%s = %s;' % (f.name, self.deser(f.ty, 'lrl::req(d, "%s")' % f.name)))
        self.w(2, "return c;"); self.w(1, "}"); self.w(0, "")
        for m in c.methods:
            if m.const or m.static: self.method(m, 1)
        self.w(0, "private:")
        self.field_decls(c, 1); self.w(0, "")
        for m in c.methods:
            if not (m.const or m.static): self.method(m, 1)
        self.w(0, "};"); self.w(0, "")

    def generate(self):
        self.model = [c for c in self.mod.classes if c.kind == "model"][0]
        cmds = [c for c in self.mod.classes if c.kind == "command"]
        self.w(0, "// GENERATED by generator/lrlgen.py from %s -- do not edit." % self.src)
        self.w(0, "#pragma once")
        for h in ["ledger/LedgerModel.h", "ledger/LedgerCommand.h", "ledger/LedgerNotification.h", "lrl_runtime.h"]:
            self.w(0, '#include "%s"' % h)
        self.w(0, ""); self.w(0, "namespace %s {" % self.ns); self.w(0, "")
        for k in self.mod.consts:
            self.w(0, "const %s %s = %s;" % (ct(k.ty), k.name, self.e(k.expr)))
        self.w(0, "")
        for c in self.mod.classes:
            if c.kind == "class": self.gen_class(c)
            elif c.kind == "notification": self.gen_notification(c)
            elif c.kind == "model": self.gen_model(c, cmds)
            elif c.kind == "command": self.gen_command(c)
        m = self.model
        self.w(0, "// ---------------------------------------------------------------- registry")
        self.w(0, "struct Game {")
        self.w(1, "typedef %s Model;" % m.name)
        self.w(1, "static std::shared_ptr<LedgerModel> createModel(uint32_t modelId, uint64_t now) {")
        self.w(2, "std::shared_ptr<%s> m = std::make_shared<%s>();" % (m.name, m.name))
        self.w(2, "m->SetModelID(modelId); m->SetTimestamp(now); m->initialSetup((int64_t)now);"); self.w(2, "return m;"); self.w(1, "}")
        self.w(1, "static std::shared_ptr<LedgerModel> loadModel(const lrl::Json& state) { return %s::fromState(state); }" % m.name)
        self.w(1, "static std::string serialize(const LedgerModel& m) { return static_cast<const %s&>(m).serialize(); }" % m.name)
        self.w(1, "static bool isCheat(const std::string& id) { return %s; }" % (" || ".join('id == "%s"' % c.name for c in cmds if c.cheat) or "false"))
        self.w(1, "// LedgerNotification has no describe(): dispatch on the event id")
        self.w(1, "static std::string describe(const std::string& id, const LedgerNotification& n) {")
        for c in self.mod.classes:
            if c.kind == "notification": self.w(2, 'if (id == "%s") return static_cast<const %s&>(n).describe();' % (c.name, c.name))
        self.w(2, 'return id;'); self.w(1, "}")
        self.w(1, "// returns null and sets err on failure; unknown id => err == \"unknown command id\"")
        self.w(1, "static std::shared_ptr<LedgerCommand> createCommand(const lrl::Json& d, std::string& err) {")
        self.w(2, "try {")
        self.w(3, 'std::string cid = lrl::toStr(lrl::req(d, "m_commandID"));')
        self.w(3, "std::shared_ptr<LedgerCommand> c;")
        first = True
        for c in cmds:
            self.w(3, '%sif (cid == "%s") c = %s::fromJson(d);' % ("" if first else "else ", c.name, c.name)); first = False
        self.w(3, 'else { err = "unknown command id"; return nullptr; }')
        self.w(3, 'int64_t mid = lrl::toLong(lrl::req(d, "m_modelID")), ts = lrl::toLong(lrl::req(d, "m_timestamp")), seq = lrl::toLong(lrl::req(d, "m_sequenceNumber"));')
        self.w(3, 'if (mid < 0 || mid > 4294967295LL || ts < 0 || seq < -1) { err = "bad command header"; return nullptr; }')
        self.w(3, "dynamic_cast<lrl::CommandIface*>(c.get())->setWire((uint32_t)mid, (uint64_t)ts, seq);")
        self.w(3, "return c;")
        self.w(2, "} catch (const lrl::JsonError& e) { err = std::string(\"command body invalid: \") + e.what(); return nullptr; }")
        self.w(1, "}")
        self.w(0, "};"); self.w(0, ""); self.w(0, "} // namespace %s" % self.ns)
        return "\n".join(self.out) + "\n"

def emit(mod, src):
    return CppEmitter(mod, src).generate()
