// Dump mode for the independent Python reference: reads "op a b" lines, prints raw results.
// Self-test mode (no args): known values + float-hazard demonstration.
#include "ledger/DeterministicFixed.h"
#include "ledger/DeterministicExpression.h"
#include <cfenv>
#include <cmath>
#include <cstdio>
#include <iostream>
#include <string>
#include <random>

using det::Fixed;

__attribute__((optnone)) static double compoundDouble(int steps)
{
    volatile double v = 1.0, step = 1.0125, third = 3.0;
    for (int i = 0; i < steps; ++i) { v = v * step; v = v / third * third; v = v + 0.1; v = v * 0.999; }
    return v;
}
static int64_t compoundFixed(int steps)
{
    Fixed v = Fixed::One(), step = Fixed::FromRatio(10125, 10000), third = Fixed::FromInt(3), tenth = Fixed::FromRatio(1, 10), k = Fixed::FromRatio(999, 1000);
    for (int i = 0; i < steps; ++i) { v = v * step; v = v / third * third; v = v + tenth; v = v * k; }
    return v.Raw();
}

int main(int argc, char**)
{
    if (argc > 1)
    {
        std::string op; long long a, b;
        while (std::cin >> op >> a >> b)
        {
            Fixed x = Fixed::FromRaw(a), y = Fixed::FromRaw(b);
            long long r = 0;
            if (op == "add") r = (x + y).Raw();
            else if (op == "sub") r = (x - y).Raw();
            else if (op == "mul") r = (x * y).Raw();
            else if (op == "div") r = (x / y).Raw();
            else if (op == "log2") r = Fixed::Log2(x).Raw();
            else if (op == "sqrt") r = Fixed::Sqrt(x).Raw();
            else if (op == "pow") r = Fixed::Pow(x, static_cast<uint32_t>(b)).Raw();
            std::printf("%lld\n", r);
        }
        return 0;
    }

    int failed = 0;
    auto check = [&](bool c, const char* what) { if (!c) { failed++; std::printf("FAIL: %s\n", what); } };

    check(Fixed::FromRatio(1, 2).Raw() == (1LL << 31), "1/2");
    check((Fixed::FromInt(3) * Fixed::FromInt(4)) == Fixed::FromInt(12), "3*4");
    check(Fixed::Sqrt(Fixed::FromInt(4)) == Fixed::FromInt(2), "sqrt 4");
    check(Fixed::Sqrt(Fixed::FromInt(2)).Raw() == 6074000999LL, "sqrt 2 = 1.41421356...");
    check(Fixed::Max() + Fixed::One() == Fixed::Max(), "saturating add");
    check(Fixed::FromInt(1) / Fixed() == Fixed::Max(), "div by zero");
    check(Fixed::FromRatio(-7, 2).Floor() == -4, "floor negative");

    check(Fixed::FromRatio(-7, 2).Trunc() == -3 && Fixed::FromRatio(7, 2).Trunc() == 3 && Fixed::Min().Trunc() == -(1LL << 31), "trunc toward zero");
    check(Fixed::FromDouble(1.5).Raw() == (3LL << 31) && Fixed::FromDouble(-0.25).Raw() == -(1LL << 30), "FromDouble exact values");
    check(Fixed::FromDouble(1e30) == Fixed::Max() && Fixed::FromDouble(-1e30) == Fixed::Min() && Fixed::FromDouble(NAN) == Fixed(), "FromDouble saturation/NaN");
    check(std::fabs(Fixed::FromDouble(123.456).ToDouble() - 123.456) < 1e-9, "ToDouble round trip");

    // Prize formulas exactly as shipped in GameModelSetup.json, plus the evaluator's grammar and limits.
    {
        det::Expression::Variables v;
        Fixed r;
        const char* constants[] = { "10", "20", "25", "35", "50", "60" };
        for (const char* c : constants) { check(det::Expression::Evaluate(c, v, r) && r == Fixed::FromInt(atoi(c)), "constant formula"); }
        for (int mult : { 10, 20, 25, 35, 50, 60 })
            for (int diff = 0; diff <= 300; ++diff)
            {
                v["movesDiff"] = Fixed::FromInt(diff); v["level"] = Fixed::FromInt(7);
                check(det::Expression::Evaluate("movesDiff*" + std::to_string(mult), v, r) && r == Fixed::FromInt((int64_t)diff * mult), "movesDiff*N formula");
            }
        v["level"] = Fixed::FromInt(5);
        auto ev = [&](const char* t, int64_t raw) { Fixed x; return det::Expression::Evaluate(t, v, x) && x.Raw() == raw; };
        check(ev("2 + 3 * 4", Fixed::FromInt(14).Raw()), "precedence");
        check(ev("(2 + 3) * 4", Fixed::FromInt(20).Raw()), "parentheses");
        check(ev("-level + 10", Fixed::FromInt(5).Raw()), "unary minus + variable");
        check(ev("level * 1.5", Fixed::FromRatio(15, 2).Raw()), "decimal literal");
        check(ev("floor(level / 2)", Fixed::FromInt(2).Raw()), "floor");
        check(ev("max(level, 9) - min(level, 9)", Fixed::FromInt(4).Raw()), "min/max");
        check(ev("sqrt(16) + abs(-3)", Fixed::FromInt(7).Raw()), "sqrt/abs");
        check(ev("log2(8)", Fixed::FromInt(3).Raw()) && ev("log2(1)", 0) && ev("log2(0.5)", -Fixed::FromInt(1).Raw()), "log2 exact powers");
        const char* bad[] = { "", "1 +", "(1", "1)", "foo", "level(", "sqrt()", "sqrt(1,2)", "1..2", "5 5", "log2", "min(1)", "$" };
        for (const char* b : bad) { Fixed x; check(!det::Expression::Evaluate(b, v, x), b); }
        Fixed x;
        check(!det::Expression::Evaluate(std::string(100, '(') + "1" + std::string(100, ')'), v, x), "nesting limit");
        check(!det::Expression::Evaluate(std::string(300, '1'), v, x), "length limit");
        check(det::Expression::Evaluate("1/0", v, x) && x == Fixed::Max(), "division by zero is defined");
    }

    // Game bomb area: previous float algorithm vs the fixed-point rewrite must select the same cells
    // for every radius used in data files (quarter steps) on every position of a 12x12 grid.
    {
        int different = 0, total = 0;
        for (int q = 1; q <= 20; ++q)
        {
            const float radiusF = static_cast<float>(q) * 0.25f;
            const Fixed radius = Fixed::FromDouble(radiusF);
            for (int cx = 0; cx < 12; ++cx) for (int cy = 0; cy < 12; ++cy) for (int i = 0; i < 12; ++i) for (int j = 0; j < 12; ++j)
            {
                float dx = (float)i - (float)cx, dy = (float)j - (float)cy;
                bool oldHit = dx * dx + dy * dy <= radiusF * radiusF;
                bool newHit = Fixed::FromInt((int64_t)(i - cx) * (i - cx) + (int64_t)(j - cy) * (j - cy)) <= radius * radius;
                bool oldIn = (int)((float)cx - radiusF) <= i && i <= (int)((float)cx + radiusF);
                bool newIn = (int)(Fixed::FromInt(cx) - radius).Trunc() <= i && i <= (int)(Fixed::FromInt(cx) + radius).Trunc();
                total++; if (oldHit != newHit || oldIn != newIn) different++;
            }
        }
        std::printf("bomb area: old float vs fixed point differ in %d of %d cell checks\n", different, total);
        check(different == 0, "bomb area equivalence");
    }

    // Hazard demonstration: the SAME double expression, same machine, different results depending
    // on build/CPU behaviour (fused multiply-add vs separate multiply+add; rounding mode).
    std::mt19937_64 rng(1);
    std::uniform_real_distribution<double> dist(1.0, 2.0);
    int fmaDiffers = 0;
    for (int i = 0; i < 1000; ++i)
    {
        volatile double a = dist(rng), b = dist(rng), c = dist(rng);
        volatile double product = a * b;
        double separate = product + c;
        double fused = std::fma(a, b, c);
        if (separate != fused) fmaDiffers++;
    }
    std::printf("float hazard 1: a*b+c fused (FMA) vs separate differs in %d/1000 random inputs\n", fmaDiffers);
    check(fmaDiffers > 0, "fma demonstration");

    std::fesetround(FE_TONEAREST);
    double nearest = compoundDouble(2000);
    std::fesetround(FE_UPWARD);
    double upward = compoundDouble(2000);
    std::fesetround(FE_TONEAREST);
    std::printf("float hazard 2: 2000-step double chain, round-to-nearest=%.17g vs round-up=%.17g (%s)\n", nearest, upward, nearest == upward ? "same" : "DIFFERENT");
    check(nearest != upward, "rounding-mode demonstration");

    std::fesetround(FE_TONEAREST);
    int64_t f1 = compoundFixed(2000);
    std::fesetround(FE_UPWARD);
    int64_t f2 = compoundFixed(2000);
    std::fesetround(FE_TONEAREST);
    std::printf("fixed point    : same chain under both rounding modes raw=%lld vs raw=%lld (%s)\n", (long long)f1, (long long)f2, f1 == f2 ? "IDENTICAL" : "DIFFERENT");
    check(f1 == f2, "fixed point independent of fp rounding mode");

    std::printf("%s\n", failed ? "fixed self-test: FAILED" : "fixed self-test: ok");
    return failed ? 1 : 0;
}
