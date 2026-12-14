#!/usr/bin/env python3
"""Independent arbitrary-precision implementation of the documented Q32.32 rules; compares with the C++ binary."""
import random, subprocess, sys
MAX, MIN, F = 2**63 - 1, -2**63, 32
def sat(v): return MAX if v > MAX else MIN if v < MIN else v
def signed(mag, neg): return sat(-mag if neg else mag)
def add(a, b): return sat(a + b)
def sub(a, b): return sat(a - b)
def mul(a, b): return signed((abs(a) * abs(b)) >> F, (a < 0) != (b < 0))
def div(a, b):
    if b == 0: return MAX if a > 0 else MIN if a < 0 else 0
    return signed((abs(a) << F) // abs(b), (a < 0) != (b < 0))
def isqrt(n):
    import math; return math.isqrt(n)
def sqrt(a, _): return 0 if a <= 0 else isqrt(a << F)
def pow_(a, n):
    r = 1 << F
    while n:
        if n & 1: r = mul(r, a)
        n >>= 1
        if n: a = mul(a, a)
    return r
def log2_(a, _):
    if a <= 0: return 0
    p = a.bit_length() - 1
    result = (p - F) << F
    mant = a >> (p - F) if p >= F else a << (F - p)
    for i in range(1, F + 1):
        mant = mul(mant, mant)
        if mant >= (2 << F):
            mant >>= 1; result += 1 << (F - i)
    return result
ops = {"log2": log2_, "add": add, "sub": sub, "mul": mul, "div": div, "sqrt": sqrt, "pow": pow_}
rng = random.Random(7)
edge = [0, 1, -1, 2, -2, 1 << 32, -(1 << 32), (1 << 32) + 1, MAX, MIN, MAX - 1, MIN + 1, 1 << 62, -(1 << 62), 3 << 31]
def rnd():
    c = rng.random()
    if c < 0.3: return rng.choice(edge)
    if c < 0.6: return rng.randint(-(1 << 40), 1 << 40)
    return rng.randint(MIN, MAX)
cases = []
for _ in range(60000):
    op = rng.choice(list(ops)); a = rnd()
    b = rng.randint(0, 40) if op == "pow" else rnd()
    cases.append((op, a, b))
out = subprocess.run([sys.argv[1], "dump"], input="\n".join(f"{o} {a} {b}" for o, a, b in cases), capture_output=True, text=True).stdout.split()
bad = 0
for (o, a, b), got in zip(cases, out):
    want = ops[o](a, b)
    if want != int(got):
        bad += 1
        if bad < 5: print("MISMATCH", o, a, b, "want", want, "got", got)
print("fixed-point reference comparison:", f"FAILED ({bad})" if bad or len(out) != len(cases) else f"ok ({len(cases)} cases incl. edge values/overflow/div-by-zero identical to arbitrary-precision Python)")
sys.exit(1 if bad or len(out) != len(cases) else 0)
