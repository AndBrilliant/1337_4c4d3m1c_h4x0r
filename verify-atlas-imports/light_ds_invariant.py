#!/usr/bin/env python3
"""Check m_s^2 = m_star*m_d and the alpha_K cascade on the canonical PDG/CRunDec pipeline."""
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
    for name in ("m_d", "m_s", "m_e", "m_mu", "m_tau", "alpha_s"):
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


if __name__ == "__main__":
    main()
