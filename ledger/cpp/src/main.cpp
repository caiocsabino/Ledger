// Game worker. One is compiled for every game logic version + data version pair, from the code generated from the
// game's LRL rules (build_models.sh --cpp):
//     <game>/generated/cpp/logic/<version>/game_logic.h     the rules
//     <game>/generated/cpp/data/<id>/game_data.h            the data
//     <game>/generated/cpp/server/<version>/game_server.h   the referee (server only)
// (the build puts them in the include path as logic/, data/ and server/, and defines LOGIC_VERSION and DATA_VERSION).
// It knows nothing about the game: it only uses the LedgerGame and LedgerReferee interfaces (ledger/LedgerGame.h).
// The Java (ledger/java/src/ledger/Worker.java) and Python (ledger/python/worker.py) workers do exactly the same.
//
//   --dumpData                                     print the data defaults as JSON (how the data JSONs are made)
//   --info                                         print {"logicVersion","dataVersion","sessions","seats"}
//   --dataVersion ID [--dataDir DIR]               load DIR/ID.json (default DIR: data)
//     --newPlayerId ID [--outDir DIR]              write a new player model to DIR/ID.json
//     --playerModel FILE --commandsToApply FILE    apply the commands in order and write the player model
//         [--output FILE] [--maxTimestamp T]       to FILE (default result.json); prints a status line
//     --socket PATH                                serve requests on a unix socket, one JSON line each:
//         {"newPlayerId": 7}
//         {"playerModel": "<json text>", "commands": [...], "maxTimestamp": 123}
//         {"session": "<json text>" or "" for a new one, "sessionId": 3, "seat": 0, "action": {...}}
//         {"info": true}
//
// Simulation stops after a SelectDataAndVersion command: the reply's "switchTo" tells the server which worker
// continues with the remaining commands.
//
// A "session" request applies one action to the server's copy of a multiplayer session: it must be allowed by the
// referee (CanAct) and execute. The reply has "executed" (and "reason" when it did not: "finished", "not_allowed",
// "illegal"), the session JSON after it, the referee's result and the action as it is stored ("action").

#include "server/game_server.h"
#include "ledger/LedgerGame.h"
#include "LineSocket.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <sstream>
#include <vector>

#if !defined(LOGIC_VERSION) || !defined(DATA_VERSION)
#error "build with -DLOGIC_VERSION=\"...\" -DDATA_VERSION=\"...\""
#endif

using ledger::Json;

static const LedgerGame& game() { return ledger_generated::Game(); }

static bool readFile(const std::string& path, std::string& out)
{
    std::ifstream file(path, std::ios::binary);
    if (!file) return false;
    std::stringstream buffer;
    buffer << file.rdbuf();
    out = buffer.str();
    return true;
}

static bool writeFile(const std::string& path, const std::string& text)
{
    std::ofstream file(path, std::ios::binary);
    file << text;
    return static_cast<bool>(file);
}

// what a player request produces: the reply sent back as JSON
struct Result
{
    bool ok = true;
    std::string error;
    uint32_t applied = 0;
    std::vector<bool> executed;  // per applied command: did it execute (false: it failed and changed nothing)
    Json switchTo;               // {"data": ..., "version": ...} when a SelectDataAndVersion stopped the simulation
    std::string playerModel;     // the player model JSON, exactly as serialized

    Json toJson(bool withPlayerModel) const
    {
        Json::Object reply;
        reply.emplace_back("ok", ledger::Bool(ok));
        if (!ok) reply.emplace_back("error", ledger::Str(error));
        reply.emplace_back("applied", ledger::Uint(applied));
        Json::Array executedJson;
        for (bool e : executed) executedJson.push_back(ledger::Bool(e));
        reply.emplace_back("executed", Json::array(std::move(executedJson)));
        reply.emplace_back("switchTo", switchTo);
        // a request that failed before there was a player has none (like the Java and Python workers)
        if (withPlayerModel && !playerModel.empty()) reply.emplace_back("playerModel", ledger::Str(playerModel));
        return Json::object(std::move(reply));
    }
};

