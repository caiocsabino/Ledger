"""Helpers shared by the emitters."""
from lrl_front import is_list, elem, is_prim, is_ref

def cap(name):
    return name[0].upper() + name[1:]

def default_value_kind(t):
    return {"int": "0", "long": "0", "bool": "false", "string": '""'}.get(t)

def walk_exprs(node, fn):
    """Calls fn on every expression node reachable from a statement list / expression."""
    if isinstance(node, list):
        for x in node: walk_exprs(x, fn)
        return
    if node is None or not hasattr(node, "kind"):
        return
    fn(node)
    for k, v in node.__dict__.items():
        if k in ("ty", "kind", "line", "method", "target_cls"):
            continue
        if isinstance(v, list):
            for x in v:
                if hasattr(x, "kind"): walk_exprs(x, fn)
        elif hasattr(v, "kind"):
            walk_exprs(v, fn)

def mutated_params(method):
    """Names of reference-typed params that the body may modify (conservative)."""
    names = {n for t, n in method.params if is_ref(t)}
    out = set()
    def root(e):
        while e is not None and e.kind in ("index", "field"):
            e = e.obj
        if e is not None and e.kind == "call": return None
        return e.name if e is not None and e.kind == "name" else None
    def visit(n):
        if n.kind == "assign":
            r = root(n.target)
            if r in names: out.add(r)
        if n.kind == "call":
            if getattr(n, "builtin", "") in ("list.add", "list.clear", "list.removeLast"):
                r = root(n.obj)
                if r in names: out.add(r)
            # passed on to another method: assume it may be modified there
            for a in n.args:
                if a.kind == "name" and a.name in names: out.add(a.name)
            m = getattr(n, "method", None)
            if m is not None and not m.const and n.obj is not None:
                r = root(n.obj)
                if r in names: out.add(r)
    walk_exprs(method.body, visit)
    return out
