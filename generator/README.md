# LRL generator

LRL (Ledger Rules Language) is a small, statically checked language for game rules. A game is written once in LRL
and `build_models.sh` translates it into **C++**, **Java** and **Python** code built on the ledger framework of each
language (`ledger/cpp`, `ledger/java`, `ledger/python`). Any of the three can be the game client's or the server's
(the server runs the language of `LEDGER_RUNTIME`), and they give byte-identical states. `game_chess/` is the sample.

```
./build_models.sh --pathToGameLogic game_chess --cpp       # or --java, --python, --all (several at once are fine)
./build_models.sh --pathToGameLogic game_chess             # no language: only check every logic x data version
python3 generator/tests/checker_tests.py                   # checker tests
```

## A game's folders
```
<game>/logic/<version>/*.lrl     the rules: models, commands, classes (one folder per logic version, e.g. 1.0.0)
<game>/data/<id>/*.lrl           the data: one `data` declaration with the values the rules read (e.g. 2026_12_28)
<game>/server/<version>/*.lrl    the server's rules for that logic version: the `referee` of multiplayer sessions
<game>/generated/<language>/{logic,data,server}/...     written by build_models.sh (do not edit; commit it)
```
Every logic version is checked with every data version (a player may be on any pair). The output files have fixed
names, so the framework finds them for any game: C++ `logic/<v>/game_logic.h`, `data/<id>/game_data.h`,
`server/<v>/game_server.h`; Python `game_logic.py`, `game_data.py`, `game_server.py`; Java `<module>/GameLogic.java`,
`<module>/<Data>.java`, `<module>/<Referee>.java` and `ledger_generated/LogicEntry.java` / `ServerEntry.java`.

## Inheritance generated per target
| LRL | C++ | Java | Python |
|---|---|---|---|
| `player model` | `: LedgerPlayerModel` (const methods public, mutators private + `friend` commands) | `extends LedgerPlayerModel`, clients get a read-only `<Name>View` | `LedgerPlayerModel` + read-only view |
| `session model` | `: LedgerModel` | `extends LedgerModel` | `LedgerModel` |
| `command` | `: LedgerCommand` | `extends LedgerCommand` | `LedgerCommand` |
| `session command` | `: LedgerSessionCommand` (has the seat) | `extends LedgerSessionCommand` | `LedgerSessionCommand` |
| `notification` | `: LedgerNotification` | `extends LedgerNotification` | `LedgerNotification` |
| `data` | value class, `data()` | class, `current()` | class, `data()` |
| `referee` | `: LedgerReferee` | `implements ledger.Referee` | `Referee` |

Const is enforced by the compiler in C++ (clients hold `shared_ptr<const ...>`), by the view interface in Java and by
a view proxy in Python.

# Writing rules in LRL

Every file is `module <name>;` followed by constants and declarations; all files of a logic, data and server
folder form one unit. `game_chess/` is the worked example; copy its structure. Comments are `//` and `/* */`.
Statements end in `;`, blocks use `{}`. `./build_models.sh --pathToGameLogic <game>` checks everything (prints the
first error with its file and line).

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
notification MoveMade { int move; }        // fields only, no methods; created by a model with notify(...)
player model ChessPlayer { ... }           // exactly ONE: the player's state, what a sync verifies
session model ChessMatch { ... }           // at most one: the state players share in a multiplayer session
command BuyItem { int item = 0; bool execute(ChessPlayer player, long timestamp, long sequence) { ... } }
session command ChessMove { int targetIndex = 0; bool execute(ChessMatch match, int seat, long timestamp, long sequence) { ... } }
cheat command GiveCoins { ... }            // like command, but servers refuse it unless started with --allow-cheats

// in <game>/data/<id>/:
data ChessData { bool CastleAllowed = true; int PointsForWin = 3; }   // literal values only; read with data().PointsForWin

// in <game>/server/<version>/:
referee ChessReferee {                     // const methods only, no fields: the server's rules for a session
    const int seats() { return 2; }                         // players per session (matchmaking groups this many)
    const bool canAct(ChessMatch match, int seat) { ... }   // may this seat post an action now?
    const string result(ChessMatch match) { ... }           // "ongoing", or how the session ended (any other text)
}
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
* Methods have typed parameters and a return type or `void`. Name clash with the reserved `copy serialize describe toJson fromJson view data` is an error.
* Models: their **non-const methods are the only way state changes**; they are reachable only from commands. Const methods are the read-only API that
  clients and UIs see. Inside non-const methods `notify(new MoveMade(...))` publishes an event (arguments in field order).
