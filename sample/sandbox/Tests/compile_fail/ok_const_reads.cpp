#include "SandboxSim.h"
using namespace sandbox;

// EXPECTED: compiles (control: everything a visual is allowed to do)
void f(std::shared_ptr<const SandboxModel> m, SandboxNotificationRecorder* l)
{
    (void)m->GetCoins(); (void)m->GetXP(); (void)m->GetItemCount("potion"); (void)m->GetPlayerName(); (void)m->HasReward(1);
    (void)m->GetTimestamp(); (void)m->GetTotalCommandsExecuted(); m->AddListener(l);
}
