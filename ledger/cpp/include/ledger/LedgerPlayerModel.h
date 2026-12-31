#ifndef LEDGER_PLAYER_MODEL_H
#define LEDGER_PLAYER_MODEL_H

#include "ledger/LedgerModel.h"
#include "ledger/LrlRuntime.h"

#include <functional>
#include <memory>
#include <string>
#include <vector>

// A multiplayer session the player is in: the player's own copy of the session model every player of the session
// shares. It only changes through ApplySessionActionCommand, with the actions the server accepted.
struct LedgerSessionEntry
{
    uint32_t id = 0;
    int32_t seat = 0;                 // this player's seat (its position in players)
    std::vector<uint32_t> players;    // the player IDs, in seat order
    std::shared_ptr<LedgerModel> model;
};

// Base class of a game's player model (the state the server stores for each player).
// The model ID is the player's unique ID. Besides the game state it records which game logic version and
// which data version created the player, which ones it uses now (changed by SelectDataAndVersionCommand), and the
// multiplayer sessions it is in (JoinSessionCommand, ApplySessionActionCommand).
//
// JSON: the ledger header, m_createdLogicVersion, m_createdDataVersion, m_logicVersion, m_dataVersion,
// m_sessions: [{"id", "seat", "players", "model"}], then the game's fields.
class LedgerPlayerModel : public LedgerModel
{
    friend class SelectDataAndVersionCommand;
    friend class JoinSessionCommand;
    friend class ApplySessionActionCommand;

public:
    const std::string& GetCreatedLogicVersion() const { return m_createdLogicVersion; }
    const std::string& GetCreatedDataVersion() const { return m_createdDataVersion; }
    const std::string& GetLogicVersion() const { return m_logicVersion; }
    const std::string& GetDataVersion() const { return m_dataVersion; }

    // Called once, when the server creates the player.
    void InitVersions(const std::string& logicVersion, const std::string& dataVersion)
    {
        m_createdLogicVersion = logicVersion;
        m_createdDataVersion = dataVersion;
        m_logicVersion = logicVersion;
        m_dataVersion = dataVersion;
    }

    const std::vector<LedgerSessionEntry>& GetSessions() const { return m_sessions; }

    const LedgerSessionEntry* FindSession(uint32_t sessionID) const
    {
        for (const auto& entry : m_sessions)
        {
            if (entry.id == sessionID) return &entry;
        }
        return nullptr;
    }

protected:
    // The game's rules for its sessions (generated from the player model's sessionJoined / sessionChanged).
    virtual void SessionJoined(const LedgerModel& session, int32_t seat) {}

    // After every action in one of the player's sessions; false removes the session from the player.
    virtual bool SessionChanged(const LedgerModel& session, int32_t seat) { return true; }

    // The JSON up to the game's fields, without the closing brace.
    std::string PlayerJsonPrefix() const
    {
        std::string out = LedgerJsonPrefix();
        out += ",\"m_createdLogicVersion\":"; lrl::jsonStr(out, m_createdLogicVersion);
        out += ",\"m_createdDataVersion\":"; lrl::jsonStr(out, m_createdDataVersion);
        out += ",\"m_logicVersion\":"; lrl::jsonStr(out, m_logicVersion);
        out += ",\"m_dataVersion\":"; lrl::jsonStr(out, m_dataVersion);
        out += ",\"m_sessions\":[";
        for (size_t i = 0; i < m_sessions.size(); ++i)
        {
            const LedgerSessionEntry& entry = m_sessions[i];
            if (i) out += ',';
            out += "{\"id\":" + std::to_string(entry.id) + ",\"seat\":" + std::to_string(entry.seat) + ",\"players\":[";
            for (size_t p = 0; p < entry.players.size(); ++p)
            {
                if (p) out += ',';
                out += std::to_string(entry.players[p]);
            }
            out += "],\"model\":" + entry.model->ToJson() + "}";
        }
        out += ']';
        return out;
    }

    // Reads what PlayerJsonPrefix wrote (throws lrl::JsonError).
    void RestorePlayer(const lrl::Json& d, const std::function<std::shared_ptr<LedgerModel>(const lrl::Json&)>& loadSession)
    {
        uint32_t modelID = 0;
        uint64_t timestamp = 0, total = 0;
        lrl::readLedgerHeader(d, modelID, timestamp, total);
        RestoreLedger(modelID, timestamp, total);
        m_createdLogicVersion = lrl::toStr(lrl::req(d, "m_createdLogicVersion"));
        m_createdDataVersion = lrl::toStr(lrl::req(d, "m_createdDataVersion"));
        m_logicVersion = lrl::toStr(lrl::req(d, "m_logicVersion"));
        m_dataVersion = lrl::toStr(lrl::req(d, "m_dataVersion"));
        m_sessions.clear();
        const lrl::Json& sessions = lrl::req(d, "m_sessions");
        if (!sessions.isArray()) throw lrl::JsonError("bad m_sessions");
        for (const lrl::Json& s : sessions.asArray())
        {
            LedgerSessionEntry entry;
            lrl::onlyKeys(s, {"id", "seat", "players", "model"});
            entry.id = lrl::toUint32(lrl::req(s, "id"));
            entry.seat = lrl::toInt(lrl::req(s, "seat"));
            entry.players = lrl::readList<uint32_t>(lrl::req(s, "players"), [](const lrl::Json& x) { return lrl::toUint32(x); });
            if (entry.seat < 0 || entry.seat >= (int32_t)entry.players.size()) throw lrl::JsonError("bad session seat");
            entry.model = loadSession(lrl::req(s, "model"));
            if (entry.model == nullptr || entry.model->GetModelID() != entry.id) throw lrl::JsonError("bad session model");
            m_sessions.push_back(entry);
        }
    }

private:
    // Only SelectDataAndVersionCommand calls this (clients hold a const model).
    void SelectDataAndVersion(const std::string& dataVersion, const std::string& logicVersion)
    {
        m_dataVersion = dataVersion;
        m_logicVersion = logicVersion;
    }

    std::string m_createdLogicVersion;
    std::string m_createdDataVersion;
    std::string m_logicVersion;
    std::string m_dataVersion;
    std::vector<LedgerSessionEntry> m_sessions;
};

#endif
