# Ledger

A framework for deterministic game logic in which **state only changes through commands**. Every command is
validated (model id, timestamp, sequence number), executed by the ledger manager, and can be logged, sent to a
server and replayed there to reproduce the exact same state on any machine.

* Models expose a read-only (const) API to clients and visuals; their mutators are reachable only from commands.
* Each command consumes a sequence number, so a client's log can be verified and replayed by an authoritative server.
* Canonical JSON state plus a hash makes client and server comparable byte for byte.
* Determinism across compilers, standard libraries and CPU architectures: no floating point in model code
  (`det::Fixed`, Q32.32 fixed point), no implementation-defined random distributions (`det::Random`), and
  integer division semantics fixed in the rules language.

## Layout

```
cpp/                    C++ framework
  include/ledger/         LedgerModel, LedgerCommand, LedgerManager, LedgerNotification(Listener),
                          LedgerJson (cpp2json glue), DeterministicFixed / DeterministicExpression / DeterministicRandom,
                          MiniHttp (small HTTP server/client used by the samples),
                          LedgerPlayerModel (player state with its logic/data versions), LedgerCommandRegistry
  src/                    their implementation, plus the game binary the server builds for each version:
                          main.cpp, SelectDataAndVersionCommand.h (common to all games), LineSocket (unix socket)
  lrl/                    runtime for C++ code generated from LRL (lrl_runtime.h, lrl_sync.h: server session, server, client)
java/src/               Java port of the ledger (ledger/) and sync/server/HTTP layer (sync/)
python/                 Python port of the ledger, sync/server and HTTP layer
generator/              LRL (Ledger Rules Language) -> C++ / Java / Python code generator; see generator/README.md
externals/cpp2json      JSON serialisation for the C++ framework (git submodule)
chess/                  the live chess game: logic/<version>/ (player.h, chess.h) and data/<id>/ (chessData.h)
server/                 Python game server (SQLite + Redis, Docker): builds one binary per logic x data version,
                        verifies client syncs, matchmaking and move relay; see server/README.md
sample/
  sandbox/                hand-written C++ game model + commands, sync server and console client, stress/exploit tests,
                          compile-time access tests, fixed-point and random-number determinism tests (FINDINGS.md)
  chess/                  chess.lrl: one rules file generated into C++, Java and Python, with servers, clients and a
                          cross-language conformance suite
```

## Getting started

```
git clone --recurse-submodules <repo>        # or, in an existing clone: git submodule update --init

cd sample/sandbox && make test                # C++ framework: stress, exploit, compile-fail, golden-state,
                                              # det::Fixed and det::Random checks against independent Python references
make demo                                     # server + clients over HTTP, including a tampered client

cd sample/chess && scripts/test_all.sh        # LRL: generate, build and test C++/Java/Python, conformance, 3x3 client/server matrix

docker compose up --build                     # the game server for chess/ with Redis, on port 8080
```

Requirements: a C++17 compiler (clang++ or g++), python3 >= 3.9, and for the Java parts a JDK 17. The server needs Docker,
or python3 with `redis` and a Redis server.

## Writing a C++ game directly on the framework

```cpp
class MyModel : public LedgerModel {
public:
    int64_t GetCoins() const { return m_coins; }            // const API: what clients/visuals see
    LEDGER_JSON_METHODS()
private:
    friend class AddCoinsCommand;                           // or public mutators + clients holding shared_ptr<const MyModel>
    void AddCoins(int64_t n) { m_coins += n; }
    CPP2JSON_BASES(LedgerModel)
    CPP2JSON_FIELDS(m_coins)
    int64_t m_coins = 0;
};

class AddCoinsCommand : public LedgerCommand {
public:
    AddCoinsCommand() : LedgerCommand(0, "AddCoins") {}
    AddCoinsCommand(uint32_t modelID, int64_t n) : LedgerCommand(modelID, "AddCoins"), m_amount(n) {}
    LEDGER_JSON_METHODS()
private:
    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequence) override {
        auto* m = dynamic_cast<MyModel*>(model.get());
        if (!m || m_amount <= 0) return false;              // failed commands must not change the model
        m->AddCoins(m_amount);
        return true;
    }
    CPP2JSON_BASES(LedgerCommand)
    CPP2JSON_FIELDS(m_amount)
    int64_t m_amount = 0;
};

// LedgerManager manager; manager.InitializeWithModel(model);
// manager.IssueCommandEx(std::make_shared<AddCoinsCommand>(id, 5), timestamp);  // the only way to change state
// command->ToJson() is what gets logged/sent; ledger::LoadStrict(json, cmd) reads it back on the server.
```

`sample/sandbox` is the complete version of this (registry of commands, batching, server-side replay and
verification). To write the rules once for several languages, use LRL instead (`generator/README.md`, `sample/chess`).
