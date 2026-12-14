#include "SandboxSim.h"
using namespace sandbox;

// EXPECTED: compile error -- const view cannot become a mutable model
void f(std::shared_ptr<const SandboxModel> m, std::shared_ptr<const LedgerNotification> n, LedgerManager& mgr, ClientLedger& ledger, std::shared_ptr<LedgerModel> base, std::shared_ptr<LedgerCommand> cmd)
{
    std::shared_ptr<SandboxModel> mutableModel = ledger.View(); (void)mutableModel;
}
