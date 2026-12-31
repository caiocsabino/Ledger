#ifndef LEDGER_GAME_H
#define LEDGER_GAME_H

// What a game gives the framework (code generated from its LRL rules implements these), and the commands every game
// has: SelectDataAndVersion, JoinSession and ApplySessionAction.
//
// A multiplayer session is shared state between players (a chess match, a raid...): a session model every player of
// it keeps a copy of, changed only by session commands ("actions"). An action is posted to the server, which checks
// it with its own copy and the game's referee, stores it and sends it to every player of the session. Each player
// then applies it with an ApplySessionAction command. The server checks every JoinSession and ApplySessionAction a
// player syncs against its records, so nobody can make up a session or change somebody else's action.

#include "ledger/LedgerCommand.h"
#include "ledger/LedgerManager.h"
#include "ledger/LedgerPlayerModel.h"
#include "ledger/LrlRuntime.h"

#include <memory>
#include <string>
#include <vector>

// Base class of the commands of a session model. The seat is the player who acts (set before the command runs).
class LedgerSessionCommand : public LedgerCommand
{
public:
    LedgerSessionCommand(uint32_t sessionID, const std::string& commandID)
        : LedgerCommand(sessionID, commandID)
    {
    }

    int32_t GetSeat() const { return m_seat; }
    void SetSeat(int32_t seat) { m_seat = seat; }

private:
    int32_t m_seat = 0;
};

class LedgerGame
{
public:
    virtual ~LedgerGame() {}

    // the data: its default values as JSON, and loading the values a data version JSON has (throws lrl::JsonError)
    virtual std::string DefaultDataJson() const = 0;
    virtual void LoadData(const lrl::Json& data) const = 0;

    // a new player (initialSetup already called) and a player loaded from its JSON (throws lrl::JsonError)
    virtual std::shared_ptr<LedgerPlayerModel> CreatePlayer(uint32_t playerID) const = 0;
    virtual std::shared_ptr<LedgerPlayerModel> LoadPlayer(const lrl::Json& state) const = 0;

    // one of the game's own player commands; null with error "unknown command id" if the ID is not one of them
    virtual std::shared_ptr<LedgerCommand> CreateGameCommand(const lrl::Json& json, std::string& error) const = 0;

    // sessions (games without a session model keep these defaults)
    virtual bool HasSessions() const { return false; }
    virtual std::shared_ptr<LedgerModel> CreateSession(uint32_t sessionID, int32_t seats) const { return nullptr; }
    virtual std::shared_ptr<LedgerModel> LoadSession(const lrl::Json& state) const { throw lrl::JsonError("this game has no sessions"); }
    virtual std::shared_ptr<LedgerSessionCommand> CreateSessionCommand(const lrl::Json& json, std::string& error) const
    {
        error = "this game has no sessions";
        return nullptr;
    }

    // Any player command: the built-in ones and the game's. Null and an error if it is unknown or invalid.
    std::shared_ptr<LedgerCommand> CreateCommand(const lrl::Json& json, std::string& error) const;
};

// The server's rules for a session (generated from the game's referee, which only the server builds).
class LedgerReferee
{
public:
    virtual ~LedgerReferee() {}

    // how many players a session has (matchmaking groups this many)
    virtual int32_t Seats() const = 0;

    // may the player in this seat act now (for example: is it its turn)
    virtual bool CanAct(const LedgerModel& session, int32_t seat) const = 0;

    // "ongoing" while the session goes on, then a label for how it ended (for example "white", "black", "draw")
    virtual std::string Result(const LedgerModel& session) const = 0;
};

// ---------------------------------------------------------------- built-in commands

// Switches the player to another data version and game logic version. The binary that runs it records the new
// versions and stops: the server continues the remaining commands with the binary of the new versions.
class SelectDataAndVersionCommand : public LedgerCommand
{
public:
    inline static const std::string COMMAND_ID = "SelectDataAndVersion";

    SelectDataAndVersionCommand(uint32_t playerID, const std::string& data, const std::string& version)
        : LedgerCommand(playerID, COMMAND_ID)
        , m_data(data)
        , m_version(version)
    {
    }

    const std::string& GetData() const { return m_data; }
    const std::string& GetVersion() const { return m_version; }

