#!/usr/bin/env python3
"""
scan_common_scale_split.py

Continuous-scan companion to the common-scale failure documented in
Involutive_Foot_Mirror arxiv v13, Sec. V-A ("The mirror was tried at a
common renormalization scale first").

Question: as the common scale mu is varied continuously, the common-scale
product m_c(mu)*m_b(mu) misses G^2 = (3/2) mstar^2 by 66% at M_Z, 45% at
10 GeV, 27% at m_b. At which mu does the miss cross exactly 2/3 and
exactly 1/3? (And the same question for the ratio m_b/m_c vs the seed
alphaK^{-2}/6.)

Running conventions: identical to verify_atlas_imports.py / the paper's
Appendix -- CRunDec 3.1, 4-loop, alpha_s(M_Z)=0.1180, m_c(m_c)=1.2729,
m_b(m_b)=4.186, thresholds at the self scales.
"""
import math
from scipy.optimize import brentq
from rundec import CRunDec

RD = CRunDec()
NL = 4

# --- frozen inputs (paper's Appendix app:inputs) ---
MZ   = 91.1876
ASMZ = 0.1180
MCC  = 1.2729    # m_c(m_c), GeV
MBB  = 4.186     # m_b(m_b), GeV

MSTAR  = 1.883099374            # GeV, charged-lepton sum
ALPHAK = math.sqrt(1.5) - 1.0
G2     = 1.5 * MSTAR**2         # G^2 = (3/2) mstar^2
RSEED  = ALPHAK**-2 / 6.0       # ratio seed 3.2997

print(f"mstar = {MSTAR:.9f} GeV   alphaK = {ALPHAK:.9f}")
print(f"G^2 = {G2:.6f} GeV^2   ratio seed alphaK^-2/6 = {RSEED:.6f}")

# --- alpha_s plumbing at the thresholds (as in verify_atlas_imports) ---
as5_mb = RD.AlphasExact(ASMZ, MZ, MBB, 5, NL)
as4_mb = RD.DecAsDownMS(as5_mb, MBB, MBB, 4, NL)
as4_mc = RD.AlphasExact(as4_mb, MBB, MCC, 4, NL)
as3_mc = RD.DecAsDownMS(as4_mc, MCC, MCC, 3, NL)

def alphas(mu):
    if mu < MCC:
        return RD.AlphasExact(as3_mc, MCC, mu, 3, NL)
    if mu < MBB:
        return RD.AlphasExact(as4_mb, MBB, mu, 4, NL)
    return RD.AlphasExact(ASMZ, MZ, mu, 5, NL)

def mc(mu):
    if mu < MCC:   # nf=3 below the charm self scale
        return RD.mMS2mMS(MCC, as4_mc, alphas(mu), 3, NL)
    if mu < MBB:   # nf=4 between the self scales
        return RD.mMS2mMS(MCC, as4_mc, alphas(mu), 4, NL)
    m_mb4 = RD.mMS2mMS(MCC, as4_mc, as4_mb, 4, NL)
    m_mb5 = RD.DecMqUpMS(m_mb4, as5_mb, MBB, MBB, NL)
    return RD.mMS2mMS(m_mb5, as5_mb, alphas(mu), 5, NL)

def mb(mu):
    if mu < MBB:   # below threshold: run down in nf=5 convention not valid;
                   # transport from MBB down: decouple to nf=4 first
        mb5 = MBB
        mb4 = RD.DecMqDownMS(mb5, as4_mb, MBB, MBB, NL)
        if mu < MCC:
            a_mc4 = RD.AlphasExact(as4_mb, MBB, MCC, 4, NL)
            m_mc4 = RD.mMS2mMS(mb4, as4_mb, a_mc4, 4, NL)
            m_mc3 = RD.DecMqDownMS(m_mc4, as3_mc, MCC, MCC, NL)
            return RD.mMS2mMS(m_mc3, as3_mc, alphas(mu), 3, NL)
        return RD.mMS2mMS(mb4, as4_mb, alphas(mu), 4, NL)
    return RD.mMS2mMS(MBB, as5_mb, alphas(mu), 5, NL)

def miss_prod(mu):  return 1.0 - mc(mu)*mb(mu)/G2
def miss_ratio(mu): return mb(mu)/mc(mu)/RSEED - 1.0

# --- sanity: reproduce the paper's Sec. V-A numbers ---
print("\n--- reproduction of Sec. V-A common-scale numbers ---")
for mu, tag in [(MZ, "M_Z"), (10.0, "10 GeV"), (MBB, "m_b"), (MSTAR, "mstar")]:
    print(f"mu={tag:7s} ({mu:9.4f} GeV): mc={mc(mu):.4f}  mb={mb(mu):.4f}  "
          f"mc*mb={mc(mu)*mb(mu):.4f} GeV^2  prod miss={100*miss_prod(mu):6.2f}%   "
          f"mb/mc={mb(mu)/mc(mu):.4f}  ratio miss={100*miss_ratio(mu):+6.2f}%")

