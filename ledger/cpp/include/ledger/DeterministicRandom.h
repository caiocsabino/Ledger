#ifndef DETERMINISTIC_RANDOM_H
#define DETERMINISTIC_RANDOM_H

// Deterministic random numbers for model code: identical sequences on every compiler, standard
// library and CPU.
//
//  * The engine is MT19937 (std::mt19937). Its output is fully specified by the C++ standard.
//  * std::uniform_int_distribution and friends are NOT used: their algorithms are implementation
//    defined (libc++, libstdc++ and MSVC give different values). Ranges are mapped with plain
//    integer math: min + raw % (max - min + 1), computed in 64 bits.
//  * The whole state is (seed, drawsSinceSeed). Restore() rebuilds the engine by replaying the
//    draws, and every `reseedEvery` draws the generator reseeds itself from its own output, so a
//    restore never replays more than reseedEvery values. reseedEvery == 0 never reseeds.
//
// Serialised through cpp2json as {"seed","drawn","reseedEvery"} (adapter in ledger/LedgerJson.h).
// Reference implementation for other languages: sample/sandbox/Tests/random/reference_random.py.

#include <cstdint>
#include <random>

namespace det
{
    class Random
    {
    public:
        static const uint32_t DefaultReseedEvery = 1024;

        Random() : m_seed(0), m_drawn(0), m_reseedEvery(DefaultReseedEvery), m_engine(0) {}

        explicit Random(uint32_t seed, uint32_t reseedEvery = DefaultReseedEvery)
            : m_seed(seed), m_drawn(0), m_reseedEvery(reseedEvery), m_engine(seed)
        {
        }

        // Starts a fresh sequence.
        void Seed(uint32_t seed)
        {
            m_seed = seed;
            m_drawn = 0;
            m_engine.seed(seed);
        }

        // Rebuilds the exact generator state saved with GetSeed() / GetDrawn() / GetReseedEvery().
        // Returns false (and leaves the generator seeded with `seed`) when drawn is not consistent.
        bool Restore(uint32_t seed, uint32_t drawn, uint32_t reseedEvery)
        {
            m_reseedEvery = reseedEvery;
            Seed(seed);
            if (reseedEvery != 0 && drawn >= reseedEvery) return false;
            for (uint32_t i = 0; i < drawn; ++i) m_engine();
            m_drawn = drawn;
            return true;
        }

        // Uniform 32-bit value.
        uint32_t NextUint32()
        {
            const uint32_t value = static_cast<uint32_t>(m_engine());
            ++m_drawn;
            if (m_reseedEvery != 0 && m_drawn >= m_reseedEvery) Seed(static_cast<uint32_t>(m_engine()));
            return value;
        }

        // Value in [minValue, maxValue] (inclusive). Returns minValue when maxValue <= minValue.
        int32_t NextInt(int32_t minValue, int32_t maxValue)
        {
            if (maxValue <= minValue) return minValue;
            const uint64_t span = static_cast<uint64_t>(static_cast<int64_t>(maxValue) - static_cast<int64_t>(minValue)) + 1; // <= 2^32
            return static_cast<int32_t>(static_cast<int64_t>(minValue) + static_cast<int64_t>(NextUint32() % span));
        }

        // True with probability numerator / denominator (integer math only).
        bool Chance(uint32_t numerator, uint32_t denominator)
        {
            if (denominator == 0) return false;
            return NextUint32() % denominator < numerator;
        }

        uint32_t GetSeed() const { return m_seed; }
        uint32_t GetDrawn() const { return m_drawn; }
        uint32_t GetReseedEvery() const { return m_reseedEvery; }

    private:
        uint32_t m_seed;
        uint32_t m_drawn;
        uint32_t m_reseedEvery;
        std::mt19937 m_engine;
    };
}

#endif
