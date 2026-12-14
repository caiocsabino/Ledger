#ifndef DETERMINISTIC_FIXED_H
#define DETERMINISTIC_FIXED_H

// Deterministic Q32.32 fixed-point number (value = raw / 2^32).
//
// Why: float/double results differ between platforms/builds (FMA contraction, x87 extended
// precision, -ffast-math, rounding mode, libm differences for sin/exp/log/pow). This type uses
// integer arithmetic only, so every compiler and CPU produces bit-identical results.
//
// Rules (identical everywhere, documented so other languages can reimplement them):
//  * + and - saturate at INT64_MIN/INT64_MAX raw.
//  * * and / truncate toward zero and saturate on overflow.
//  * x / 0 returns saturated max (x > 0), min (x < 0) or 0 (x == 0).
//  * Sqrt(x) = floor(sqrt(x)) of the exact value, 0 for x <= 0.
//  * Never construct from float/double in model code; use FromInt / FromRatio / FromRaw.
//  * Range about +-2.1e9, resolution 2.3e-10.
//
// No 128-bit compiler type is used (MSVC friendly): the 128-bit helper below is plain uint64 math.

#include <cmath>
#include <cstdint>
#include <string>

namespace det
{
    namespace detail
    {
        struct U128
        {
            uint64_t hi, lo;
            U128(uint64_t h = 0, uint64_t l = 0) : hi(h), lo(l) {}
            bool operator>=(const U128& o) const { return hi > o.hi || (hi == o.hi && lo >= o.lo); }
            bool operator>(const U128& o) const { return hi > o.hi || (hi == o.hi && lo > o.lo); }
            U128 operator+(const U128& o) const { U128 r(hi + o.hi, lo + o.lo); if (r.lo < lo) r.hi++; return r; }
            U128 operator-(const U128& o) const { U128 r(hi - o.hi, lo - o.lo); if (lo < o.lo) r.hi--; return r; }
            U128 shl(unsigned n) const { if (n == 0) return *this; if (n >= 64) return U128(lo << (n - 64), 0); return U128((hi << n) | (lo >> (64 - n)), lo << n); }
            U128 shr(unsigned n) const { if (n == 0) return *this; if (n >= 64) return U128(0, hi >> (n - 64)); return U128(hi >> n, (lo >> n) | (hi << (64 - n))); }
            bool bit(unsigned i) const { return i >= 64 ? ((hi >> (i - 64)) & 1) : ((lo >> i) & 1); }
        };

        inline U128 mul64(uint64_t a, uint64_t b)
        {
            const uint64_t a0 = a & 0xFFFFFFFFu, a1 = a >> 32, b0 = b & 0xFFFFFFFFu, b1 = b >> 32;
            const uint64_t p00 = a0 * b0, p01 = a0 * b1, p10 = a1 * b0, p11 = a1 * b1;
            const uint64_t mid = (p00 >> 32) + (p01 & 0xFFFFFFFFu) + (p10 & 0xFFFFFFFFu);
            return U128(p11 + (p01 >> 32) + (p10 >> 32) + (mid >> 32), (p00 & 0xFFFFFFFFu) | (mid << 32));
        }

        inline uint64_t magnitude(int64_t v) { return v < 0 ? (~static_cast<uint64_t>(v) + 1) : static_cast<uint64_t>(v); }

        // Applies sign and saturates. mag may be up to 2^64-1.
        inline int64_t signedSaturate(uint64_t mag, bool negative)
        {
            const uint64_t maxPos = static_cast<uint64_t>(INT64_MAX);
            if (negative) return mag > maxPos + 1 ? INT64_MIN : static_cast<int64_t>(~mag + 1);
            return mag > maxPos ? INT64_MAX : static_cast<int64_t>(mag);
        }
    }

    class Fixed
    {
    public:
        static const int FractionBits = 32;

        Fixed() : m_raw(0) {}

