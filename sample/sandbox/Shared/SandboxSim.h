#ifndef SANDBOX_SIM_H
#define SANDBOX_SIM_H

// Random "player behaviour" generator shared by the console client and the stress tests.
// Uses det::Random (not std::uniform_int_distribution, whose output differs between standard
// libraries), so the same seed produces the same commands -- and the same golden state -- everywhere.

#include "SandboxCommands.h"
#include "SandboxSync.h"
#include "ledger/DeterministicRandom.h"
#include <utility>
#include <vector>

namespace sandbox
{
    class PlayerSim
    {
    public:
        // maxStepSeconds: how far the (simulated) clock may advance per action.
        explicit PlayerSim(uint32_t seed, uint64_t startTime, uint32_t maxStepSeconds = 2400) : m_rng(seed), m_time(startTime), m_maxStep(maxStepSeconds) {}

        uint64_t Now() const { return m_time; }
        void Advance(uint64_t seconds) { m_time += seconds; }

        // Executes one random command (valid most of the time, deliberately invalid sometimes).
        bool Step(ClientLedger& ledger)
        {
            const uint32_t modelID = ledger.ModelID();
            std::shared_ptr<const SandboxModel> view = ledger.View();
            m_time += pick(0, m_maxStep);

            static const char* items[] = { "potion", "shield", "bomb", "bogus" };
            std::shared_ptr<LedgerCommand> cmd;
            switch (pick(0, 9))
            {
                case 0: case 1: case 2: case 3:
                {
                    uint32_t maxBet = static_cast<uint32_t>(std::max<int64_t>(1, std::min<int64_t>(view->GetCoins(), 300)));
                    uint32_t bet = pick(0, 20) == 0 ? pick(0, 5000) : static_cast<uint32_t>(pick(1, maxBet));
                    cmd = std::make_shared<SandboxPlayRoundCommand>(modelID, bet);
                    break;
                }
                case 4: case 5: cmd = std::make_shared<SandboxPurchaseItemCommand>(modelID, items[pick(0, 3)]); break;
                case 6: cmd = std::make_shared<SandboxUseItemCommand>(modelID, items[pick(0, 3)]); break;
                case 7: cmd = std::make_shared<SandboxCollectRewardCommand>(modelID); break;
                case 8: cmd = std::make_shared<SandboxSetNameCommand>(modelID, pick(0, 4) == 0 ? "bad name!" : "name" + std::to_string(pick(0, 99999))); break;
                default: cmd = std::make_shared<SandboxTimeElapsedCommand>(modelID); break;
            }
            return ledger.Issue(cmd, m_time);
        }

        void RunBatch(ClientLedger& ledger, int count)
        {
            for (int i = 0; i < count; ++i) Step(ledger);
            ledger.Seal();
        }

        uint32_t pick(uint32_t lo, uint32_t hi) { return static_cast<uint32_t>(m_rng.NextInt(static_cast<int32_t>(lo), static_cast<int32_t>(hi))); }
        det::Random& rng() { return m_rng; }

        // Deterministic Fisher-Yates (std::shuffle's algorithm is implementation defined).
        template <class T>
        void Shuffle(std::vector<T>& v)
        {
            for (size_t i = v.size(); i > 1; --i) std::swap(v[i - 1], v[pick(0, static_cast<uint32_t>(i - 1))]);
        }

    private:
        det::Random m_rng;
        uint64_t m_time;
        uint32_t m_maxStep;
    };
}

#endif