# --- continuous scan + crossings (stay above 1 GeV: alpha_s hits its ---
# --- Landau pole ~0.6 GeV and CRunDec's integrator dies there)        ---
print("\n--- continuous crossings ---")
lo, hi = 1.0, 400.0
def cross(f, target, lo, hi, n=4000):
    xs = [lo + (hi-lo)*i/n for i in range(n+1)]
    roots = []
    for a, b in zip(xs[:-1], xs[1:]):
        fa, fb = f(a)-target, f(b)-target
        if fa == 0: roots.append(a)
        elif fa*fb < 0: roots.append(brentq(lambda x: f(x)-target, a, b, xtol=1e-10))
    return roots

for tgt, name in [(2/3, "2/3 (66.67%)"), (1/3, "1/3 (33.33%)")]:
    rs = cross(miss_prod, tgt, lo, hi)
    for r in rs:
        print(f"product miss = {name}:  mu = {r:10.4f} GeV   "
              f"(mc={mc(r):.4f}, mb={mb(r):.4f}, mc*mb={mc(r)*mb(r):.4f} = "
              f"{mc(r)*mb(r)/G2:.4f} G^2)")
    if not rs:
        print(f"product miss = {name}:  NO crossing in [{lo},{hi}] GeV")

for tgt, name in [(2/3, "2/3"), (1/3, "1/3")]:
    rs = cross(miss_ratio, tgt, lo, hi)
    for r in rs:
        print(f"ratio   miss = {name}:  mu = {r:10.4f} GeV   (mb/mc = {mb(r)/mc(r):.4f})")
    if not rs:
        print(f"ratio   miss = {name}:  NO crossing in [{lo},{hi}] GeV")

# --- fine table around the interesting region ---
print("\n--- fine table (miss of mc*mb from G^2) ---")
print(f"{'mu [GeV]':>10s} {'mc':>8s} {'mb':>8s} {'mc*mb':>8s} {'prod/G^2':>9s} "
      f"{'prod miss':>10s} {'mb/mc':>7s} {'ratio miss':>10s}")
import numpy as np
for mu in np.concatenate([[1.0, 1.27, MSTAR, 2.0, 3.0, MBB, 5., 5.3002, 6., 7., 8., 9., 10.],
                          np.arange(15, 100, 5), [MZ, 102.8252], np.arange(125, 401, 25)]):
    print(f"{mu:10.3f} {mc(mu):8.4f} {mb(mu):8.4f} {mc(mu)*mb(mu):8.4f} "
          f"{mc(mu)*mb(mu)/G2:9.4f} {100*miss_prod(mu):9.2f}% {mb(mu)/mc(mu):7.4f} "
          f"{100*miss_ratio(mu):+9.2f}%")

# --- plot ---
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
mus = np.geomspace(1.0, 400.0, 600)
pm = np.array([100*miss_prod(m) for m in mus])
rm = np.array([100*miss_ratio(m) for m in mus])
fig, ax = plt.subplots(figsize=(8, 5))
ax.plot(mus, pm, label=r"miss of $m_c(\mu)m_b(\mu)$ from $G^2$", color="C0")
ax.plot(mus, rm, label=r"miss of $m_b(\mu)/m_c(\mu)$ from $\alpha_K^{-2}/6$",
        color="C1", ls="--")
for lvl, c in [(100/3, "C2"), (200/3, "C3")]:
    ax.axhline(lvl, color=c, ls=":", lw=1)
ax.axvline(5.3002, color="C2", ls=":", lw=1)
ax.axvline(102.8252, color="C3", ls=":", lw=1)
ax.annotate("miss = 1/3 at $\\mu$ = 5.300 GeV", (5.6, 34.5), fontsize=9, color="C2")
ax.annotate("miss = 2/3 at $\\mu$ = 102.83 GeV", (40, 61.5), fontsize=9, color="C3")
ax.set_xscale("log")
ax.set_xlabel(r"common scale $\mu$ [GeV]")
ax.set_ylabel("miss [%]")
ax.set_title(r"Common-scale failure of the heavy mirror, 4-loop CRunDec"
             "\n" r"$m_c(\mu)m_b(\mu)$ vs $G^2=\frac{3}{2}\,m_\star^2$; ratio vs $\alpha_K^{-2}/6$")
ax.legend(); ax.grid(alpha=0.3)
fig.tight_layout()
out = "/Users/Drew/claude/paper-tools/verify-atlas-imports/common_scale_split_scan.png"
fig.savefig(out, dpi=160)
print(f"\nplot written: {out}")
