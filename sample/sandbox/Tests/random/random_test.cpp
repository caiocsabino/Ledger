// Verifies det::Random (cpp/include/ledger/DeterministicRandom.h) against an independent reference
// (reference_random.py), and checks save/restore (replay) consistency across reseed boundaries.
//   random_test                                   self test
//   random_test <seed> <count> <min> <max> <reseedEvery>   dump mode for the Python reference
#include "ledger/DeterministicRandom.h"
#include "ledger/LedgerJson.h"
#include <climits>
#include <cstdio>
#include <cstdlib>

int main(int argc, char** argv)
{
    if (argc > 1)
    {
        if (argc != 6) { std::fprintf(stderr, "usage: random_test seed count min max reseedEvery\n"); return 2; }
        det::Random r(static_cast<uint32_t>(std::strtoll(argv[1], nullptr, 10)), static_cast<uint32_t>(std::strtoul(argv[5], nullptr, 10)));
        const int n = std::atoi(argv[2]);
        const int32_t lo = std::atoi(argv[3]), hi = std::atoi(argv[4]);
        for (int i = 0; i < n; ++i) std::printf("%d\n", r.NextInt(lo, hi));
        return 0;
    }

    int failed = 0;
    auto check = [&](bool c, const char* what) { if (!c) { failed++; std::printf("FAIL: %s\n", what); } };

    // Save/restore at every point, including across several reseeds (reseedEvery = 50).
    det::Random live(12345, 50);
    for (int i = 0; i < 400; ++i)
    {
        det::Random a, b;
        check(a.Restore(live.GetSeed(), live.GetDrawn(), live.GetReseedEvery()), "restore accepted");
        b.Restore(live.GetSeed(), live.GetDrawn(), live.GetReseedEvery());
        bool same = true;
        for (int k = 0; k < 5; ++k) same = same && a.NextInt(0, 1000) == b.NextInt(0, 1000);
        check(same, "restored generators diverged");

        det::Random c;
        c.Restore(live.GetSeed(), live.GetDrawn(), live.GetReseedEvery());
        const int32_t x = live.NextInt(0, 1000);
        check(c.NextInt(0, 1000) == x, "restored generator disagrees with live one");
    }
    check(live.GetDrawn() < 50, "reseed keeps the replay window bounded");

    // JSON round trip (what a model stores) continues the same sequence.
    {
        det::Random r(777, 64);
        for (int i = 0; i < 100; ++i) r.NextUint32();
        const std::string json = cpp2json::to_json(r);
        det::Random back = cpp2json::from_json<det::Random>(json);
        bool same = true;
        for (int i = 0; i < 300; ++i) same = same && r.NextUint32() == back.NextUint32();
        check(same, "json round trip continues the sequence");
        det::Random bad;
        check(!cpp2json::try_from_json("{\"seed\":1,\"drawn\":64,\"reseedEvery\":64}", bad), "inconsistent state rejected");
        check(!cpp2json::try_from_json("{\"seed\":-1,\"drawn\":0,\"reseedEvery\":64}", bad), "negative seed rejected");
    }

    // Edge cases that used to be undefined behaviour / division by zero.
    det::Random e(static_cast<uint32_t>(INT_MIN));
    for (int i = 0; i < 200; ++i) { e.NextInt(5, 3); e.NextInt(7, 7); e.NextInt(INT_MIN, INT_MAX); }
    check(e.NextInt(10, 10) == 10, "degenerate range");
    check(e.NextInt(5, 3) == 5, "inverted range returns min");
    det::Random f(static_cast<uint32_t>(-1));
    for (int i = 0; i < 500; ++i) { int v = f.NextInt(-3, 3); check(v >= -3 && v <= 3, "range bounds"); }
    check(!f.Chance(1, 0) && f.Chance(1, 1), "chance edge cases");

    std::printf("%s\n", failed ? "random: FAILED" : "random: ok");
    return failed ? 1 : 0;
}