* `player model`: must define `void initialSetup()` (a new player). With a session model it must also define
  `bool sessionChanged(<Session> session, int seat)`, called after every action applied to one of the player's
  sessions: update the player (points...) and return false to end the session for it. Optional
  `void sessionJoined(<Session> session, int seat)` runs when the player joins one. The session is read-only there.
* `session model`: must define `void initialSetup(int seats)`. The framework keeps the player's sessions in the player model and
  handles joining and applying actions (`JoinSession`, `ApplySessionAction`, see `server/README.md`); the server keeps its own copy.
* `command`: fields are the payload (serialized on the wire); the only method is `bool execute(<PlayerModel> player, long timestamp, long sequence)`.
  `session command`: `bool execute(<SessionModel> session, int seat, long timestamp, long sequence)`, where `seat` is who acts.
  Return `true` on success. Returning `false` = "failed": it still consumes a sequence number, so it must not have changed the model.
  Time must only be derived from `timestamp` (never a wall clock); there is no randomness - add a deterministic one to the model if needed.
* `data`: fields with literal values (primitives or lists of them), no methods. Anything may read `data().Field`; nothing may change it.
  Each data folder gives the values of one data version; a player selects its data and logic with `SelectDataAndVersion`.
* `referee`: only the server builds it, so a player cannot change it. Its methods are const and get the session read-only.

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
1. Add a new logic (or data) version folder; never change a published one (players are replayed with it).
2. `./build_models.sh --pathToGameLogic <game> --all` (a rules error stops here with the file and line).
3. `server/tests/run_tests.sh` (the C++, Java and Python builds must give the same bytes: `test_runtimes.py`).
Never edit `generated/`. Changing field names/order of a model or command changes the wire format and state for
every language at once (by design). JSON loading is strict: a field the rules do not know rejects the JSON.


# Maintaining the parser and generator

## Pipeline and files
```
source text --lex()--> tokens --Parser--> AST (N nodes, ClassDecl/Method/Field/ConstDecl, Module)
            --Checker--> same AST, annotated --emit_python/java/cpp--> files     (generator/build_models.py drives it)
```
* `lrl_front.py`: `TOKEN_RE` + `KEYWORDS` (lexer), `Parser` (recursive descent, C precedence in `LEVELS`), `Checker`, and the shared
  analyses (`walk_nodes`, `mutated_fixpoint`). `parse_files` places declarations by folder (logic, data, server); `check_unit` checks one
  logic + data + server unit. Errors are `LrlError` with the file and line.
* `emit_common.py`: shared helpers (the JSON keys of every declaration). `emit_<lang>.py`: one class each with `e()` (expressions), `stmt()`
  (statements), `gen_class/gen_notification/gen_command/gen_model`, and `emit(mod, src)` that returns the logic, data and server files.
* Runtime support the emitted code calls: `ledger/python/lrl_support.py` (`idiv imod ix json_str to_int ... req only_keys`),
  `ledger/java/src/ledger/Lrl.java`, `ledger/cpp/include/ledger/LrlRuntime.h`. The framework classes the generated code extends
  (`LedgerGame`, `LedgerPlayerModel`, `LedgerSessionCommand`, `LedgerReferee`, the built-in commands) are in each language's `ledger/`.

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
* All three: canonical JSON must be byte-identical (field order = declaration order, same string escaping, no whitespace). `server/tests/test_runtimes.py` compares the workers of every language; do not "pretty print".

## Verifying a generator change
1. `python3 generator/tests/checker_tests.py` (checker) -> 2. `./build_models.sh --pathToGameLogic game_chess --all` and
`--pathToGameLogic server/tests/game_tally --all` -> 3. `python3 server/tests/test_runtimes.py` (every language compiles and gives the same
bytes) -> 4. `server/tests/run_tests.sh` (the server with all of it).
Debug tip: generated code is readable and committed; `git diff game_chess/generated` shows what your change did. If only one language fails a shared scenario, the bug is in that emitter or its runtime helper; if all three fail, it is in the rules or the checker.
Stay conservative: every new feature must be implemented and tested in all three emitters in the same change, otherwise the "single source of truth" guarantee is lost.
