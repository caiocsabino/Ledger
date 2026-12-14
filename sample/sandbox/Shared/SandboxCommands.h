#ifndef SANDBOX_COMMANDS_H
#define SANDBOX_COMMANDS_H

#include "ledger/LedgerCommand.h"
#include "SandboxModel.h"

// Every command: (1) derives from LedgerCommand, (2) only touches the model inside Execute(),
// which LedgerManager (a friend of the base class) is the only caller of, (3) lists its payload
// with CPP2JSON_FIELDS so it is logged / replayed / validated by the same code on client and server.

#define SANDBOX_COMMAND_BOILERPLATE(ClassName) \
public: \
    static const std::string COMMAND_ID; \
    LEDGER_JSON_METHODS() \
private: \
    static SandboxModel* Cast(const std::shared_ptr<LedgerModel>& model) { return dynamic_cast<SandboxModel*>(model.get()); }

class SandboxSetNameCommand : public LedgerCommand
{
    SANDBOX_COMMAND_BOILERPLATE(SandboxSetNameCommand)
    CPP2JSON_BASES(LedgerCommand)
    CPP2JSON_FIELDS(m_name)
public:
    SandboxSetNameCommand() : LedgerCommand(0, COMMAND_ID) {}
    SandboxSetNameCommand(uint32_t modelID, const std::string& name) : LedgerCommand(modelID, COMMAND_ID), m_name(name) {}
private:
    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t, int64_t) override
    {
        SandboxModel* m = Cast(model);
        return m && m->SetPlayerName(m_name);
    }
    std::string m_name;
};

class SandboxPlayRoundCommand : public LedgerCommand
{
    SANDBOX_COMMAND_BOILERPLATE(SandboxPlayRoundCommand)
    CPP2JSON_BASES(LedgerCommand)
    CPP2JSON_FIELDS(m_bet)
public:
    SandboxPlayRoundCommand() : LedgerCommand(0, COMMAND_ID), m_bet(0) {}
    SandboxPlayRoundCommand(uint32_t modelID, uint32_t bet) : LedgerCommand(modelID, COMMAND_ID), m_bet(bet) {}
private:
    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t, int64_t) override
    {
        SandboxModel* m = Cast(model);
        return m && m->PlayRound(m_bet);
    }
    uint32_t m_bet;
};

class SandboxPurchaseItemCommand : public LedgerCommand
{
    SANDBOX_COMMAND_BOILERPLATE(SandboxPurchaseItemCommand)
    CPP2JSON_BASES(LedgerCommand)
    CPP2JSON_FIELDS(m_item)
public:
    SandboxPurchaseItemCommand() : LedgerCommand(0, COMMAND_ID) {}
    SandboxPurchaseItemCommand(uint32_t modelID, const std::string& item) : LedgerCommand(modelID, COMMAND_ID), m_item(item) {}
private:
    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t, int64_t) override
    {
        SandboxModel* m = Cast(model);
        return m && m->PurchaseItem(m_item);
    }
    std::string m_item;
};

class SandboxUseItemCommand : public LedgerCommand
{
    SANDBOX_COMMAND_BOILERPLATE(SandboxUseItemCommand)
    CPP2JSON_BASES(LedgerCommand)
    CPP2JSON_FIELDS(m_item)
public:
    SandboxUseItemCommand() : LedgerCommand(0, COMMAND_ID) {}
    SandboxUseItemCommand(uint32_t modelID, const std::string& item) : LedgerCommand(modelID, COMMAND_ID), m_item(item) {}
private:
    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t, int64_t) override
    {
        SandboxModel* m = Cast(model);
        return m && m->UseItem(m_item);
    }
    std::string m_item;
};

class SandboxCollectRewardCommand : public LedgerCommand
{
    SANDBOX_COMMAND_BOILERPLATE(SandboxCollectRewardCommand)
    CPP2JSON_BASES(LedgerCommand)
public:
    SandboxCollectRewardCommand() : LedgerCommand(0, COMMAND_ID) {}
    explicit SandboxCollectRewardCommand(uint32_t modelID) : LedgerCommand(modelID, COMMAND_ID) {}
private:
    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t) override
    {
        SandboxModel* m = Cast(model);
        return m && m->CollectReward(timestamp);
    }
};

// Advances the model clock only (ts validation is done by the manager).
class SandboxTimeElapsedCommand : public LedgerCommand
{
    SANDBOX_COMMAND_BOILERPLATE(SandboxTimeElapsedCommand)
    CPP2JSON_BASES(LedgerCommand)
public:
    SandboxTimeElapsedCommand() : LedgerCommand(0, COMMAND_ID) {}
    explicit SandboxTimeElapsedCommand(uint32_t modelID) : LedgerCommand(modelID, COMMAND_ID) {}
private:
    bool Execute(std::shared_ptr<LedgerModel>, uint64_t, int64_t) override { return true; }
};

// Debug-only command. A production server must refuse it.
class SandboxCheatSetCoinsCommand : public LedgerCommand
{
    SANDBOX_COMMAND_BOILERPLATE(SandboxCheatSetCoinsCommand)
    CPP2JSON_BASES(LedgerCommand)
    CPP2JSON_FIELDS(m_coins)
public:
    SandboxCheatSetCoinsCommand() : LedgerCommand(0, COMMAND_ID), m_coins(0) {}
    SandboxCheatSetCoinsCommand(uint32_t modelID, int64_t coins) : LedgerCommand(modelID, COMMAND_ID), m_coins(coins) {}
private:
    bool Execute(std::shared_ptr<LedgerModel> model, uint64_t, int64_t) override
    {
        SandboxModel* m = Cast(model);
        if (!m) return false;
        m->CheatSetCoins(m_coins);
        return true;
    }
    int64_t m_coins;
};

namespace sandbox
{
    // Builds a command from untrusted JSON. Returns nullptr and sets error on any problem.
    std::shared_ptr<LedgerCommand> CreateCommandFromJson(const std::string& json, std::string& error);

    bool IsCheatCommand(const std::string& commandID);
}

#endif
