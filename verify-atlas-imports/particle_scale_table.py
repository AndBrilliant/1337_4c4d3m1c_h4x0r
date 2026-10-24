#!/usr/bin/env python3
"""
particle_scale_table.py

m_b(mu) and m_c(mu) evaluated at every physical scale with a particle
sitting on it (tau, mstar, G, G^2, c, b, W, Z, H, t, light-quark 2 GeV),
each compared against the paper's closed forms:
    m_c ~ 3 alphaK mstar ,  m_b ~ (1/2) alphaK^{-1} mstar ,
    G = sqrt(3/2) mstar  (G^2 = 3/2 mstar^2) ,  ratio seed alphaK^{-2}/6.
Residuals per scale, plus a p/q (q<=10) fraction scan on every normalized
quantity.  Running: 4-loop CRunDec, alpha_s(M_Z)=0.1180, thresholds at the
self scales -- same conventions as verify_atlas_imports.py / the paper.
"""
import math
from fractions import Fraction
from rundec import CRunDec

RD = CRunDec()
NL = 4

MZ, ASMZ = 91.1876, 0.1180
MCC, MBB = 1.2729, 4.186
MSTAR = 1.883099374
ALPHAK = math.sqrt(1.5) - 1.0
G = math.sqrt(1.5) * MSTAR
G2 = G * G
RSEED = ALPHAK**-2 / 6.0
MC_FORM = 3 * ALPHAK * MSTAR          # 1.2698
MB_FORM = 0.5 * ALPHAK**-1 * MSTAR    # 4.1801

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
    if mu >= MBB:
        return RD.mMS2mMS(MBB, as5_mb, alphas(mu), 5, NL)
    mb4 = RD.DecMqDownMS(MBB, as4_mb, MBB, MBB, NL)
    if mu < MCC:
        m_mc4 = RD.mMS2mMS(mb4, as4_mb, as4_mc, 4, NL)
        m_mc3 = RD.DecMqDownMS(m_mc4, as3_mc, MCC, MCC, NL)
        return RD.mMS2mMS(m_mc3, as3_mc, alphas(mu), 3, NL)
    return RD.mMS2mMS(mb4, as4_mb, alphas(mu), 4, NL)

SCALES = [
    ("m_mu",   0.10566,   "muon pole -- BELOW Landau pole, no MSbar value"),
    ("m_tau",  1.77686,   "tau pole"),
    ("mstar",  MSTAR,     "m_e+m_mu+m_tau (charged-lepton sum)"),
    ("2 GeV",  2.0,       "light-quark convention scale (m_u,m_d,m_s)"),
    ("G",      G,         "sqrt(3/2) mstar -- the mirror center"),
    ("G^2",    G2,        "G^2 as a scale"),
    ("m_c",    MCC,       "charm self scale"),
    ("m_b",    MBB,       "bottom self scale"),
    ("M_W",    80.377,    "W pole"),
    ("M_Z",    MZ,        "Z pole"),
    ("m_H",    125.25,    "Higgs pole"),
    ("m_t",    172.69,    "top pole (nf=5 running kept; no top decoupling)"),
]

def frac_scan(x, tol=0.005):
    """best p/q with q<=10; return (fraction, rel deviation) if within tol"""
    f = Fraction(x).limit_denominator(10)
    dev = abs(float(f)/x - 1) if x else 1.0
    return f, dev

print(f"closed forms:  3*aK*mstar = {MC_FORM:.6f}   (1/2)aK^-1 mstar = {MB_FORM:.6f}"
      f"   G = {G:.6f}   G^2 = {G2:.6f}   aK^-2/6 = {RSEED:.6f}\n")

hdr = (f"{'scale':7s} {'mu[GeV]':>9s} {'m_b(mu)':>8s} {'m_c(mu)':>8s} "
       f"{'mb/mc':>7s} | {'mb/mc vs':>9s} {'mc vs 3aK':>10s} {'mb vs aK^-1/2':>13s} "
       f"{'prod vs G^2':>11s}")
print(hdr); print("-" * len(hdr))
print(f"{'':7s} {'':>9s} {'':>8s} {'':>8s} {'':>7s} | {'seed %':>9s} {'mstar %':>10s} {'mstar %':>13s} {'%':>11s}")

rows = []
for name, mu, note in SCALES:
    if mu < 0.7:
        print(f"{name:7s} {mu:9.5f}    -- excluded: below alpha_s Landau pole (~0.6 GeV), MSbar running meaningless --")
        continue
    b, c = mb(mu), mc(mu)
    r = b / c
    rr = r / RSEED - 1
    rc = c / MC_FORM - 1
    rb = b / MB_FORM - 1
    rp = b * c / G2 - 1
    rows.append((name, mu, b, c, r, rr, rc, rb, rp, note))
    print(f"{name:7s} {mu:9.4f} {b:8.4f} {c:8.4f} {r:7.4f} | "
          f"{100*rr:+8.2f}% {100*rc:+9.2f}% {100*rb:+12.2f}% {100*rp:+10.2f}%")

print("\n--- p/q scan (denominator <= 10), normalized quantities and residuals ---")
print(f"{'scale':7s} {'quantity':22s} {'value':>9s} {'best p/q':>8s} {'dev':>8s}  hit?")
for name, mu, b, c, r, rr, rc, rb, rp, note in rows:
    quants = [
        ("(mb/mc)/seed",     r / RSEED),
        ("mc/(3aK mstar)",   c / MC_FORM),
        ("mb/(aK^-1 mstar/2)", b / MB_FORM),
        ("mc*mb/G^2",        b * c / G2),
        ("|prod resid|",     abs(rp)),
        ("|ratio resid|",    abs(rr)),
        ("mb/mc",            r),
    ]
    for qname, x in quants:
        f, dev = frac_scan(x)
        hit = "HIT" if dev < 0.005 else ""
        print(f"{name:7s} {qname:22s} {x:9.5f} {str(f):>8s} {100*dev:7.3f}%  {hit}")
    print()