        static Fixed FromRaw(int64_t raw) { Fixed f; f.m_raw = raw; return f; }
        static Fixed FromInt(int64_t v)
        {
            const int64_t limit = INT64_MAX >> FractionBits;
            if (v > limit) return Max();
            if (v < -limit - 1) return Min();
            return FromRaw(static_cast<int64_t>(static_cast<uint64_t>(v) << FractionBits));
        }
        // Boundary conversion for DATA that was authored/stored as float/double (config files, legacy
        // saves). Deterministic: scaling by 2^32 is exact, llround rounds half away from zero.
        // Do not use it on results of float arithmetic performed inside the model.
        static Fixed FromDouble(double d)
        {
            if (d != d) return Fixed();
            const double scaled = std::ldexp(d, FractionBits);
            if (scaled >= 9223372036854775807.0) return Max();
            if (scaled <= -9223372036854775808.0) return Min();
            return FromRaw(static_cast<int64_t>(std::llround(scaled)));
        }
        // For display / analytics only (never feed it back into the model).
        double ToDouble() const { return std::ldexp(static_cast<double>(m_raw), -FractionBits); }

        // Exact rational constant, e.g. FromRatio(10125, 10000) == 1.0125 (truncated).
        static Fixed FromRatio(int64_t num, int64_t den) { return FromInt(num) / FromInt(den); }

        static Fixed Max() { return FromRaw(INT64_MAX); }
        static Fixed Min() { return FromRaw(INT64_MIN); }
        static Fixed One() { return FromInt(1); }

        int64_t Raw() const { return m_raw; }
        // Truncation toward zero (same as static_cast<int>(float)).
        int64_t Trunc() const { return m_raw < 0 ? -static_cast<int64_t>(detail::magnitude(m_raw) >> FractionBits) : (m_raw >> FractionBits); }
        // Floor toward negative infinity.
        int64_t Floor() const { return m_raw >> FractionBits; }

        friend Fixed operator+(Fixed a, Fixed b)
        {
            const uint64_t ua = static_cast<uint64_t>(a.m_raw), ub = static_cast<uint64_t>(b.m_raw), s = ua + ub;
            if (((ua ^ s) & (ub ^ s)) >> 63) return a.m_raw < 0 ? Min() : Max();
            return FromRaw(static_cast<int64_t>(s));
        }
        friend Fixed operator-(Fixed a, Fixed b)
        {
            const uint64_t ua = static_cast<uint64_t>(a.m_raw), ub = static_cast<uint64_t>(b.m_raw), d = ua - ub;
            if (((ua ^ ub) & (ua ^ d)) >> 63) return a.m_raw < 0 ? Min() : Max();
            return FromRaw(static_cast<int64_t>(d));
        }
        friend Fixed operator*(Fixed a, Fixed b)
        {
            using namespace detail;
            const bool neg = (a.m_raw < 0) != (b.m_raw < 0);
            const U128 p = mul64(magnitude(a.m_raw), magnitude(b.m_raw)).shr(FractionBits);
            if (p.hi != 0) return neg ? Min() : Max();
            return FromRaw(signedSaturate(p.lo, neg));
        }
        friend Fixed operator/(Fixed a, Fixed b)
        {
            using namespace detail;
            if (b.m_raw == 0) return a.m_raw > 0 ? Max() : (a.m_raw < 0 ? Min() : Fixed());
            const bool neg = (a.m_raw < 0) != (b.m_raw < 0);
            const uint64_t divisor = magnitude(b.m_raw);
            const U128 dividend = U128(0, magnitude(a.m_raw)).shl(FractionBits);
            U128 q(0, 0);
            uint64_t r = 0; // r < divisor <= 2^63, so r << 1 never overflows
            for (int i = 127; i >= 0; --i)
            {
                r = (r << 1) | (dividend.bit(static_cast<unsigned>(i)) ? 1u : 0u);
                if (r >= divisor) { r -= divisor; q = q + U128(0, 1).shl(static_cast<unsigned>(i)); }
            }
            if (q.hi != 0) return neg ? Min() : Max();
            return FromRaw(signedSaturate(q.lo, neg));
        }
        Fixed& operator+=(Fixed o) { return *this = *this + o; }
        Fixed& operator-=(Fixed o) { return *this = *this - o; }
        Fixed& operator*=(Fixed o) { return *this = *this * o; }
        Fixed& operator/=(Fixed o) { return *this = *this / o; }
        friend bool operator==(Fixed a, Fixed b) { return a.m_raw == b.m_raw; }
        friend bool operator!=(Fixed a, Fixed b) { return a.m_raw != b.m_raw; }
        friend bool operator<(Fixed a, Fixed b) { return a.m_raw < b.m_raw; }
        friend bool operator>(Fixed a, Fixed b) { return a.m_raw > b.m_raw; }
        friend bool operator<=(Fixed a, Fixed b) { return a.m_raw <= b.m_raw; }
        friend bool operator>=(Fixed a, Fixed b) { return a.m_raw >= b.m_raw; }

