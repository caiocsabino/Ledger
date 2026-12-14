#include "SandboxSim.h"
using namespace sandbox;

// EXPECTED: compile error -- notification exposes const model only
void f(std::shared_ptr<const SandboxModel> m, std::shared_ptr<const LedgerNotification> n, LedgerManager& mgr, ClientLedger& ledger, std::shared_ptr<LedgerModel> base, std::shared_ptr<LedgerCommand> cmd)
{
    n->GetModel()->SetModelID(1);
}