    std::string ToJson() const override
    {
        std::string out = lrl::commandHeaderJson(GetModelID(), GetTimestamp(), GetSequenceNumber(), COMMAND_ID);
        out += ",\"m_data\":"; lrl::jsonStr(out, m_data);
        out += ",\"m_version\":"; lrl::jsonStr(out, m_version);
        return out + "}";
    }

    static std::shared_ptr<LedgerCommand> FromJson(const lrl::Json& d)
    {
        lrl::onlyKeys(d, {"m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID", "m_data", "m_version"});
        auto command = std::make_shared<SelectDataAndVersionCommand>(0, lrl::toStr(lrl::req(d, "m_data")), lrl::toStr(lrl::req(d, "m_version")));
        command->LoadHeader(d);
        return command;
    }

private:
    void LoadHeader(const lrl::Json& d)
    {
        uint32_t modelID; uint64_t timestamp; int64_t sequence;
        lrl::readCommandHeader(d, modelID, timestamp, sequence);
        RestoreHeader(modelID, timestamp, sequence);
    }

    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequenceNumber) override
    {
        auto player = std::dynamic_pointer_cast<LedgerPlayerModel>(model);
        if (player == nullptr || m_data.empty() || m_version.empty()) return false;

        player->SelectDataAndVersion(m_data, m_version);
        return true;
    }

    std::string m_data;
    std::string m_version;
};

// The player joins a session the server created: m_players are the session's players in seat order (the player
// is one of them). The player gets a new session model; the server checks the session and its players are real.
class JoinSessionCommand : public LedgerCommand
{
public:
    inline static const std::string COMMAND_ID = "JoinSession";

    JoinSessionCommand(const LedgerGame& game, uint32_t playerID, uint32_t sessionID, const std::vector<uint32_t>& players)
        : LedgerCommand(playerID, COMMAND_ID)
        , m_game(&game)
        , m_sessionID(sessionID)
        , m_players(players)
    {
    }

    uint32_t GetSessionID() const { return m_sessionID; }
    const std::vector<uint32_t>& GetPlayers() const { return m_players; }

    std::string ToJson() const override
    {
        std::string out = lrl::commandHeaderJson(GetModelID(), GetTimestamp(), GetSequenceNumber(), COMMAND_ID);
        out += ",\"m_sessionID\":" + std::to_string(m_sessionID) + ",\"m_players\":[";
        for (size_t i = 0; i < m_players.size(); ++i)
        {
            if (i) out += ',';
            out += std::to_string(m_players[i]);
        }
        return out + "]}";
    }

    static std::shared_ptr<LedgerCommand> FromJson(const LedgerGame& game, const lrl::Json& d)
    {
        lrl::onlyKeys(d, {"m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID", "m_sessionID", "m_players"});
        auto players = lrl::readList<uint32_t>(lrl::req(d, "m_players"), [](const lrl::Json& x) { return lrl::toUint32(x); });
        auto command = std::make_shared<JoinSessionCommand>(game, 0, lrl::toUint32(lrl::req(d, "m_sessionID")), players);
        uint32_t modelID; uint64_t timestamp; int64_t sequence;
        lrl::readCommandHeader(d, modelID, timestamp, sequence);
        command->RestoreHeader(modelID, timestamp, sequence);
        return command;
    }

private:
    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequenceNumber) override
    {
        auto player = std::dynamic_pointer_cast<LedgerPlayerModel>(model);
        if (player == nullptr || !m_game->HasSessions() || player->FindSession(m_sessionID) != nullptr) return false;
        if (m_players.empty() || m_players.size() > 1024) return false;

        int32_t seat = -1;
        for (size_t i = 0; i < m_players.size(); ++i)
        {
            for (size_t j = 0; j < i; ++j)
            {
                if (m_players[i] == m_players[j]) return false;
            }
            if (m_players[i] == player->GetModelID()) seat = (int32_t)i;
        }
        if (seat < 0) return false;

        auto session = m_game->CreateSession(m_sessionID, (int32_t)m_players.size());
        if (session == nullptr) return false;

        LedgerSessionEntry entry;
        entry.id = m_sessionID;
        entry.seat = seat;
        entry.players = m_players;
        entry.model = session;
        player->m_sessions.push_back(entry);
        player->SessionJoined(*session, seat);
        return true;
    }

    const LedgerGame* m_game;
    uint32_t m_sessionID;
    std::vector<uint32_t> m_players;
};

