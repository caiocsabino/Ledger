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
ledger/                 the ledger framework, in three languages that behave the same byte for byte
  cpp/include/ledger/     LedgerModel, LedgerCommand, LedgerManager, notifications, LedgerJson (cpp2json glue),
                          DeterministicFixed / Expression / Random, LedgerPlayerModel (versions + multiplayer sessions),
                          LedgerGame (what a generated game implements, the built-in commands SelectDataAndVersion,
                          JoinSession, ApplySessionAction, the referee), LrlRuntime (helpers of generated code)
  cpp/src/                their implementation and main.cpp: the C++ worker the server builds per game version
  java/src/ledger/        the Java port, with Worker.java (the same worker protocol)
  python/                 the Python port, with worker.py (the same worker protocol)
generator/              LRL (Ledger Rules Language) -> C++ / Java / Python; see generator/README.md
build_models.sh         ./build_models.sh --pathToGameLogic <game> --cpp|--java|--python|--all
game_chess/             a sample game in LRL: logic/<version>/, data/<id>/, server/<version>/ (its referee), and
                        generated/<language>/ (what build_models.sh writes)
server/                 Python game server (SQLite + Redis, Docker) for any LRL game: builds a worker per logic x data
                        version (in C++, Java or Python), verifies syncs, matchmaking and multiplayer sessions;
                        see server/README.md. Its tests also run it on tests/game_tally (a 3-player game)
externals/cpp2json      JSON serialisation for the C++ framework (git submodule)
```

## Getting started

```
git clone --recurse-submodules <repo>        # or, in an existing clone: git submodule update --init

./build_models.sh --pathToGameLogic game_chess --all       # the game's LRL rules -> C++, Java and Python
docker compose up --build                                  # the game server for game_chess with Redis, on port 8080
server/tests/run_tests.sh                                  # all tests (Docker)
```

Requirements: a C++17 compiler (clang++ or g++), python3 >= 3.9, and for the Java parts a JDK 17+. The server needs
Docker, or python3 with `redis` and a Redis server.

## A game

A game is only rules in LRL (`generator/README.md`): a `player model` (the state a player syncs), its commands, a
`data` declaration per data version, and for multiplayer a `session model` (the state the players of a session
share), its `session command`s and the server's `referee` (seats, who may act, the result). `build_models.sh`
translates it into every language; the game client embeds one, the server another, and both give the same states.
The server (`server/`) is the same for every game: it never has game code.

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

To write the rules once for several languages (and for the server), use LRL instead (`generator/README.md`, `game_chess/`).
