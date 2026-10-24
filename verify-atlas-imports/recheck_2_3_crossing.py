#!/usr/bin/env python3
"""
recheck_2_3_crossing.py

Recheck of the mc*mb/G^2 = 2/3 crossing after an external session
("v14 anchor-validated running") reported product/G^2 = 0.693 at
mu = 5.300 and the crossing at mu ~= 6.00, vs our 0.6667 at 5.300.

Part 1: full transparent re-derivation with the v13 Appendix anchors.
Part 2: variant matrix -- loop order {2,3,4}, alpha_s +-1sigma,
decoupling scale {m_q, m_q/2, 2m_q}, alternate anchors -- to identify
what convention (if any) reproduces the external numbers.
"""
import math
from scipy.optimize import brentq
from rundec import CRunDec

MSTAR = 1.883099374
G2 = 1.5 * MSTAR**2

def make_runners(MZ, ASMZ, MCC, MBB, NL, decfac=1.0):
    """thresholds at decfac*m_q; returns (mc(mu), mb(mu))"""
    RD = CRunDec()
    mu_b = decfac * MBB
    mu_c = decfac * MCC
    as5_b = RD.AlphasExact(ASMZ, MZ, mu_b, 5, NL)
    as4_b = RD.DecAsDownMS(as5_b, MBB, mu_b, 4, NL)
    as4_c = RD.AlphasExact(as4_b, mu_b, mu_c, 4, NL)
    as3_c = RD.DecAsDownMS(as4_c, MCC, mu_c, 3, NL)

    def alphas(mu):
        if mu < mu_c: return RD.AlphasExact(as3_c, mu_c, mu, 3, NL)
        if mu < mu_b: return RD.AlphasExact(as4_b, mu_b, mu, 4, NL)
        return RD.AlphasExact(ASMZ, MZ, mu, 5, NL)

    def mc(mu):
        if mu < mu_c: return RD.mMS2mMS(MCC, as4_c, alphas(mu), 3, NL)
        if mu < mu_b: return RD.mMS2mMS(MCC, as4_c, alphas(mu), 4, NL)
        m4 = RD.mMS2mMS(MCC, as4_c, as4_b, 4, NL)
        m5 = RD.DecMqUpMS(m4, as5_b, MBB, mu_b, NL)
        return RD.mMS2mMS(m5, as5_b, alphas(mu), 5, NL)

    def mb(mu):
        if mu >= mu_b: return RD.mMS2mMS(MBB, as5_b, alphas(mu), 5, NL)
        mb4 = RD.DecMqDownMS(MBB, as4_b, MBB, mu_b, NL)
        if mu < mu_c:
            m4 = RD.mMS2mMS(mb4, as4_b, as4_c, 4, NL)
            m3 = RD.DecMqDownMS(m4, as3_c, MCC, mu_c, NL)
            return RD.mMS2mMS(m3, as3_c, alphas(mu), 3, NL)
        return RD.mMS2mMS(mb4, as4_b, alphas(mu), 4, NL)

    return mc, mb

def report(tag, mc, mb):
    p53 = mc(5.300)*mb(5.300)/G2
    p60 = mc(6.000)*mb(6.000)/G2
    try:
        mu23 = brentq(lambda x: mc(x)*mb(x)/G2 - 2/3, 1.0, 1000.0, xtol=1e-9)
    except ValueError:
        mu23 = float("nan")
    print(f"{tag:44s}  P(5.3)={p53:.4f}  P(6.0)={p60:.4f}  mu(2/3)={mu23:8.3f}")
    return mu23

print(f"G^2 = {G2:.6f} GeV^2   (mstar = {MSTAR})")
print("\n-- Part 1: v13 Appendix anchors, 4-loop, thresholds at self scales --")
print("   inputs: alpha_s(M_Z)=0.1180, m_c(m_c)=1.2729, m_b(m_b)=4.186")
mc, mb = make_runners(91.1876, 0.1180, 1.2729, 4.186, 4)
for mu in (4.186, 5.300, 6.000, 10.000):
    print(f"   mu={mu:7.3f}: mc={mc(mu):.5f}  mb={mb(mu):.5f}  "
          f"prod={mc(mu)*mb(mu):.5f}  prod/G2={mc(mu)*mb(mu)/G2:.5f}")
report("v13 anchors, 4-loop, dec@m_q", mc, mb)

print("\n-- Part 2: variant matrix --")
for nl in (4, 3, 2):
    mc, mb = make_runners(91.1876, 0.1180, 1.2729, 4.186, nl)
    report(f"loops={nl}", mc, mb)
for asmz in (0.1171, 0.1189):
    mc, mb = make_runners(91.1876, asmz, 1.2729, 4.186, 4)
    report(f"alpha_s={asmz}", mc, mb)
for mcc, mbb, tag in [(1.2735, 4.183, "PDG-live-ish anchors"),
                      (1.2722, 4.189, "anchors flipped 1sigma"),
                      (0.9939, 4.186, "m_c anchored at 3 GeV (m_c(3))")]:
    if "3 GeV" in tag:
        # anchor m_c at 3 GeV: transport 3 GeV value down to m_c self scale first
        RD = CRunDec()
        as5_b = RD.AlphasExact(0.1180, 91.1876, 4.186, 5, 4)
        as4_b = RD.DecAsDownMS(as5_b, 4.186, 4.186, 4, 4)
        as4_3 = RD.AlphasExact(as4_b, 4.186, 3.0, 4, 4)
        # find the m_c(m_c) that corresponds to m_c(3)=0.9939: iterate
        def mcc_of(mcc_guess):
            as4_c = RD.AlphasExact(as4_b, 4.186, mcc_guess, 4, 4)
            return RD.mMS2mMS(mcc_guess, as4_c, as4_3, 4, 4)
        mcc = brentq(lambda x: mcc_of(x) - 0.9939, 1.0, 1.5)
        print(f"   (m_c(3)=0.9939 corresponds to m_c(m_c)={mcc:.5f})")
        mc, mb = make_runners(91.1876, 0.1180, mcc, mbb, 4)
        report(tag, mc, mb)
    else:
        mc, mb = make_runners(91.1876, 0.1180, mcc, mbb, 4)
        report(tag, mc, mb)
for f in (0.5, 2.0):
    mc, mb = make_runners(91.1876, 0.1180, 1.2729, 4.186, 4, decfac=f)
    report(f"decoupling at {f}*m_q", mc, mb)
