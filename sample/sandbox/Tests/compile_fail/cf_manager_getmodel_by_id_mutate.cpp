#include "SandboxSim.h"
using namespace sandbox;

// EXPECTED: compile error -- manager hands out const model only (by id)
void f(std::shared_ptr<const SandboxModel> m, std::shared_ptr<const LedgerNotification> n, LedgerManager& mgr, ClientLedger& ledger, std::shared_ptr<LedgerModel> base, std::shared_ptr<LedgerCommand> cmd)
{
    mgr.GetModel(1u)->SetTimestamp(3);
}
