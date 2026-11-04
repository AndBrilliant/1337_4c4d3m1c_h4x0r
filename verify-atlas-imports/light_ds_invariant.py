#!/usr/bin/env python3
"""Check the light texture, Cabibbo compatibility, and FLAG central ratio.

PDG inputs are fetched fresh through verify_atlas_imports. FLAG inputs are the
published FLAG 2024 values ms/m_ud=27.23(10) and mu/md=0.465(24)
(arXiv:2411.04268); no uncertainty is propagated without their correlations.
"""
import math
import verify_atlas_imports as V

MSTAR = 1.883099374
ALPHA = math.sqrt(1.5) - 1.0


def main():
    V.parse_all()
    V.derive()
    p = V.P
    mbb = p["mbb"]

    def at_mu(m2, mu):
        """Run an nf=4 MSbar light mass from 2 GeV to mu (2 GeV < mu < m_b)."""
        alphas_mu = V.as_nf(p["as4_mb"], mbb, mu, 4)
        return V.run_m(m2, p["as4_2"], alphas_mu, 4)

    mu2 = V.INPUTS["m_u"]["val"] * 1e-3
    md2 = V.INPUTS["m_d"]["val"] * 1e-3
    ms2 = V.INPUTS["m_s"]["val"] * 1e-3
    print("Fresh PDG inputs (GeV):")
    for name in ("m_d", "m_s", "m_c", "m_b", "m_e", "m_mu", "m_tau", "alpha_s"):
        item = V.INPUTS[name]
        print(f"  {name}: {item['val']}  source={item['src_url']}")
        print(f"    {item['src_line']}")

    print(f"\nCRunDec 3.1, {V.NL_RUN}-loop running; nf=4 below m_b={mbb:.9f} GeV")
    print("mu_star is the fixed pole-lepton sum, not a running MSbar lepton mass.")
    print(f"alpha_K={ALPHA:.15f}; alpha_K^2={ALPHA**2:.15f}; alpha_K^-2={ALPHA**-2:.12f}")
    md_cascade = ALPHA**4 * MSTAR
    me_pole = V.INPUTS["m_e"]["val"] * 1e-3
    mu_terminal = math.sqrt(2 * me_pole * md_cascade)
    print(f"cascade: md={md_cascade:.12f} GeV, ms={ALPHA**2*MSTAR:.12f} GeV")
    print(f"separate terminal hypothesis: mu=sqrt(2*m_e*md)={mu_terminal:.12f} GeV")

    for label, mu in (("2 GeV", 2.0), ("mu_star", MSTAR), ("M_Z", p["MZ"])):
        if label == "M_Z":
            up, md, ms = p["mu_MZ"], p["md_MZ"], p["ms_MZ"]
        else:
            up, md, ms = at_mu(mu2, mu), at_mu(md2, mu), at_mu(ms2, mu)
        ratio = ms / md
        product = ms * ms / md
        q = product / MSTAR
        print(f"\n{label}: mu={mu:.9f} GeV")
        print(f"  mu={up:.12f} GeV; md={md:.12f} GeV; ms={ms:.12f} GeV")
        print(f"  terminal-mu/PDG-mu-1={mu_terminal/up-1:+.9%}")
        print(f"  ms/md={ratio:.12f}; sqrt(md/ms)={math.sqrt(md/ms):.12f}")
        print(f"  ms^2/md={product:.12f} GeV; ms^2/(mu_star*md)={q:.12f}")
        print(f"  (ms/md)/(alpha_K^-2)-1={ratio/(ALPHA**-2)-1:+.9%}")

    print("\nCabibbo compatibility (illustrative two-family interference):")
    vus = V.INPUTS["Vus_kaon"]
    print(f"  direct kaon-based |Vus|={vus['val']:.8f} +/- {vus['err']:.8f}")
    print(f"    source={vus['src_url']}")
    print(f"    {vus['src_line']}")
    sd = ALPHA / math.sqrt(1 + ALPHA**2)
    cd = math.sqrt(1 - sd**2)
    theta_u = 0.040
    su, cu = math.sin(theta_u), math.cos(theta_u)
    a, b = sd * cu, cd * su
    cos_phi = (a*a + b*b - vus['val']**2) / (2*a*b)
    phi = math.acos(cos_phi)
    vus_check = math.sqrt(a*a + b*b - 2*a*b*cos_phi)
    assert math.isclose(vus_check, vus['val'], rel_tol=0, abs_tol=1e-14)
    theta_d = math.atan(ALPHA)
    theta_u_min = math.asin(vus['val']) - theta_d
    assert theta_u_min > 0
    assert math.isclose(math.sin(theta_d + theta_u_min), vus['val'], rel_tol=0, abs_tol=1e-14)
    print(f"  sin(theta_d)={sd:.12f}; theta_d={theta_d:.12f} rad")
    print(f"  down-only deficit={vus['val']-sd:.12f}; /quoted uncertainty={(vus['val']-sd)/vus['err']:.6f}")
    print(f"  arcsin(|Vus|)={math.asin(vus['val']):.12f} rad")
    print(f"  two-family central-value bound: theta_u >= {theta_u_min:.12f} rad")
    print(f"  maximum at the bound={math.sin(theta_d + theta_u_min):.12f}")
    print(f"  theta_u={theta_u:.6f} rad; cos(phi)={cos_phi:.12f}; phi={math.degrees(phi):.9f} deg")
    print(f"  reconstructed |Vus|={vus_check:.12f}")

    print("\nFLAG 2024 central-value ratio (no significance without correlations):")
    ms_over_mud, mu_over_md = 27.23, 0.465
    flag_ms_over_md = ms_over_mud * (1 + mu_over_md) / 2
    print(f"  ms/mud={ms_over_mud}; mu/md={mu_over_md}")
    print(f"  derived ms/md={flag_ms_over_md:.12f}; alpha_K^-2={ALPHA**-2:.12f}")
    print(f"  derived/candidate-1={(flag_ms_over_md/(ALPHA**-2)-1)*100:+.6f}%")


if __name__ == "__main__":
    main()
