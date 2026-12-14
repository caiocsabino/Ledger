"""Java emitter: LRL -> <module>/<Module>.java (one outer class with static nested classes)."""
import json
from lrl_front import is_list, elem, is_prim, is_ref
from emit_common import cap

JAVA_RESERVED = set("""abstract assert boolean break byte case catch char class const continue default do double else enum extends final
finally float for goto if implements import instanceof int interface long native new package private protected public return short static
strictfp super switch synchronized this throw throws transient try void volatile while true false null var record yield""".split())
BOX = {"int": "Integer", "long": "Long", "bool": "Boolean", "string": "String"}

def mangle(n): return n + "_" if n in JAVA_RESERVED else n

def jt(t, boxed=False):
    if t == "int": return "Integer" if boxed else "int"
    if t == "long": return "Long" if boxed else "long"
    if t == "bool": return "Boolean" if boxed else "boolean"
    if t == "string": return "String"
    if t == "void": return "void"
    if is_list(t): return "ArrayList<%s>" % jt(elem(t), True)
    return t

def unbox_cast(t):
    return {"int": "(int)", "long": "(long)", "bool": "(boolean)"}.get(t, "")

class JavaEmitter:
    def __init__(self, mod, src):
        self.mod, self.src, self.out = mod, src, []
        self.cname = cap(mod.name)
        self.tmp = 0

    def w(self, ind, line): self.out.append("    " * ind + line)

    # ------------------------------------------------------------ expressions
    def e(self, n):
        k = n.kind
        if k == "int": return str(n.val)
        if k == "long": return "%dL" % n.val
        if k == "bool": return "true" if n.val else "false"
        if k == "str": return json.dumps(n.val)
        if k == "name":
            if n.res == "field": return "this." + n.name
            if n.res in ("const", "class"): return n.name
            return mangle(n.name)
        if k == "field": return "%s.%s" % (self.e(n.obj), n.name)
        if k == "index":
            return "%s%s.get(%s)" % (unbox_cast(n.ty), self.e(n.obj), self.e(n.idx))
        if k == "un": return "(%s%s)" % (n.op, self.e(n.e))
        if k == "bin":
            a, b, op = self.e(n.l), self.e(n.r), n.op
            if op in ("==", "!=") and n.l.ty == "string":
                return ("(%s.equals(%s))" if op == "==" else "(!%s.equals(%s))") % (a, b)
            return "(%s %s %s)" % (a, op, b)
        if k == "cond": return "(%s ? %s : %s)" % (self.e(n.c), self.e(n.a), self.e(n.b))
        if k == "listlit":
            et = elem(n.ty)
            items = ", ".join(("(%s)(%s)" % (jt(et), self.e(x))) if is_prim(et) and et != "string" else self.e(x) for x in n.elems)
            return "new %s(Arrays.asList(new %s[]{%s}))" % (jt(n.ty), jt(et, True), items)
        if k == "new": return self.new(n)
        if k == "call": return self.call(n)
        raise AssertionError(k)

    def new(self, n):
        t = n.nty
        if is_list(t):
            if not n.args: return "new %s()" % jt(t)
            et = elem(t)
            v = self.e(n.args[1])
            if is_prim(et) and et != "string": v = "(%s)(%s)" % (jt(et), v)
            return "Lrl.<%s>fill(%s, %s)" % (jt(et, True), self.e(n.args[0]), v)
        if self.mod.cls(t).kind == "notification":
            return "new %s(%s)" % (t, ", ".join(["view()"] + [self.e(a) for a in n.args]))
        return "new %s()" % t

    def call(self, n):
        b = getattr(n, "builtin", None)
        args = [self.e(a) for a in n.args]
        if b == "notify": return "notifyClients(%s)" % args[0]
        if b == "copy": return "%s.copy()" % ("this" if n.obj is None else self.e(n.obj))
        if b and b.startswith("list."):
            o = self.e(n.obj); m = b[5:]
            if m == "size": return "%s.size()" % o
            if m == "add": return "%s.add(%s)" % (o, args[0])
            if m == "clear": return "%s.clear()" % o
            if m == "removeLast": return "%s%s.remove(%s.size() - 1)" % (unbox_cast(elem(n.obj.ty)), o, o)
            if m == "copy": return "Lrl.copyList(%s)" % o
        if b == "str": return "String.valueOf(%s)" % args[0]
        if b == "len": return "%s.length()" % args[0]
        if b == "charCode": return "((int) %s.charAt(%s))" % (args[0], args[1])
        if b == "substring": return "%s.substring(%s, %s)" % tuple(args)
        if b in ("abs", "min", "max"): return "Math.%s(%s)" % (b, ", ".join(args))
        if b == "toInt": return "((int)(%s))" % args[0]
        if b == "toLong": return "((long)(%s))" % args[0]
        m = n.method
        name = mangle(m.name)
        if m.static: return "%s.%s(%s)" % (n.target_cls.name, name, ", ".join(args))
        target = "" if n.obj is None else self.e(n.obj) + "."
        return "%s%s(%s)" % (target, name, ", ".join(args))

    # ------------------------------------------------------------ statements
    def block(self, stmts, ind):
        for s in stmts: self.stmt(s, ind)

    def default(self, t):
        return {"int": "0", "long": "0L", "bool": "false", "string": '""'}.get(t, "null")

    def stmt(self, s, ind):
        k = s.kind
        if k == "var":
            init = self.e(s.init) if s.init is not None else self.default(s.vty)
            self.w(ind, "%s %s = %s;" % (jt(s.vty), mangle(s.name), init))
        elif k == "assign":
            t = s.target
            val = self.e(s.expr)
            if t.kind == "index":
                o, i = self.e(t.obj), self.e(t.idx)
                if s.op == "=":
                    self.w(ind, "%s.set(%s, %s);" % (o, i, val if t.ty not in ("int", "long") else "(%s)(%s)" % (t.ty, val)))
                else:
                    op = s.op[:-1]
                    cur = "%s%s.get(%s)" % (unbox_cast(t.ty), o, i)
                    cast = {"int": "(int)", "long": "(long)"}.get(t.ty, "")
                    self.w(ind, "%s.set(%s, %s(%s %s (%s)));" % (o, i, cast, cur, op, val))
            else:
                self.w(ind, "%s %s %s;" % (self.e(t), s.op, val))
        elif k == "expr":
            self.w(ind, self.e(s.expr) + ";")
        elif k == "if":
            self.w(ind, "if (%s) {" % self.e(s.cond)); self.block(s.then, ind + 1)
            els = s.els
            while els is not None:
                if len(els) == 1 and els[0].kind == "if":
                    n = els[0]
                    self.w(ind, "} else if (%s) {" % self.e(n.cond)); self.block(n.then, ind + 1)
                    els = n.els
                else:
                    self.w(ind, "} else {"); self.block(els, ind + 1); els = None
            self.w(ind, "}")
        elif k == "while":
            self.w(ind, "while (%s) {" % self.e(s.cond)); self.block(s.body, ind + 1); self.w(ind, "}")
        elif k == "for":
            self.tmp += 1; h = "hi%d" % self.tmp
            self.w(ind, "for (int %s = %s, %s = %s; %s < %s; %s++) {" % (mangle(s.var), self.e(s.lo), h, self.e(s.hi), mangle(s.var), h, mangle(s.var)))
            self.block(s.body, ind + 1); self.w(ind, "}")
        elif k == "return": self.w(ind, "return;" if s.expr is None else "return %s;" % self.e(s.expr))
        elif k == "break": self.w(ind, "break;")
        elif k == "continue": self.w(ind, "continue;")

    # ------------------------------------------------------------ serialization
    def ser(self, t, v, d=1):
        if t in ("int", "long"): return "String.valueOf(%s)" % v
        if t == "bool": return '(%s ? "true" : "false")' % v
        if t == "string": return "Lrl.jsonStr(%s)" % v
        if is_list(t):
            x = "x%d" % d
            return "Lrl.listJson(%s, %s -> %s)" % (v, x, self.ser(elem(t), x, d + 1))
        return "%s.toJson()" % v

    def deser(self, t, v, d=1):
        if t == "int": return "Lrl.toInt(%s)" % v
        if t == "long": return "Lrl.toLong(%s)" % v
        if t == "bool": return "Lrl.toBool(%s)" % v
        if t == "string": return "Lrl.toStr(%s)" % v
        if is_list(t):
            x = "x%d" % d
            return "Lrl.<%s>mapList(Lrl.toList(%s), %s -> %s)" % (jt(elem(t), True), v, x, self.deser(elem(t), x, d + 1))
        return "%s.fromJson(Lrl.obj(%s))" % (t, v)

    def copy_expr(self, t, v):
        if is_list(t): return "Lrl.copyList(%s)" % v
        if is_prim(t): return v
        return "%s.copy()" % v

    def json_concat(self, c, v="this."):
        parts = []
        for i, f in enumerate(c.fields):
            sep = "," if (i or c.kind in ("model", "command")) else ""
            parts.append('"%s\\"%s\\":" + %s' % (sep, f.name, self.ser(f.ty, v + f.name)))
        return " + ".join(parts)

    def method(self, m, ind, cls_kind=None):
        params = ", ".join("%s %s" % (jt(pt), mangle(pn)) for pt, pn in m.params)
        self.w(ind, "public %s%s %s(%s) {" % ("static " if m.static else "", jt(m.ret), mangle(m.name), params))
        self.block(m.body, ind + 1)
        self.w(ind, "}"); self.w(0, "")

    def field_decls(self, c, ind):
        for f in c.fields:
            init = self.e(f.init) if f.init is not None else self.default(f.ty)
            self.w(ind, "private %s %s = %s;" % (jt(f.ty), f.name, init))
        if c.fields: self.w(0, "")

    # ------------------------------------------------------------ classes
    def gen_class(self, c):
        n = c.name
        self.w(1, "public static final class %s implements Lrl.Copyable<%s> {" % (n, n))
        self.field_decls(c, 2)
        self.w(2, "public %s copy() {" % n)
        self.w(3, "%s c = new %s();" % (n, n))
        for f in c.fields: self.w(3, "c.%s = %s;" % (f.name, self.copy_expr(f.ty, "this." + f.name)))
        self.w(3, "return c;"); self.w(2, "}"); self.w(0, "")
        self.w(2, "public String toJson() {")
        self.w(3, 'return "{" + %s + "}";' % (self.json_concat(c) or '""')); self.w(2, "}"); self.w(0, "")
        self.w(2, "static %s fromJson(Map<String, Object> d) {" % n)
        self.w(3, "%s c = new %s();" % (n, n))
        for f in c.fields: self.w(3, 'c.%s = %s;' % (f.name, self.deser(f.ty, 'Lrl.req(d, "%s")' % f.name)))
        self.w(3, "return c;"); self.w(2, "}"); self.w(0, "")
        for m in c.methods: self.method(m, 2)
        self.w(1, "}"); self.w(0, "")

    def gen_notification(self, c):
        n = c.name
        self.w(1, "public static final class %s extends LedgerNotification {" % n)
        for f in c.fields: self.w(2, "private final %s %s;" % (jt(f.ty), f.name))
        params = "".join(", %s %s" % (jt(f.ty), f.name) for f in c.fields)
        self.w(2, "public %s(LedgerModelView model%s) {" % (n, params))
        self.w(3, 'super("%s", model);' % n)
        for f in c.fields: self.w(3, "this.%s = %s;" % (f.name, f.name))
        self.w(2, "}"); self.w(0, "")
        for f in c.fields:
            self.w(2, "public %s get%s() { return %s; }" % (jt(f.ty), cap(f.name), f.name))
        self.w(0, "")
        terms = ['"%s"' % n]
        for f in c.fields:
            terms.append('(%s ? "1" : "0")' % f.name if f.ty == "bool" else "String.valueOf(%s)" % f.name)
        self.w(2, "public String describe() { return %s; }" % ' + "|" + '.join(terms))
        self.w(1, "}"); self.w(0, "")

    def gen_command(self, c):
        n = c.name
        self.w(1, "public static final class %s extends LedgerCommand {" % n)
        for f in c.fields: self.w(2, "private %s %s = %s;" % (jt(f.ty), f.name, self.default(f.ty)))
        params = "".join(", %s %s" % (jt(f.ty), f.name) for f in c.fields)
        self.w(2, "private %s() { super(0, \"%s\"); }" % (n, n)); self.w(0, "")
        self.w(2, "public %s(long modelId%s) {" % (n, params))
        self.w(3, 'super(modelId, "%s");' % n)
        for f in c.fields: self.w(3, "this.%s = %s;" % (f.name, f.name))
        self.w(2, "}"); self.w(0, "")
        for f in c.fields:
            self.w(2, "public %s get%s() { return %s; }" % (jt(f.ty), cap(f.name), f.name))
        self.w(0, "")
        self.w(2, "public String serialize() {")
        self.w(3, "return headerJson()%s + \"}\";" % ((" + " + self.json_concat(c)) if c.fields else ""))
        self.w(2, "}"); self.w(0, "")
        self.w(2, "static %s fromJson(Map<String, Object> d) {" % n)
        self.w(3, "%s c = new %s();" % (n, n))
        for f in c.fields: self.w(3, 'c.%s = %s;' % (f.name, self.deser(f.ty, 'Lrl.req(d, "%s")' % f.name)))
        self.w(3, "return c;"); self.w(2, "}"); self.w(0, "")
        self.w(2, "void header(long m, long t, long s) { setHeader(m, t, s); }"); self.w(0, "")
        self.w(2, "@Override protected boolean run(LedgerModel m, long ts, long seq) { return execute((ChessModelType) m, ts, seq); }".replace("ChessModelType", self.model.name))
        self.w(0, "")
        m = c.method("execute")
        self.w(2, "boolean execute(%s) {" % ", ".join("%s %s" % (jt(pt), mangle(pn)) for pt, pn in m.params))
        self.block(m.body, 3)
        self.w(2, "}")
        self.w(1, "}"); self.w(0, "")

    def gen_model(self, c):
        n = c.name
        consts = [m for m in c.methods if m.const and not m.static]
        self.w(1, "public interface %sView extends LedgerModelView {" % n)
        for m in consts:
            self.w(2, "%s %s(%s);" % (jt(m.ret), mangle(m.name), ", ".join("%s %s" % (jt(pt), mangle(pn)) for pt, pn in m.params)))
        self.w(1, "}"); self.w(0, "")
        self.w(1, "public static final class %s extends LedgerModel {" % n)
        self.field_decls(c, 2)
        self.w(2, "private final ViewImpl viewImpl = new ViewImpl();"); self.w(0, "")
        self.w(2, "private final class ViewImpl implements %sView {" % n)
        self.w(3, "public long getModelId() { return %s.this.getModelId(); }" % n)
        self.w(3, "public long getTimestamp() { return %s.this.getTimestamp(); }" % n)
        self.w(3, "public long getTotalCommandsExecuted() { return %s.this.getTotalCommandsExecuted(); }" % n)
        self.w(3, "public void addListener(LedgerListener l) { %s.this.addListener(l); }" % n)
        self.w(3, "public void removeListener(LedgerListener l) { %s.this.removeListener(l); }" % n)
        for m in consts:
            ps = ", ".join("%s %s" % (jt(pt), mangle(pn)) for pt, pn in m.params)
            args = ", ".join(mangle(pn) for pt, pn in m.params)
            self.w(3, "public %s %s(%s) { return %s.this.%s(%s); }" % (jt(m.ret), mangle(m.name), ps, n, mangle(m.name), args))
        self.w(2, "}"); self.w(0, "")
        self.w(2, "public %sView view() { return viewImpl; }" % n); self.w(0, "")
        self.w(2, "public String serialize() {")
        self.w(3, "return ledgerJsonPrefix()%s + \"}\";" % ((" + " + self.json_concat(c)) if c.fields else "")); self.w(2, "}"); self.w(0, "")
        self.w(2, "static %s create(long modelId, long now) {" % n)
        self.w(3, "%s m = new %s();" % (n, n)); self.w(3, "m.restoreLedger(modelId, now, 0);"); self.w(3, "m.initialSetup(now);"); self.w(3, "return m;"); self.w(2, "}"); self.w(0, "")
        self.w(2, "static %s fromState(Map<String, Object> d) {" % n)
        self.w(3, "%s c = new %s();" % (n, n))
        self.w(3, 'c.restoreLedger(Lrl.toLong(Lrl.req(d, "m_modelID")), Lrl.toLong(Lrl.req(d, "m_timestamp")), Lrl.toLong(Lrl.req(d, "m_totalCommandsExecuted")));')
        for f in c.fields: self.w(3, 'c.%s = %s;' % (f.name, self.deser(f.ty, 'Lrl.req(d, "%s")' % f.name)))
        self.w(3, "return c;"); self.w(2, "}"); self.w(0, "")
        for m in c.methods: self.method(m, 2)
        self.w(1, "}"); self.w(0, "")

    def generate(self):
        pkg = self.mod.name
        self.model = [c for c in self.mod.classes if c.kind == "model"][0]
        cmds = [c for c in self.mod.classes if c.kind == "command"]
        self.w(0, "// GENERATED by generator/lrlgen.py from %s -- do not edit." % self.src)
        self.w(0, "package %s;" % pkg); self.w(0, "")
        self.w(0, "import ledger.*;"); self.w(0, "import java.util.ArrayList;"); self.w(0, "import java.util.Arrays;"); self.w(0, "import java.util.Map;"); self.w(0, "")
        self.w(0, "@SuppressWarnings({\"unchecked\", \"unused\"})")
        self.w(0, "public final class %s {" % self.cname)
        self.w(1, "private %s() {}" % self.cname); self.w(0, "")
        for k in self.mod.consts:
            self.w(1, "public static final %s %s = %s;" % (jt(k.ty), k.name, self.e(k.expr)))
        self.w(0, "")
        for c in self.mod.classes:
            {"class": self.gen_class, "notification": self.gen_notification, "command": self.gen_command, "model": self.gen_model}[c.kind](c)
        # registry
        m = self.model
        self.w(1, "public static final class GameImpl implements Game {")
        self.w(2, "public LedgerModel createModel(long modelId, long now) {")
        self.w(3, "return %s.create(modelId, now);" % m.name); self.w(2, "}"); self.w(0, "")
        self.w(2, "public LedgerModel loadModel(Map<String, Object> state) { return %s.fromState(state); }" % m.name); self.w(0, "")
        self.w(2, "public LedgerCommand createCommand(Map<String, Object> d) {")
        self.w(3, "try {")
        self.w(4, 'String cid = Lrl.toStr(Lrl.req(d, "m_commandID"));')
        self.w(4, "LedgerCommand c;")
        first = True
        for c in cmds:
            self.w(4, "%sif (cid.equals(\"%s\")) { c = %s.fromJson(d); ((%s) c).header(0, 0, 0); }" % ("" if first else "else ", c.name, c.name, c.name)); first = False
        self.w(4, "else return null;")
        self.w(4, 'long modelId = Lrl.toLong(Lrl.req(d, "m_modelID")), ts = Lrl.toLong(Lrl.req(d, "m_timestamp")), seq = Lrl.toLong(Lrl.req(d, "m_sequenceNumber"));')
        self.w(4, 'if (modelId < 0 || modelId > 4294967295L || ts < 0 || seq < -1) throw new JsonError("bad command header");')
        for c in cmds:
            self.w(4, "if (c instanceof %s) ((%s) c).header(modelId, ts, seq);" % (c.name, c.name))
        self.w(4, "return c;")
        self.w(3, "} catch (JsonError e) { throw new JsonError(\"command body invalid: \" + e.getMessage()); }")
        self.w(2, "}"); self.w(0, "")
        self.w(2, "public boolean isCheat(String id) { return %s; }" % (" || ".join('id.equals("%s")' % c.name for c in cmds if c.cheat) or "false"))
        self.w(1, "}")
        self.w(0, "}")
        return {"%s/%s.java" % (pkg, self.cname): "\n".join(self.out) + "\n"}

def emit(mod, src):
    return JavaEmitter(mod, src).generate()
