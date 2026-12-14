# Chess sample: one rules file, three generated games

`chess.lrl` is the **single source of truth** for the game (chess with clocks). `generator/lrlgen.py` (repository root) translates it
into **C++**, **Java** and **Python**. Each language runs it on its own port of the ledger framework, with a server and a console client.

```
chess.lrl                  hand-written game rules, model, commands, notifications (the only game code)
build/{cpp,java,python}/   GENERATED output (chess_gen.h, chess/Chess.java, chess_gen.py) - never edit
cpp/                       C++ server / client / rules test mains (use cpp/lrl/lrl_sync.h + the C++ framework)
java/app/                  Java server / client / rules test mains (use java/src/{ledger,sync})
python/                    Python server / client mains (use python/)
tests/                     rules_spec.json (shared scenarios), per-language rules tests, conformance.py, const probes
scripts/                   build_all.sh, run_*.sh, test_all.sh
```

Framework code lives in the repository root: `cpp/` (C++ ledger, built on the `externals/cpp2json` submodule), `java/`, `python/`,
and the LRL language and generator documentation is in `generator/README.md`.

## Quick start
```
scripts/build_all.sh            # generate + build all three (needs python3 >= 3.9, a JDK 17 with javac, clang++/g++)
scripts/test_all.sh             # everything: checker, rules, const probes, servers, conformance, 9 client/server pairs
scripts/run_cpp_server.sh       # :8080     (CPP_PORT)      scripts/run_cpp_game.sh    [options]
scripts/run_java_server.sh      # :8081     (JAVA_PORT)     scripts/run_java_game.sh   [options]
scripts/run_python_server.sh    # :8082     (PY_PORT)       scripts/run_python_game.sh [options]
```
JDK: `JAVA_HOME` is auto-detected (`brew install openjdk@17` on macOS). Only the JDK, Python and a C++ compiler are needed —
no third-party packages (Java uses `com.sun.net.httpserver`, Python the stdlib, C++ the cpp2json submodule: `git submodule update --init`).

Game client options: `--port --model N --moves 60 --batch 5 --seed 1 --scenario random|foolsmate|timeout --shuffle --dup --tamper --verbose`.
The client plays local-first (commands run on its own ledger), sends batches, and checks the server state hash; `--shuffle`
reorders a batch, `--dup` resends a command, `--tamper` sends a bogus hash (forces a resync). Exit code 0 iff final hashes match.

## Chess + time
Square = rank*8+file, move = `from + 64*to + 4096*promo`. Commands: `MoveCommand`, `ResignCommand`, `TickCommand`, `NewGameCommand`,
and the server-rejected `SetupPositionCommand` (cheat). All times come from command timestamps (ms): the delta since the previous command
is charged to the side to move, increments are added after a move, total elapsed = last timestamp - game start, per-move times are kept.
A move or tick arriving after the mover's clock ran out ends the game on time (draw if the opponent cannot mate). Also: checkmate,
stalemate, insufficient material, 50-move, threefold repetition, resignation. Failed commands never change the position.

## Wire protocol (identical in all three servers)
`POST /new {modelId,timestamp}`, `GET /state?model=N`, `POST /sync {modelId,commands[],clientSeq,clientHash}` -> per-command status
(`executed|failed|duplicate|buffered|conflict|invalid:..|rejected:..`), server seq/hash and `inSync`. State hash = FNV-1a-64 of the
canonical model JSON, which is byte-identical across languages (checked by `conformance.py`). Server behaviour: strict JSON/type/range
validation, reorder buffer (256), duplicate/conflict detection, cheat commands refused (`--allow-cheats`), timestamp ceiling 1e13,
batch cap 1000, body cap 1 MiB, per-session locking.

## Verification (`scripts/test_all.sh`)
* 27 checker cases (const violations etc., `generator/tests/checker_tests.py`), generator determinism check
* `rules_spec.json`: 6 perft positions (to depth 3-4, known node counts) + 29 hand-reviewed scenarios (mate, stalemate, castling, e.p., promotion,
  50-move, threefold, clock accounting, flag fall, tick, resign, rejected timestamps/model ids/sequences...) run in C++, Java and Python
* 272 black-box conformance checks against every server + byte-identical `/state` across languages
* 3x3 matrix: each language client against each language server (shuffled + duplicated batches)

Adding a game: write `<name>.lrl`, point `generator/lrlgen.py` at it (copy this folder's layout); the runtimes only depend on the generated registry (`Game`).
Known limits: `int` overflow is not wrapped identically (rules must stay in range), `list<bool>` is unsupported in C++, nested lists are not supported.

Writing rules and maintaining the generator: see `generator/README.md`.
