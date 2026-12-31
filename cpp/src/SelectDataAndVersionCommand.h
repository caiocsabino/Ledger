#ifndef SELECT_DATA_AND_VERSION_COMMAND_H
#define SELECT_DATA_AND_VERSION_COMMAND_H

#include "ledger/LedgerCommand.h"
#include "ledger/LedgerCommandRegistry.h"
#include "ledger/LedgerPlayerModel.h"

// Common to every game: switches the player to another data version and game logic version.
// The binary that runs it records the new versions in the player model and stops; the server then continues
// the remaining commands with the binary built for the new logic version and data.
class SelectDataAndVersionCommand : public LedgerCommand
{
public:
    inline static const std::string COMMAND_ID = "SelectDataAndVersion";

    // used when loading the command from json
    SelectDataAndVersionCommand()
        : LedgerCommand(0, COMMAND_ID)
    {
    }

    SelectDataAndVersionCommand(uint32_t modelID, const std::string& data, const std::string& version)
        : LedgerCommand(modelID, COMMAND_ID)
        , m_data(data)
        , m_version(version)
    {
    }

    const std::string& GetData() const { return m_data; }
    const std::string& GetVersion() const { return m_version; }

    LEDGER_JSON_METHODS()

private:
    CPP2JSON_BASES(LedgerCommand)
    CPP2JSON_FIELDS(m_data, m_version)

    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequenceNumber) override
    {
        auto playerModel = std::dynamic_pointer_cast<LedgerPlayerModel>(model);
        if (playerModel == nullptr || m_data.empty() || m_version.empty()) return false;

        playerModel->SelectDataAndVersion(m_data, m_version);
        return true;
    }

    std::string m_data;
    std::string m_version;
};

LEDGER_REGISTER_COMMAND(SelectDataAndVersionCommand)

#endif