        static Fixed Clamp(Fixed v, Fixed lo, Fixed hi) { return v < lo ? lo : (v > hi ? hi : v); }

        // floor(sqrt(x)) computed exactly by the digit-by-digit method on a 96-bit value.
        static Fixed Sqrt(Fixed x)
        {
            using namespace detail;
            if (x.m_raw <= 0) return Fixed();
            U128 n = U128(0, static_cast<uint64_t>(x.m_raw)).shl(FractionBits);
            U128 res(0, 0), bit = U128(0, 1).shl(94);
            while (bit > n) bit = bit.shr(2);
            while (bit.hi != 0 || bit.lo != 0)
            {
                if (n >= res + bit) { n = n - (res + bit); res = res.shr(1) + bit; }
                else res = res.shr(1);
                bit = bit.shr(2);
            }
            return FromRaw(static_cast<int64_t>(res.lo));
        }

        // log2(x) for x > 0 (0 otherwise), truncated to 32 fractional bits, integer math only.
        static Fixed Log2(Fixed x)
        {
            if (x.m_raw <= 0) return Fixed();
            uint64_t v = static_cast<uint64_t>(x.m_raw);
            int p = 63;
            while (!((v >> p) & 1u)) --p;                         // highest set bit
            int64_t result = static_cast<int64_t>(p - FractionBits) * (static_cast<int64_t>(1) << FractionBits);
            uint64_t mant = p >= FractionBits ? (v >> (p - FractionBits)) : (v << (FractionBits - p)); // [1,2) in Q32
            for (int i = 1; i <= FractionBits; ++i)
            {
                Fixed m = FromRaw(static_cast<int64_t>(mant));
                m = m * m;                                         // [1,4)
                mant = static_cast<uint64_t>(m.m_raw);
                if (mant >= (static_cast<uint64_t>(2) << FractionBits)) { mant >>= 1; result += static_cast<int64_t>(1) << (FractionBits - i); }
            }
            return FromRaw(result);
        }

        // Integer power by repeated squaring (n >= 0).
        static Fixed Pow(Fixed base, uint32_t n)
        {
            Fixed result = One();
            while (n) { if (n & 1u) result *= base; n >>= 1; if (n) base *= base; }
            return result;
        }

        // Debug text only (integer math): "-12.345678901".
        std::string ToString() const
        {
            const bool neg = m_raw < 0;
            const uint64_t mag = detail::magnitude(m_raw);
            std::string s = (neg ? "-" : "") + std::to_string(mag >> FractionBits) + ".";
            uint64_t frac = mag & 0xFFFFFFFFu;
            for (int i = 0; i < 9; ++i) { frac *= 10; s += static_cast<char>('0' + (frac >> FractionBits)); frac &= 0xFFFFFFFFu; }
            return s;
        }

    private:
        int64_t m_raw;
    };
}

#endif
