#ifndef LEDGER_COMMAND_REGISTRY_H
#define LEDGER_COMMAND_REGISTRY_H

#include "ledger/LedgerCommand.h"
#include "ledger/LedgerJson.h"

#include <functional>
#include <map>
#include <memory>
#include <string>

// Creates commands from their JSON by command ID, so a binary can replay a list of commands.
// A game registers each command it can receive once, after the class:
//     LEDGER_REGISTER_COMMAND(MyCommand)        (MyCommand needs a COMMAND_ID and a default constructor)
// Loading is strict: a missing, unknown or mistyped field rejects the command.
namespace ledger
{
    using CommandFactory = std::function<std::shared_ptr<LedgerCommand>(const std::string& json, std::string* error)>;

    inline std::map<std::string, CommandFactory>& CommandRegistry()
    {
        static std::map<std::string, CommandFactory> registry;
        return registry;
    }

    template <class T>
    struct CommandRegistrar
    {
        CommandRegistrar()
        {
            CommandRegistry()[T::COMMAND_ID] = [](const std::string& json, std::string* error) -> std::shared_ptr<LedgerCommand>
            {
                auto command = std::make_shared<T>();
                if (!LoadStrict(json, *command, error)) return nullptr;
                return command;
            };
        }
    };

    // Returns nullptr (and sets error) for an unknown command ID or invalid fields.
    inline std::shared_ptr<LedgerCommand> CreateCommand(const std::string& commandID, const std::string& json, std::string* error)
    {
        auto it = CommandRegistry().find(commandID);
        if (it == CommandRegistry().end())
        {
            if (error) *error = "unknown command " + commandID;
            return nullptr;
        }
        auto command = it->second(json, error);
        if (command != nullptr && command->GetCommandID() != commandID)
        {
            if (error) *error = "command ID changed while loading";
            return nullptr;
        }
        return command;
    }
}

#define LEDGER_REGISTER_COMMAND(ClassName) inline ::ledger::CommandRegistrar<ClassName> s_ledgerRegistrar_##ClassName;

#endif
