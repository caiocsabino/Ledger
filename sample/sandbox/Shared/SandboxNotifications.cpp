#include "SandboxNotifications.h"
#include <cstdio>

const std::string SandboxCoinsChangedNotification::NotificationID = "SandboxCoinsChanged";
const std::string SandboxRoundPlayedNotification::NotificationID = "SandboxRoundPlayed";
const std::string SandboxItemChangedNotification::NotificationID = "SandboxItemChanged";
const std::string SandboxRewardCollectedNotification::NotificationID = "SandboxRewardCollected";

void SandboxNotificationRecorder::OnLedgerEvent(const std::string& id, std::shared_ptr<const LedgerNotification> n)
{
    std::string desc = id;
    if (id == SandboxCoinsChangedNotification::NotificationID)
    {
        auto c = std::static_pointer_cast<const SandboxCoinsChangedNotification>(n);
        desc += ":" + std::to_string(c->GetOldCoins()) + ">" + std::to_string(c->GetNewCoins());
    }
    else if (id == SandboxRoundPlayedNotification::NotificationID)
    {
        auto c = std::static_pointer_cast<const SandboxRoundPlayedNotification>(n);
        desc += std::string(":") + (c->IsWin() ? "win" : "loss") + ":" + std::to_string(c->GetBet());
    }
    else if (id == SandboxItemChangedNotification::NotificationID)
    {
        auto c = std::static_pointer_cast<const SandboxItemChangedNotification>(n);
        desc += ":" + c->GetItem() + (c->WasPurchased() ? ":bought" : ":used");
    }
    else if (id == SandboxRewardCollectedNotification::NotificationID)
    {
        auto c = std::static_pointer_cast<const SandboxRewardCollectedNotification>(n);
        desc += ":" + std::to_string(c->GetAmount());
    }

    for (unsigned char ch : desc) { m_hash ^= ch; m_hash *= 1099511628211ULL; }
    m_hash ^= 0xFF; m_hash *= 1099511628211ULL;
    m_count++;
    if (m_print) std::printf("    [view] %s\n", desc.c_str());
}
