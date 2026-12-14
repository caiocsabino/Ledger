# LRL generator

LRL (Ledger Rules Language) is a small, statically checked language for game rules: model, commands and notifications are
written once and `lrlgen.py` translates them into **C++**, **Java** and **Python** code built on the ledger framework of each
language (`cpp/`, `java/`, `python/` in the repository root). `sample/chess/` is the worked example.

```
lrlgen.py rules.lrl [--python OUT.py] [--java OUTDIR] [--cpp OUT.h]
python3 lrl_front.py rules.lrl          # parse + check only
python3 tests/checker_tests.py          # checker negative tests
```

## The rules language (LRL)
Small, statically checked, designed to translate 1:1: `int`/`long`/`bool`/`string`, `list<T>`, classes, `const` methods,
`model`, `command`, `notification`, `cheat command`. Integer `/` and `%` truncate toward zero in all targets. The checker rejects
what would behave differently per language: const methods that modify state or call mutators, returning internal references
(`return` a local, `new`, or `.copy()`), aliasing by assignment (`Box q = b;` needs `.copy()`), reading other classes' private fields, etc.

Inheritance generated per target:

| LRL | C++ | Java | Python |
|---|---|---|---|
| `model` | `: LedgerModel` (const methods public, mutators private + `friend` commands) | `extends ledger.LedgerModel`, clients get a generated read-only `ChessModelView` | `LedgerModel` + generated read-only view proxy |
| `command` | `: LedgerCommand` | `extends LedgerCommand` | `LedgerCommand` |
| `notification` | `: LedgerNotification` | `extends LedgerNotification` | `LedgerNotification` |

Const is enforced by the compiler in C++ (clients hold `shared_ptr<const ChessModel>`), by the view interface in Java and by a view
proxy in Python (`sample/chess/tests/const_probe/` proves a mutator cannot be reached from a client in each language).

# Writing rules in LRL

A rules file is `module <name>;` followed by constants and declarations. `sample/chess/chess.lrl` is the worked example; copy its structure.
Comments are `//` and `/* */`. Statements end in `;`, blocks use `{}`. Run `python3 generator/lrl_front.py path/to/x.lrl` to only parse + check (prints `ok` or the first error with its line).

## Types
| LRL | C++ | Java | Python |
|---|---|---|---|
| `int` (32 bit) | `int32_t` | `int` | `int` |
| `long` (64 bit, literals `5L`) | `int64_t` | `long` | `int` |
| `bool` | `bool` | `boolean` | `bool` |
| `string` (immutable, ASCII recommended) | `std::string` | `String` | `str` |
| `list<T>`, T = `int long bool string` or a `class` (no nested lists) | `std::vector<T>` | `ArrayList<T>` | `list` |
| `class` | value class | static nested class | class |

No `null`, floats, maps, generics, inheritance, exceptions or overloading. `int` widens to `long` implicitly; everything else must match exactly
(use `toInt(x)` / `toLong(x)`). Integer `/` and `%` truncate toward zero everywhere (division by zero throws). Keep values inside the type's range (overflow is undefined).

## Top level
```
module chess;
const int WHITE = 1;                       // constants: any expression of earlier constants/literals; lists allowed
const list<int> DIRS = [8, -8, 1, -1];     // list literals must be non-empty; use new list<int>() for empty

class Position { ... }                     // plain data + logic, usable as a field type / list element
notification MoveMade { int move; long spentMs; }   // fields only, no methods; created by the model with notify(...)
model ChessModel { ... }                   // exactly ONE per file: the ledger state
command MoveCommand { int move; bool execute(ChessModel model, long timestamp, long sequence) { ... } }
cheat command SetupPositionCommand { ... } // like command, but servers refuse it unless started with --allow-cheats
```

## Classes and models
```
class Box {
    int v = 0;                              // fields: optional initializer, no const/static, private to the class
    list<int> xs = new list<int>();
    const int get() { return v; }           // const: may not change state or call non-const methods on state
    void set(int x) { v = x; }              // mutator
    static Box make() { return new Box(); } // static: no field access
}
```
* `new Box()` creates a default-initialised object (no constructor arguments). `new list<int>()` is empty, `new list<int>(64, 0)` has 64 copies of `0`
  (element type must be primitive). Lists: `size() add(x) clear() removeLast() copy()`, indexing `xs[i]` (negative/out-of-range index throws).