static Result failure(const std::string& error)
{
    Result result;
    result.ok = false;
    result.error = error;
    return result;
}

// ---- players ----

static Result createPlayer(uint32_t playerID)
{
    auto player = game().CreatePlayer(playerID);
    player->InitVersions(LOGIC_VERSION, DATA_VERSION);

    Result result;
    result.playerModel = player->ToJson();
    return result;
}

static Result simulate(const std::string& playerModelJson, const Json& commands, uint64_t maxTimestamp)
{
    std::shared_ptr<LedgerPlayerModel> player;
    try { player = game().LoadPlayer(cpp2json::parse(playerModelJson)); }
    catch (const std::exception& e) { return failure(std::string("invalid player model: ") + e.what()); }

    if (player->GetLogicVersion() != LOGIC_VERSION || player->GetDataVersion() != DATA_VERSION)
    {
        return failure("player model uses " + player->GetLogicVersion() + "/" + player->GetDataVersion() +
                       ", this worker is " LOGIC_VERSION "/" DATA_VERSION);
    }
    if (!commands.isArray()) return failure("commands must be an array");

    LedgerManager manager;
    manager.InitializeWithModel(player);
    manager.SetMaxAcceptedTimestamp(maxTimestamp);

    Result result;
    std::string error;

    for (const Json& commandJson : commands.asArray())
    {
        auto command = game().CreateCommand(commandJson, error);
        if (command == nullptr) break;

        // the client logged each command with the sequence number it got, the replay must give the same one
        if (command->GetSequenceNumber() < 0) { error = "command without a sequence number"; break; }

        auto issued = manager.IssueCommandEx(command, command->GetTimestamp(), command->GetSequenceNumber());
        if (!LedgerManager::ConsumesSequenceNumber(issued))
        {
            error = "command rejected by the ledger (code " + std::to_string(static_cast<int>(issued)) + ")";
            break;
        }
        result.applied++;
        result.executed.push_back(issued == LedgerManager::IssueResult::Executed);

        auto select = std::dynamic_pointer_cast<SelectDataAndVersionCommand>(command);
        if (select != nullptr && issued == LedgerManager::IssueResult::Executed)
        {
            Json::Object target;
            target.emplace_back("data", ledger::Str(select->GetData()));
            target.emplace_back("version", ledger::Str(select->GetVersion()));
            result.switchTo = Json::object(std::move(target));
            break;
        }
    }

    if (!error.empty())
    {
        result.ok = false;
        result.error = "command " + std::to_string(result.applied) + ": " + error;
    }
    result.playerModel = player->ToJson();
    return result;
}

// ---- sessions (the server's copy) ----

static Json sessionReply(bool ok, const std::string& error, bool executed, const std::string& reason, const std::string& session,
                         const std::string& result, const std::string& action)
{
    Json::Object out;
    out.emplace_back("ok", ledger::Bool(ok));
    if (!ok) out.emplace_back("error", ledger::Str(error));
    out.emplace_back("executed", ledger::Bool(executed));
    if (!reason.empty()) out.emplace_back("reason", ledger::Str(reason));
    out.emplace_back("session", ledger::Str(session));
    out.emplace_back("result", ledger::Str(result));
    out.emplace_back("action", ledger::Str(action));
    return Json::object(std::move(out));
}

