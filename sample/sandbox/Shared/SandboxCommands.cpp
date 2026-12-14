#include "SandboxCommands.h"
#include <functional>

const std::string SandboxSetNameCommand::COMMAND_ID = "SandboxSetNameCommand";
const std::string SandboxPlayRoundCommand::COMMAND_ID = "SandboxPlayRoundCommand";
const std::string SandboxPurchaseItemCommand::COMMAND_ID = "SandboxPurchaseItemCommand";
const std::string SandboxUseItemCommand::COMMAND_ID = "SandboxUseItemCommand";
const std::string SandboxCollectRewardCommand::COMMAND_ID = "SandboxCollectRewardCommand";
const std::string SandboxTimeElapsedCommand::COMMAND_ID = "SandboxTimeElapsedCommand";
const std::string SandboxCheatSetCoinsCommand::COMMAND_ID = "SandboxCheatSetCoinsCommand";

namespace sandbox
{
    bool IsCheatCommand(const std::string& commandID)
    {
        return commandID == SandboxCheatSetCoinsCommand::COMMAND_ID;
    }

    // Strict load through the concrete type: every header and payload field must be present with
    // the right type and range, and unknown keys are rejected.
    template <class T>
    static std::shared_ptr<LedgerCommand> load(const std::string& json, std::string& error)
    {
        std::shared_ptr<T> cmd = std::make_shared<T>();
        if (!ledger::LoadStrict(json, *cmd, &error)) return nullptr;
        return cmd;
    }

    std::shared_ptr<LedgerCommand> CreateCommandFromJson(const std::string& json, std::string& error)
    {
        static const std::map<std::string, std::shared_ptr<LedgerCommand>(*)(const std::string&, std::string&)> registry = {
            { SandboxSetNameCommand::COMMAND_ID,        &load<SandboxSetNameCommand> },
            { SandboxPlayRoundCommand::COMMAND_ID,      &load<SandboxPlayRoundCommand> },
            { SandboxPurchaseItemCommand::COMMAND_ID,   &load<SandboxPurchaseItemCommand> },
            { SandboxUseItemCommand::COMMAND_ID,        &load<SandboxUseItemCommand> },
            { SandboxCollectRewardCommand::COMMAND_ID,  &load<SandboxCollectRewardCommand> },
            { SandboxTimeElapsedCommand::COMMAND_ID,    &load<SandboxTimeElapsedCommand> },
            { SandboxCheatSetCoinsCommand::COMMAND_ID,  &load<SandboxCheatSetCoinsCommand> },
        };

        ledger::Json doc;
        if (!ledger::ParseJsonSafe(json, doc, error)) return nullptr;

        std::string id;
        if (!ledger::ReadString(doc, "m_commandID", id, 128)) { error = "missing or mistyped command header"; return nullptr; }

        auto it = registry.find(id);
        if (it == registry.end()) { error = "unknown command id"; return nullptr; }

        std::string detail;
        std::shared_ptr<LedgerCommand> cmd = it->second(json, detail);
        if (!cmd) { error = "command body invalid: " + detail; return nullptr; }
        if (cmd->GetCommandID() != id) { error = "command id mismatch"; return nullptr; }
        return cmd;
    }
}
