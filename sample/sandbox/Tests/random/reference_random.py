#!/usr/bin/env python3
"""Independent reference for det::Random: MT19937 written from the spec, the documented range mapping
(min + raw % span) and the documented reseed rule (after `reseedEvery` draws, reseed with the next raw
output). Compares with the C++ binary in dump mode; any port of det::Random to another language should
reproduce these sequences."""
import subprocess, sys

def mt19937(seed):
    mt = [0] * 624; mt[0] = seed & 0xffffffff
    for i in range(1, 624): mt[i] = (1812433253 * (mt[i - 1] ^ (mt[i - 1] >> 30)) + i) & 0xffffffff
    idx = 624
    while True:
        if idx >= 624:
            for i in range(624):
                y = (mt[i] & 0x80000000) | (mt[(i + 1) % 624] & 0x7fffffff)
                mt[i] = mt[(i + 397) % 624] ^ (y >> 1) ^ (0x9908b0df if y & 1 else 0)
            idx = 0
        y = mt[idx]; idx += 1
        y ^= y >> 11; y ^= (y << 7) & 0x9d2c5680; y ^= (y << 15) & 0xefc60000; y ^= y >> 18
        yield y & 0xffffffff

class Random:
    def __init__(self, seed, reseed_every):
        self.every = reseed_every; self.seed(seed & 0xffffffff)
    def seed(self, s):
        self.gen = mt19937(s); self.drawn = 0
    def next_u32(self):
        v = next(self.gen); self.drawn += 1
        if self.every and self.drawn >= self.every: self.seed(next(self.gen))
        return v
    def next_int(self, lo, hi):
        if hi <= lo: return lo
        return lo + self.next_u32() % (hi - lo + 1)

binary = sys.argv[1]; bad = 0; cases = 0
for seed, lo, hi, every in [(1, 0, 99, 0), (12345, 10, 50, 0), (-7, -1000, 1000, 0), (2**31 - 1, 0, 1000, 0), (-2**31, 0, 5, 0),
                            (-2**31, -2**31, 2**31 - 1, 0), (42, 0, 9, 7), (99, -5, 5, 50), (2024, 0, 2**31 - 1, 1024)]:
    r = Random(seed, every)
    want = [r.next_int(lo, hi) for _ in range(3000)]
    got = [int(x) for x in subprocess.check_output([binary, str(seed), "3000", str(lo), str(hi), str(every)]).split()]
    cases += 1
    if want != got: bad += 1; print("MISMATCH", seed, lo, hi, every, want[:5], got[:5])
print("reference comparison:", "FAILED" if bad else "ok (%d seeds/ranges/reseed intervals x 3000 values identical to independent MT19937)" % cases)
sys.exit(1 if bad else 0)