* Methods have typed parameters and a return type or `void`. Name clash with the reserved `copy serialize describe toJson fromJson` is an error.
* `model`: its **non-const methods are the only way state changes**; they are reachable only from commands. Const methods are the read-only API that
  clients and UIs see. It must define `void initialSetup(long timestamp)`. Inside non-const methods `notify(new MoveMade(...))` publishes an
  event (arguments in field order). `notify` is not allowed in const methods or outside the model.
* `command`: fields are the payload (serialized on the wire); the only method is `bool execute(<Model> model, long timestamp, long sequence)`.
  Return `true` on success. Returning `false` = "failed": it still consumes a sequence number, so it must not have changed the model.
  Time must only be derived from `timestamp` (never a wall clock); there is no randomness - add a deterministic one to the model if needed.

## Statements and expressions
```
int a = 1;  Box b = new Box();  list<int> l = b.getList();   // declaration (reference types need an initializer)
a += 2; a++; xs[i] = 3; b.set(a);                             // assignment (= += -= *= /= %=), ++/-- as statements, calls as statements
if (c) { } else if (d) { } else { }       while (c) { }       for i in 0..n { }     // `for` range is [lo, hi), both int, hi evaluated once
return x;  break;  continue;
cond ? x : y    && || !    == != < <= > >=    + - * / %    & | ^ ~ << >>    "text" + str(n)
```
Builtins: `str(n)`, `len(s)`, `charCode(s, i)`, `substring(s, from, to)`, `abs`, `min`, `max`, `toInt`, `toLong`. Strings are compared with `==`.

## Rules the checker enforces (the "write once, same everywhere" contract)
C++ copies objects, Java/Python share references, so LRL only allows what means the same in all three:
1. **No aliasing:** storing a list/object requires a fresh value: `new`, `.copy()`, a literal or a method's return value. `Box q = b;` is an error; write `Box q = b.copy();`.
2. **No leaking state:** a method may not `return` a field, element of a field, or a parameter. Return a local, a `new` value or `.copy()`.
3. **Reference arguments are passed by reference and must be variables** (`f(pos)`, not `f(new Box())`); a const method may not pass its own state to a callee (`.copy()` first).
4. **Const is deep:** a const method cannot assign fields, call `add/clear/removeLast` on state, or call a non-const method on state. It may copy and mutate the copy.
5. **Privacy:** fields of another class are not readable; add a const accessor.
6. All paths of a non-void method must return; no variable redeclaration; conditions must be `bool`; no comparing lists/objects with `==`.

## Workflow for changing the game
(paths relative to `sample/chess/`, use the same layout for a new game) 1. Edit `chess.lrl`. 2. `scripts/build_all.sh` (a rules error stops here with a line number). 3. Update `tests/make_rules_spec.py` with new scenarios,
run it, **review every printed result by hand** (it computes expectations with the Python build, so a wrong rule would otherwise just be recorded),
commit `rules_spec.json`. 4. `scripts/test_all.sh`. Never edit `build/`.
Changing field names/order of a model or command changes the wire format and state hash for every language at once (by design).


# Maintaining the parser and generator

## Pipeline and files
```
source text --lex()--> tokens --Parser--> AST (N nodes, ClassDecl/Method/Field/ConstDecl, Module)
            --Checker--> same AST, annotated --emit_python/java/cpp--> text      (generator/lrlgen.py drives it)
```
* `lrl_front.py`: `TOKEN_RE` + `KEYWORDS` (lexer), `Parser` (recursive descent, C precedence in `LEVELS`), `Checker`. Errors are `LrlError` with a line number.
* `emit_common.py`: tree walker and shared helpers. `emit_<lang>.py`: one class each with `e()` (expressions), `stmt()` (statements), `gen_class/gen_notification/gen_command/gen_model`, and `generate()` that writes the registry.
* Runtime support the emitted code calls: `python/lrl_support.py` (`idiv imod ix json_str to_int ... req`), `java/src/ledger/Lrl.java`, `cpp/lrl/lrl_runtime.h`.

