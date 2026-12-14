#include "SandboxModel.h"
#include "SandboxNotifications.h"
#include <algorithm>

SandboxModel::SandboxModel()
    : m_coins(0), m_xp(0), m_roundsPlayed(0), m_wins(0), m_lastRewardTimestamp(0), m_rngState(0), m_compound(det::Fixed::One())
{
}

SandboxModel::~SandboxModel() {}

void SandboxModel::InitialSetup(uint64_t seed, uint64_t timestamp)
{
    m_rngState = seed;
    m_coins = 500;
    m_playerName = "player";
    SetTimestamp(timestamp);
    m_lastRewardTimestamp = timestamp;
}

uint32_t SandboxModel::GetItemCount(const std::string& item) const
{
    auto it = m_items.find(item);
    return it == m_items.end() ? 0 : it->second;
}

int64_t SandboxModel::GetItemPrice(const std::string& item)
{
    if (item == "potion") return 50;
    if (item == "shield") return 120;
    if (item == "bomb")   return 200;
    return -1;
}

uint64_t SandboxModel::nextRandom()
{
    // splitmix64: fully specified, no libstd dependency.
    m_rngState += 0x9E3779B97F4A7C15ULL;
    uint64_t z = m_rngState;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

int64_t SandboxModel::randomRange(int64_t minValue, int64_t maxValue)
{
    if (maxValue <= minValue) return minValue;
    uint64_t span = static_cast<uint64_t>(maxValue - minValue) + 1;
    return minValue + static_cast<int64_t>(nextRandom() % span);
}

void SandboxModel::setCoins(int64_t coins)
{
    coins = std::max<int64_t>(0, std::min<int64_t>(coins, MaxCoins));
    if (coins == m_coins) return;
    int64_t old = m_coins;
    m_coins = coins;
    NotifyClients(SandboxCoinsChangedNotification::NotificationID,
                  std::make_shared<SandboxCoinsChangedNotification>(shared_from_this(), old, coins));
}

bool SandboxModel::SetPlayerName(const std::string& name)
{
    if (name.empty() || name.size() > MaxNameLength) return false;
    for (unsigned char c : name)
    {
        bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
        if (!ok) return false;
    }
    m_playerName = name;
    return true;
}

bool SandboxModel::PlayRound(uint32_t bet)
{
    if (bet == 0 || bet > MaxBet || static_cast<int64_t>(bet) > m_coins) return false;

    bool won = randomRange(0, 99) < 45;
    m_roundsPlayed++;
    m_xp++;
    if (won) m_wins++;

    // Payout scales with a compounding multiplier. Only fixed-point math is used here, so the
    // result is bit-identical on every platform (a double would not be).
    static const det::Fixed step = det::Fixed::FromRatio(10125, 10000); // 1.0125
    static const det::Fixed lo = det::Fixed::FromRatio(1, 2), hi = det::Fixed::FromInt(4);
    int64_t payout = (det::Fixed::FromInt(bet) * m_compound).Floor();
    m_compound = det::Fixed::Clamp(won ? m_compound * step : m_compound / step, lo, hi);
    setCoins(m_coins + (won ? payout : -static_cast<int64_t>(bet)));
    NotifyClients(SandboxRoundPlayedNotification::NotificationID,
                  std::make_shared<SandboxRoundPlayedNotification>(shared_from_this(), won, bet));
    return true;
}

bool SandboxModel::PurchaseItem(const std::string& item)
{
    int64_t price = GetItemPrice(item);
    if (price < 0 || price > m_coins) return false;
    if (m_items[item] == 0xFFFFFFFFu) return false;

    setCoins(m_coins - price);
    m_items[item]++;
    NotifyClients(SandboxItemChangedNotification::NotificationID,
                  std::make_shared<SandboxItemChangedNotification>(shared_from_this(), item, true));
    return true;
}

bool SandboxModel::UseItem(const std::string& item)
{
    auto it = m_items.find(item);
    if (it == m_items.end() || it->second == 0) return false;

    if (--it->second == 0) m_items.erase(it); // never keep zero entries: canonical state
    m_xp += 5;
    NotifyClients(SandboxItemChangedNotification::NotificationID,
                  std::make_shared<SandboxItemChangedNotification>(shared_from_this(), item, false));
    return true;
}

bool SandboxModel::CollectReward(uint64_t now)
{
    if (!HasReward(now)) return false;

    int64_t amount = randomRange(10, 50) + det::Fixed::Sqrt(det::Fixed::FromInt(static_cast<int64_t>(m_xp))).Floor();
    m_lastRewardTimestamp = now;
    setCoins(m_coins + amount);
    NotifyClients(SandboxRewardCollectedNotification::NotificationID,
                  std::make_shared<SandboxRewardCollectedNotification>(shared_from_this(), amount));
    return true;
}

void SandboxModel::CheatSetCoins(int64_t coins)
{
    setCoins(coins);
}