// Applies an action the server accepted (m_action, a session command with its own header: the session ID, the
// time the server accepted it and its position in the session) to the player's copy of the session. m_seat is the
// player who made it. Fails, changing nothing, if the action does not execute.
class ApplySessionActionCommand : public LedgerCommand
{
public:
    inline static const std::string COMMAND_ID = "ApplySessionAction";

    ApplySessionActionCommand(const LedgerGame& game, uint32_t playerID, uint32_t sessionID, int32_t seat,
                              std::shared_ptr<LedgerSessionCommand> action)
        : LedgerCommand(playerID, COMMAND_ID)
        , m_game(&game)
        , m_sessionID(sessionID)
        , m_seat(seat)
        , m_action(action)
    {
    }

    uint32_t GetSessionID() const { return m_sessionID; }
    int32_t GetSeat() const { return m_seat; }

    std::string ToJson() const override
    {
        std::string out = lrl::commandHeaderJson(GetModelID(), GetTimestamp(), GetSequenceNumber(), COMMAND_ID);
        out += ",\"m_sessionID\":" + std::to_string(m_sessionID) + ",\"m_seat\":" + std::to_string(m_seat);
        out += ",\"m_action\":" + m_action->ToJson();
        return out + "}";
    }

    static std::shared_ptr<LedgerCommand> FromJson(const LedgerGame& game, const lrl::Json& d, std::string& error)
    {
        lrl::onlyKeys(d, {"m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID", "m_sessionID", "m_seat", "m_action"});
        auto action = game.CreateSessionCommand(lrl::req(d, "m_action"), error);
        if (action == nullptr)
        {
            error = "m_action: " + error;
            return nullptr;
        }
        auto command = std::make_shared<ApplySessionActionCommand>(game, 0, lrl::toUint32(lrl::req(d, "m_sessionID")),
                                                                   lrl::toInt(lrl::req(d, "m_seat")), action);
        uint32_t modelID; uint64_t timestamp; int64_t sequence;
        lrl::readCommandHeader(d, modelID, timestamp, sequence);
        command->RestoreHeader(modelID, timestamp, sequence);
        return command;
    }

private:
    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequenceNumber) override
    {
        auto player = std::dynamic_pointer_cast<LedgerPlayerModel>(model);
        if (player == nullptr) return false;

        for (auto it = player->m_sessions.begin(); it != player->m_sessions.end(); ++it)
        {
            if (it->id != m_sessionID) continue;
            if (m_seat < 0 || m_seat >= (int32_t)it->players.size()) return false;

            // the action runs on a copy: if it fails the session stays as it was
            std::shared_ptr<LedgerModel> session;
            try { session = m_game->LoadSession(cpp2json::parse(it->model->ToJson())); }
            catch (const std::exception&) { return false; }

            LedgerManager manager;
            manager.InitializeWithModel(session);
            m_action->SetSeat(m_seat);
            if (manager.IssueCommandEx(m_action, m_action->GetTimestamp(), m_action->GetSequenceNumber()) != LedgerManager::IssueResult::Executed)
            {
                return false;
            }

            it->model = session;
            if (!player->SessionChanged(*session, it->seat)) player->m_sessions.erase(it);
            return true;
        }
        return false;
    }

    const LedgerGame* m_game;
    uint32_t m_sessionID;
    int32_t m_seat;
    std::shared_ptr<LedgerSessionCommand> m_action;
};

inline std::shared_ptr<LedgerCommand> LedgerGame::CreateCommand(const lrl::Json& json, std::string& error) const
{
    try
    {
        std::string commandID = lrl::toStr(lrl::req(lrl::obj(json), "m_commandID"));
        if (commandID == SelectDataAndVersionCommand::COMMAND_ID) return SelectDataAndVersionCommand::FromJson(json);
        if (commandID == JoinSessionCommand::COMMAND_ID) return JoinSessionCommand::FromJson(*this, json);
        if (commandID == ApplySessionActionCommand::COMMAND_ID) return ApplySessionActionCommand::FromJson(*this, json, error);
        return CreateGameCommand(json, error);
    }
    catch (const lrl::JsonError& e)
    {
        error = std::string("command invalid: ") + e.what();
        return nullptr;
    }
}

#endif