static Json applySessionAction(const std::string& sessionJson, uint32_t sessionID, int32_t seat, const Json& actionJson)
{
    const LedgerReferee* referee = ledger_generated::Referee();
    if (!game().HasSessions() || referee == nullptr) return sessionReply(false, "this game has no sessions", false, "", "", "", "");
    if (seat < 0 || seat >= referee->Seats()) return sessionReply(false, "invalid seat", false, "", "", "", "");

    std::shared_ptr<LedgerModel> session;
    try { session = sessionJson.empty() ? game().CreateSession(sessionID, referee->Seats()) : game().LoadSession(cpp2json::parse(sessionJson)); }
    catch (const std::exception& e) { return sessionReply(false, std::string("invalid session: ") + e.what(), false, "", "", "", ""); }
    if (session->GetModelID() != sessionID) return sessionReply(false, "session id mismatch", false, "", "", "", "");

    std::string error;
    auto action = game().CreateSessionCommand(actionJson, error);
    if (action == nullptr) return sessionReply(false, "invalid action: " + error, false, "", "", "", "");

    const std::string before = session->ToJson();
    std::string result = referee->Result(*session);
    if (result != "ongoing") return sessionReply(true, "", false, "finished", before, result, "");
    if (!referee->CanAct(*session, seat)) return sessionReply(true, "", false, "not_allowed", before, result, "");

    LedgerManager manager;
    manager.InitializeWithModel(session);
    action->SetSeat(seat);
    auto issued = manager.IssueCommandEx(action, action->GetTimestamp(), action->GetSequenceNumber());
    if (issued != LedgerManager::IssueResult::Executed)
    {
        // an action that does not execute is never stored: the server's copy stays as it was
        return sessionReply(true, "", false, issued == LedgerManager::IssueResult::Failed ? "illegal" : "rejected", before, result, "");
    }
    return sessionReply(true, "", true, "", session->ToJson(), referee->Result(*session), action->ToJson());
}

static Json info()
{
    const LedgerReferee* referee = ledger_generated::Referee();
    Json::Object out;
    out.emplace_back("ok", ledger::Bool(true));
    out.emplace_back("logicVersion", ledger::Str(LOGIC_VERSION));
    out.emplace_back("dataVersion", ledger::Str(DATA_VERSION));
    out.emplace_back("sessions", ledger::Bool(game().HasSessions() && referee != nullptr));
    out.emplace_back("seats", ledger::Int(referee != nullptr ? referee->Seats() : 0));
    return Json::object(std::move(out));
}

// ---- requests from the server (socket) ----

static std::string handleRequestUnsafe(const std::string& line)
{
    Json request;
    try { request = cpp2json::parse(line); }
    catch (const std::exception& e) { return ledger::Dump(failure(std::string("invalid request: ") + e.what()).toJson(false)); }
    if (!request.isObject()) return ledger::Dump(failure("request must be an object").toJson(false));

    if (request.find("info") != nullptr) return ledger::Dump(info());

    if (request.find("session") != nullptr)
    {
        std::string sessionJson;
        uint32_t sessionID = 0;
        int32_t seat = 0;
        const Json* action = request.find("action");
        if (!ledger::ReadString(request, "session", sessionJson, 64 * 1024 * 1024) || !ledger::ReadUint32(request, "sessionId", sessionID) ||
            !ledger::ReadInt32(request, "seat", seat) || action == nullptr)
        {
            return ledger::Dump(sessionReply(false, "a session request needs session, sessionId, seat and action", false, "", "", "", ""));
        }
        return ledger::Dump(applySessionAction(sessionJson, sessionID, seat, *action));
    }

    uint32_t playerID = 0;
    if (request.find("newPlayerId") != nullptr)
    {
        if (!ledger::ReadUint32(request, "newPlayerId", playerID)) return ledger::Dump(failure("invalid newPlayerId").toJson(false));
        return ledger::Dump(createPlayer(playerID).toJson(true));
    }

    std::string playerModelJson;
    uint64_t maxTimestamp = UINT64_MAX - 1;
    const Json* commands = request.find("commands");
    if (!ledger::ReadString(request, "playerModel", playerModelJson, 64 * 1024 * 1024) || commands == nullptr)
    {
        return ledger::Dump(failure("expected newPlayerId, or playerModel and commands").toJson(false));
    }
    if (request.find("maxTimestamp") != nullptr && !ledger::ReadUint64(request, "maxTimestamp", maxTimestamp))
    {
        return ledger::Dump(failure("invalid maxTimestamp").toJson(false));
    }
    return ledger::Dump(simulate(playerModelJson, *commands, maxTimestamp).toJson(true));
}

