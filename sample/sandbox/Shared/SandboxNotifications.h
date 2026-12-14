#ifndef SANDBOX_NOTIFICATIONS_H
#define SANDBOX_NOTIFICATIONS_H

#include "ledger/LedgerNotification.h"
#include "ledger/LedgerNotificationListener.h"
#include <string>
#include <cstdint>

class SandboxModel;

class SandboxCoinsChangedNotification : public LedgerNotification
{
public:
    SandboxCoinsChangedNotification(std::shared_ptr<const LedgerModel> model, int64_t oldCoins, int64_t newCoins)
        : LedgerNotification(NotificationID, model), m_old(oldCoins), m_new(newCoins) {}
    int64_t GetOldCoins() const { return m_old; }
    int64_t GetNewCoins() const { return m_new; }
    static const std::string NotificationID;
private:
    int64_t m_old, m_new;
};

class SandboxRoundPlayedNotification : public LedgerNotification
{
public:
    SandboxRoundPlayedNotification(std::shared_ptr<const LedgerModel> model, bool won, uint32_t bet)
        : LedgerNotification(NotificationID, model), m_won(won), m_bet(bet) {}
    bool IsWin() const { return m_won; }
    uint32_t GetBet() const { return m_bet; }
    static const std::string NotificationID;
private:
    bool m_won;
    uint32_t m_bet;
};

class SandboxItemChangedNotification : public LedgerNotification
{
public:
    SandboxItemChangedNotification(std::shared_ptr<const LedgerModel> model, const std::string& item, bool purchased)
        : LedgerNotification(NotificationID, model), m_item(item), m_purchased(purchased) {}
    const std::string& GetItem() const { return m_item; }
    bool WasPurchased() const { return m_purchased; }
    static const std::string NotificationID;
private:
    std::string m_item;
    bool m_purchased;
};

class SandboxRewardCollectedNotification : public LedgerNotification
{
public:
    SandboxRewardCollectedNotification(std::shared_ptr<const LedgerModel> model, int64_t amount)
        : LedgerNotification(NotificationID, model), m_amount(amount) {}
    int64_t GetAmount() const { return m_amount; }
    static const std::string NotificationID;
private:
    int64_t m_amount;
};

// Stand-in for "visuals": only sees const notifications. Hashes everything it observes so that
// client and server can prove they emitted the same notification stream.
class SandboxNotificationRecorder : public LedgerNotificationListener
{
public:
    SandboxNotificationRecorder() : m_hash(1469598103934665603ULL), m_count(0), m_print(false) {}
    virtual ~SandboxNotificationRecorder() {}

    void OnLedgerEvent(const std::string& ledgerEventID, std::shared_ptr<const LedgerNotification> notification) override;

    uint64_t GetHash() const { return m_hash; }
    uint64_t GetCount() const { return m_count; }
    void SetPrint(bool print) { m_print = print; }

private:
    uint64_t m_hash;
    uint64_t m_count;
    bool m_print;
};

#endif
