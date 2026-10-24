#!/usr/bin/env python3
"""
fraction_crossing_map.py

As mu runs, the coefficient of each heavy-sector form runs too:
    m_c(mu)/(3 aK mstar)          = 1 at mu=m_c  ->  1/2 near M_Z
    m_b(mu)/((1/2) aK^-1 mstar)   = 1 at mu=m_b  ->  2/3 at m_H
    m_c(mu) m_b(mu) / G^2         = 1 near 2 GeV ->  1/3 at 103 GeV
Find EVERY mu in [1, 1000] GeV where each quantity equals a reduced
fraction p/q with q <= 10, and check whether that mu sits on a particle
scale.  4-loop CRunDec, same conventions as the paper's Appendix.
"""
import math
from fractions import Fraction
from scipy.optimize import brentq
from rundec import CRunDec

RD = CRunDec(); NL = 4
MZ, ASMZ = 91.1876, 0.1180
MCC, MBB = 1.2729, 4.186
MSTAR = 1.883099374
ALPHAK = math.sqrt(1.5) - 1.0
G = math.sqrt(1.5) * MSTAR; G2 = G * G
MC_FORM = 3 * ALPHAK * MSTAR
MB_FORM = 0.5 * ALPHAK**-1 * MSTAR

as5_mb = RD.AlphasExact(ASMZ, MZ, MBB, 5, NL)
as4_mb = RD.DecAsDownMS(as5_mb, MBB, MBB, 4, NL)
as4_mc = RD.AlphasExact(as4_mb, MBB, MCC, 4, NL)
as3_mc = RD.DecAsDownMS(as4_mc, MCC, MCC, 3, NL)

def alphas(mu):
    if mu < MCC: return RD.AlphasExact(as3_mc, MCC, mu, 3, NL)
    if mu < MBB: return RD.AlphasExact(as4_mb, MBB, mu, 4, NL)
    return RD.AlphasExact(ASMZ, MZ, mu, 5, NL)

def mc(mu):
    if mu < MCC: return RD.mMS2mMS(MCC, as4_mc, alphas(mu), 3, NL)
    if mu < MBB: return RD.mMS2mMS(MCC, as4_mc, alphas(mu), 4, NL)
    m4 = RD.mMS2mMS(MCC, as4_mc, as4_mb, 4, NL)
    m5 = RD.DecMqUpMS(m4, as5_mb, MBB, MBB, NL)
    return RD.mMS2mMS(m5, as5_mb, alphas(mu), 5, NL)

def mb(mu):
    if mu >= MBB: return RD.mMS2mMS(MBB, as5_mb, alphas(mu), 5, NL)
    mb4 = RD.DecMqDownMS(MBB, as4_mb, MBB, MBB, NL)
    if mu < MCC:
        m4 = RD.mMS2mMS(mb4, as4_mb, as4_mc, 4, NL)
        m3 = RD.DecMqDownMS(m4, as3_mc, MCC, MCC, NL)
        return RD.mMS2mMS(m3, as3_mc, alphas(mu), 3, NL)
    return RD.mMS2mMS(mb4, as4_mb, alphas(mu), 4, NL)

QUANTS = [
    ("mc/(3 aK mstar)",      lambda mu: mc(mu)/MC_FORM),
    ("mb/((1/2) aK^-1 mstar)", lambda mu: mb(mu)/MB_FORM),
    ("mc*mb/G^2",            lambda mu: mc(mu)*mb(mu)/G2),
]

PARTICLES = [("m_tau",1.77686), ("mstar",MSTAR), ("2 GeV",2.0), ("G",G),
             ("G^2",G2), ("m_c",MCC), ("m_b",MBB), ("M_W",80.377),
             ("M_Z",MZ), ("m_H",125.25), ("m_t",172.69)]

def nearest(mu):
    n, d = min(((n, abs(p/mu - 1)) for n, p in PARTICLES), key=lambda t: t[1])
    return n, 100*d

def fracs_upto(qmax=10, vmax=2.5):
    s = set()
    for q in range(1, qmax+1):
        for p in range(1, int(vmax*q)+1):
            s.add(Fraction(p, q))
    return sorted(s)

LO, HI = 1.0, 1000.0
print(f"scan mu in [{LO}, {HI}] GeV, fractions p/q with q<=10\n")
all_hits = []
for qname, f in QUANTS:
    vlo, vhi = f(HI), f(LO)   # decreasing in mu
    print(f"== {qname}   (runs from {vhi:.4f} at 1 GeV down to {vlo:.4f} at 1 TeV) ==")
    print(f"{'p/q':>6s} {'value':>7s} {'mu* [GeV]':>10s}   nearest particle (dist)")
    for fr in fracs_upto():
        v = float(fr)
        if not (vlo < v < vhi):
            continue
        mu = brentq(lambda x: f(x)-v, LO, HI, xtol=1e-9)
        n, d = nearest(mu)
        flag = "  <-- ON PARTICLE" if d < 1.0 else ""
        print(f"{str(fr):>6s} {v:7.4f} {mu:10.3f}   {n} ({d:.2f}%){flag}")
        all_hits.append((qname, str(fr), mu, n, d))
    print()

print("== hits landing within 1% of a particle scale ==")
for qname, fr, mu, n, d in sorted(all_hits, key=lambda h: h[2]):
    if d < 1.0:
        print(f"{qname:26s} = {fr:>4s}  at mu = {mu:9.3f} GeV   ({n}, {d:.2f}% away)")
