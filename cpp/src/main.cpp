// Game binary. One is compiled for every game logic version + data version pair, for example
//     chess/logic/1.0.0 + chess/data/2026_12_28
// (the build puts them in the include path as logic/ and data/, and defines LOGIC_VERSION and DATA_VERSION).
// It only creates and simulates player models: comparing states is the server's job.
//
//   --dumpData                                     print the data defaults as JSON (how the data JSONs are made)
//   --dataVersion ID [--dataDir DIR]               load DIR/ID.json (default DIR: data) and give it to the model
//     --newPlayerId ID [--outDir DIR]              write a new player model to DIR/ID.json
//     --playerModel FILE --commandsToApply FILE    apply the commands in order and write the player model
//         [--output FILE] [--maxTimestamp T]       to FILE (default result.json); prints a status line
//     --socket PATH                                serve requests on a unix socket, one JSON line each:
//         {"newPlayerId": 7}
//         {"playerModel": "<json text>", "commands": [...], "maxTimestamp": 123}
//         {"match": "<json text>" or "" for a new match, "matchId": 3, "command": {...}, "timestamp": 123}
//
// A "match" request applies one move to the server's own copy of a match (see MatchReferee in player.h):
// the reply says if it executed, the new match JSON and the result ("ongoing", "white", "black" or "draw").
//
// Simulation stops after a SelectDataAndVersion command: the reply's "switchTo" tells the server which binary
// continues with the remaining commands.

#include "logic/player.h"
#include "SelectDataAndVersionCommand.h"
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
using Data = PlayerModel::DataType;

static std::shared_ptr<const Data> g_data;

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

// what a request produces: the reply sent back as JSON
struct Result
{
    bool ok = true;
    std::string error;
    uint32_t applied = 0;
    std::vector<bool> executed;  // per applied command: did it execute (false: it failed and changed nothing)
    Json switchTo;            // {"data": ..., "version": ...} when a SelectDataAndVersion stopped the simulation
    std::string playerModel;  // the player model JSON, exactly as serialized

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
        if (withPlayerModel) reply.emplace_back("playerModel", ledger::Str(playerModel));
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

// ---- the two things a binary does ----

static Result createPlayer(uint32_t playerID)
{
    auto playerModel = std::make_shared<PlayerModel>();
    playerModel->SetModelID(playerID);
    playerModel->InitVersions(LOGIC_VERSION, DATA_VERSION);
    playerModel->SetData(g_data);

    Result result;
    result.playerModel = playerModel->ToJson();
    return result;
}

static Result simulate(const std::string& playerModelJson, const Json& commands, uint64_t maxTimestamp)
{
    auto playerModel = std::make_shared<PlayerModel>();

    std::string error;
    if (!cpp2json::try_from_json(playerModelJson, *playerModel, &error)) return failure("invalid player model: " + error);
    if (playerModel->GetLogicVersion() != LOGIC_VERSION || playerModel->GetDataVersion() != DATA_VERSION)
    {
        return failure("player model uses " + playerModel->GetLogicVersion() + "/" + playerModel->GetDataVersion() +
                       ", this binary is " LOGIC_VERSION "/" DATA_VERSION);
    }
    if (!commands.isArray()) return failure("commands must be an array");

    playerModel->SetData(g_data);

    LedgerManager manager;
    manager.InitializeWithModel(playerModel);
    manager.SetMaxAcceptedTimestamp(maxTimestamp);

    Result result;

    for (const Json& commandJson : commands.asArray())
    {
        std::string commandID;
        if (!ledger::ReadString(commandJson, "m_commandID", commandID, 128)) { error = "command without m_commandID"; break; }

        auto command = ledger::CreateCommand(commandID, ledger::Dump(commandJson), &error);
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
    result.playerModel = playerModel->ToJson();
    return result;
}

static Json applyMatchMove(const std::string& matchJson, uint32_t matchID, const Json& commandJson, uint64_t timestamp)
{
    auto reply = [](bool ok, const std::string& error, bool executed, const std::string& match, const std::string& result)
    {
        Json::Object out;
        out.emplace_back("ok", ledger::Bool(ok));
        if (!ok) out.emplace_back("error", ledger::Str(error));
        out.emplace_back("executed", ledger::Bool(executed));
        out.emplace_back("match", ledger::Str(match));
        out.emplace_back("result", ledger::Str(result));
        return Json::object(std::move(out));
    };

    auto match = std::make_shared<MatchReferee::Model>();
    std::string error;
    if (matchJson.empty()) match->SetModelID(matchID);
    else if (!cpp2json::try_from_json(matchJson, *match, &error)) return reply(false, "invalid match: " + error, false, "", "");
    if (match->GetModelID() != matchID) return reply(false, "match id mismatch", false, "", "");
    MatchReferee::SetData(*match, *g_data);

    auto command = std::make_shared<MatchReferee::MoveCommand>();
    if (!ledger::LoadStrict(ledger::Dump(commandJson), *command, &error)) return reply(false, "invalid command: " + error, false, "", "");

    LedgerManager manager;
    manager.InitializeWithModel(match);
    bool executed = manager.IssueCommand(command, timestamp);

    return reply(true, "", executed, match->ToJson(), MatchReferee::Result(*match));
}

// ---- requests from the server (socket) ----

static std::string handleRequest(const std::string& line)
{
    Json request;
    try { request = cpp2json::parse(line); }
    catch (const std::exception& e) { return ledger::Dump(failure(std::string("invalid request: ") + e.what()).toJson(false)); }
    if (!request.isObject()) return ledger::Dump(failure("request must be an object").toJson(false));

    if (request.find("match") != nullptr)
    {
        std::string matchJson;
        uint32_t matchID = 0;
        uint64_t timestamp = 0;
        const Json* command = request.find("command");
        if (!ledger::ReadString(request, "match", matchJson, 64 * 1024 * 1024) || !ledger::ReadUint32(request, "matchId", matchID) ||
            !ledger::ReadUint64(request, "timestamp", timestamp) || command == nullptr)
        {
            return ledger::Dump(failure("a match request needs match, matchId, command and timestamp").toJson(false));
        }
        return ledger::Dump(applyMatchMove(matchJson, matchID, *command, timestamp));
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
        std::printf("%s\n", cpp2json::to_json(Data{}).c_str());
        return 0;
    }

    // the data this binary was compiled for, with the values from its JSON
    std::string dataVersion = arg("--dataVersion");
    if (dataVersion != DATA_VERSION)
    {
        std::fprintf(stderr, "--dataVersion must be " DATA_VERSION " for this binary\n");
        return 2;
    }
    std::string dataText, error;
    auto data = std::make_shared<Data>();
    std::string dataPath = arg("--dataDir", "data") + "/" + dataVersion + ".json";
    if (!readFile(dataPath, dataText) || !ledger::LoadStrict(dataText, *data, &error))
    {
        std::fprintf(stderr, "cannot load %s %s\n", dataPath.c_str(), error.c_str());
        return 2;
    }
    g_data = data;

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

    std::fprintf(stderr, "usage: see the top of cpp/src/main.cpp\n");
    return 2;
}