// a bug in the game's rules (an index out of range, ...) fails the request, not the worker
static std::string handleRequest(const std::string& line)
{
    try { return handleRequestUnsafe(line); }
    catch (const std::exception& e) { return ledger::Dump(failure(std::string("internal error: ") + e.what()).toJson(false)); }
}

// ---- command line ----

int main(int argc, char** argv)
{
    std::map<std::string, std::string> args;
    for (int i = 1; i < argc; ++i)
    {
        std::string name = argv[i];
        if (name.rfind("--", 0) != 0) { std::fprintf(stderr, "unexpected argument %s\n", argv[i]); return 2; }
        args[name] = (i + 1 < argc && std::strncmp(argv[i + 1], "--", 2) != 0) ? argv[++i] : "";
    }
    auto arg = [&](const char* name, const std::string& fallback = "") { return args.count(name) ? args[name] : fallback; };

    if (args.count("--dumpData"))
    {
        std::printf("%s\n", game().DefaultDataJson().c_str());
        return 0;
    }
    if (args.count("--info"))
    {
        std::printf("%s\n", ledger::Dump(info()).c_str());
        return 0;
    }

    // the data this worker was compiled for, with the values from its JSON
    std::string dataVersion = arg("--dataVersion");
    if (dataVersion != DATA_VERSION)
    {
        std::fprintf(stderr, "--dataVersion must be " DATA_VERSION " for this worker\n");
        return 2;
    }
    std::string dataText;
    std::string dataPath = arg("--dataDir", "data") + "/" + dataVersion + ".json";
    try
    {
        if (!readFile(dataPath, dataText)) throw lrl::JsonError("cannot read the file");
        game().LoadData(cpp2json::parse(dataText));
    }
    catch (const std::exception& e)
    {
        std::fprintf(stderr, "cannot load %s: %s\n", dataPath.c_str(), e.what());
        return 2;
    }

    if (args.count("--socket"))
    {
        std::fprintf(stderr, "%s\n", ServeUnixSocket(arg("--socket"), handleRequest).c_str());
        return 1;
    }

    if (args.count("--newPlayerId"))
    {
        char* end = nullptr;
        unsigned long id = std::strtoul(arg("--newPlayerId").c_str(), &end, 10);
        if (arg("--newPlayerId").empty() || *end != '\0' || id > UINT32_MAX) { std::fprintf(stderr, "invalid --newPlayerId\n"); return 2; }

        Result result = createPlayer(static_cast<uint32_t>(id));
        std::string path = arg("--outDir", ".") + "/" + arg("--newPlayerId") + ".json";
        if (!writeFile(path, result.playerModel)) { std::fprintf(stderr, "cannot write %s\n", path.c_str()); return 1; }
        return 0;
    }

    if (args.count("--playerModel") && args.count("--commandsToApply"))
    {
        std::string playerModelJson, commandsText;
        if (!readFile(arg("--playerModel"), playerModelJson) || !readFile(arg("--commandsToApply"), commandsText))
        {
            std::fprintf(stderr, "cannot read --playerModel or --commandsToApply\n");
            return 2;
        }
        Json commands;
        try { commands = cpp2json::parse(commandsText); }
        catch (const std::exception& e) { std::fprintf(stderr, "invalid commands file: %s\n", e.what()); return 2; }

        uint64_t maxTimestamp = std::strtoull(arg("--maxTimestamp", "18446744073709551614").c_str(), nullptr, 10);
        Result result = simulate(playerModelJson, commands, maxTimestamp);

        if (!result.playerModel.empty() && !writeFile(arg("--output", "result.json"), result.playerModel))
        {
            std::fprintf(stderr, "cannot write the output file\n");
            return 1;
        }
        std::printf("%s\n", ledger::Dump(result.toJson(false)).c_str());
        return result.ok ? 0 : 1;
    }

    std::fprintf(stderr, "usage: see the top of ledger/cpp/src/main.cpp\n");
    return 2;
}
