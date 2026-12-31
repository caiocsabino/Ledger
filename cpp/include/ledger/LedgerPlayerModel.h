#ifndef LEDGER_PLAYER_MODEL_H
#define LEDGER_PLAYER_MODEL_H

#include "ledger/LedgerModel.h"

#include <string>

// Base class of a game's player model (the state the server stores for each player).
// The model ID is the player's unique ID. Besides the game state it records which game logic version and
// which data version created the player, and which ones it uses now (changed by SelectDataAndVersionCommand).
class LedgerPlayerModel : public LedgerModel
{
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

    // Only SelectDataAndVersionCommand calls this (clients hold a const model).
    void SelectDataAndVersion(const std::string& dataVersion, const std::string& logicVersion)
    {
        m_dataVersion = dataVersion;
        m_logicVersion = logicVersion;
    }

private:
    CPP2JSON_BASES(LedgerModel)
    CPP2JSON_FIELDS(m_createdLogicVersion, m_createdDataVersion, m_logicVersion, m_dataVersion)

    std::string m_createdLogicVersion;
    std::string m_createdDataVersion;
    std::string m_logicVersion;
    std::string m_dataVersion;
};

#endif