## AST reference
Expression kinds (`N.kind`): `int long bool str name field index un bin cond new listlit call`. Statement kinds: `var assign expr if while for return break continue`.
Key attributes: `bin(op,l,r)`, `un(op,e)`, `cond(c,a,b)`, `field(obj,name)`, `index(obj,idx)`, `new(nty,args)`, `listlit(elems)`, `call(obj,name,args)`, `var(vty,name,init)`,
`assign(target,op,expr)`, `if(cond,then,els)`, `for(var,lo,hi,body)`. The checker adds: `n.ty` on every expression; `name.res` in `local|param|loopvar|field|const|class`;
on calls `builtin` (`notify copy list.add str len ...`), or `method`, `target_cls`, `implicit` for user methods. Emitters rely on these - never emit from an unchecked tree.

## Recipes
* **New operator / literal:** add it to `TOKEN_RE` (longest operators first) and `Parser.LEVELS` or `parse_primary`; type it in `Checker.expr`/`binary`; handle it in `e()` of **all three** emitters.
* **New keyword:** add to `KEYWORDS` only if it can never be a variable/class/method name. Words like `model`, `command`, `notification`, `cheat` are deliberately *not* keywords (they are ordinary identifiers recognised by position); making them keywords once broke parsing.
* **New builtin function:** add the name to `BUILTIN_FUNCS`, its typing to `Checker.builtin`, and a case in each emitter's `call()`. Prefer a helper in the three runtimes when the semantics aren't a one-liner (division, indexing and substring are examples).
* **New list method:** `LIST_MUTATORS` (if it mutates), `Checker.list_call`, `list.<name>` case in each emitter's `call()`.
* **New type (e.g. `map`):** `parse_type`, `valid_type`, element/serialization/deserialization in all emitters (`ser`/`deser`/`copy_expr`/`jt`/`ct`), plus a canonical JSON form identical in all languages. This is the most expensive change; avoid unless needed.
* **New check:** add to `Checker`, then add a negative case to `generator/tests/checker_tests.py` (and a positive one if it could over-reject).
* **New wire/state field:** only through the game's `.lrl` file; the emitters derive serialization from fields in declaration order.

## Per-language emitter notes (things that already bit once)
* **Python:** `/ %` -> `idiv/imod`; list index -> `ix()` (rejects negatives); names that collide with Python keywords/builtins are suffixed `_` (`RESERVED`); fields are `self._name`.
* **Java:** lists are `ArrayList<Boxed>`, so reads are wrapped in an unboxing cast (`(int)xs.get(i)`) to keep `==` numeric; string `==` becomes `.equals`; `for` evaluates its upper bound once (`hiN`); everything lives in nested classes of one outer class so private access matches LRL's rule; the model's `ViewImpl` exposes only const methods.
* **C++:** value semantics; fields are `m_name`; mutators are private with `friend` commands; parameter passing is decided by `mutated_fixpoint()` (a parameter is `T&` only if the callee, transitively, may modify it, otherwise `const T&`) - if you add a construct that can modify a parameter, teach this analysis about it; indexing uses `.at()`; `LedgerNotification` has no `describe()`, so events are described via `Game::describe(id, n)`; integer `/ %` use `lrl::idiv/imod`.
* All three: canonical JSON must be byte-identical (field order = declaration order, same string escaping, no whitespace). `conformance.py` compares `/state` across servers; do not "pretty print".

## Verifying a generator change
1. `python3 generator/tests/checker_tests.py` (checker) -> 2. `sample/chess/scripts/build_all.sh` (all three must still compile) -> 3. `sample/chess/scripts/test_all.sh` (rules spec in every language, byte-identical state, 3x3 client/server matrix, determinism of generation).
Debug tip: generated code is readable; diff `sample/chess/build/*` before/after your change (`git diff --no-index` on two copies). If only one language fails a shared scenario, the bug is in that emitter or its runtime helper; if all three fail, it is in the rules or the checker.
Stay conservative: every new feature must be implemented and tested in all three emitters in the same change, otherwise the "single source of truth" guarantee is lost.
