#ifndef SANDBOX_MODEL_H
#define SANDBOX_MODEL_H

#include "ledger/LedgerModel.h"
#include <map>
#include <string>
#include <vector>
#include <memory>
#include "ledger/DeterministicFixed.h"

// Sample "player" model. Same pattern as GamePlayerModel: mutators are public, but clients only
// ever hold std::shared_ptr<const SandboxModel>, so only commands (which receive the non-const
// model from LedgerManager) can call them. All state is integer based and the RNG is
// self-contained (splitmix64), so results are identical on every platform / stdlib.
class SandboxModel : public LedgerModel, public std::enable_shared_from_this<SandboxModel>
{
public:
    static constexpr int64_t  MaxCoins = 1000000000000LL;
    static constexpr uint32_t MaxBet = 1000;
    static constexpr uint64_t RewardCooldownSeconds = 3600;
    static constexpr size_t   MaxNameLength = 16;

    SandboxModel();
    ~SandboxModel();

    void InitialSetup(uint64_t seed, uint64_t timestamp);

    // ---- const API (what visuals may call) ----
    const std::string& GetPlayerName() const { return m_playerName; }
    int64_t  GetCoins() const { return m_coins; }
    uint64_t GetXP() const { return m_xp; }
    uint32_t GetLevel() const { return static_cast<uint32_t>(1 + m_xp / 10); }
    uint32_t GetRoundsPlayed() const { return m_roundsPlayed; }
    // Win-streak multiplier (deterministic fixed point, never float).
    det::Fixed GetCompound() const { return m_compound; }
    uint32_t GetWins() const { return m_wins; }
    uint64_t GetLastRewardTimestamp() const { return m_lastRewardTimestamp; }
    uint32_t GetItemCount(const std::string& item) const;
    bool HasReward(uint64_t now) const { return now >= m_lastRewardTimestamp && now - m_lastRewardTimestamp >= RewardCooldownSeconds; }
    static int64_t GetItemPrice(const std::string& item); // -1 when unknown

    // ---- mutating API (commands only) ----
    bool SetPlayerName(const std::string& name);
    bool PlayRound(uint32_t bet);
    bool PurchaseItem(const std::string& item);
    bool UseItem(const std::string& item);
    bool CollectReward(uint64_t now);
    void CheatSetCoins(int64_t coins);

    // Canonical state: ledger header, then the fields below in this order (std::map keeps items sorted).
    LEDGER_JSON_METHODS()

private:
    CPP2JSON_BASES(LedgerModel)
    CPP2JSON_FIELDS(m_playerName, m_coins, m_xp, m_roundsPlayed, m_wins, m_lastRewardTimestamp, m_rngState, m_compound, m_items)

    uint64_t nextRandom();
    int64_t  randomRange(int64_t minValue, int64_t maxValue);
    void     setCoins(int64_t coins);

    std::string m_playerName;
    int64_t  m_coins;
    uint64_t m_xp;
    uint32_t m_roundsPlayed;
    uint32_t m_wins;
    uint64_t m_lastRewardTimestamp;
    uint64_t m_rngState;
    det::Fixed m_compound;
    std::map<std::string, uint32_t> m_items;
};

#endif
