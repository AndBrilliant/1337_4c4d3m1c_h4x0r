# Reproducing the common-scale scan numbers (heavy-mirror running)

How to reproduce every number in `scan_common_scale_split.py`,
`particle_scale_table.py`, and `fraction_crossing_map.py` from scratch,
and how to diagnose a mismatch. All three scripts are self-contained;
this is the minimal contract.

## 1. Environment

```
python3 (>=3.9)
pip install rundec scipy      # rundec = CRunDec 3.1 Python bindings
```

Check: `python3 -c "from rundec import CRunDec; print('ok')"`.

## 2. Frozen inputs (paper Appendix, `app:inputs`)

| input | value | note |
|---|---|---|
| alpha_s(M_Z) | 0.1180 | PDG; M_Z = 91.1876 |
| m_c(m_c) | 1.2729 GeV | MSbar self scale |
| m_b(m_b) | 4.186 GeV | MSbar self scale |
| mstar = m_e+m_mu+m_tau | 1.883099374 GeV | charged-lepton sum |
| alpha_K = sqrt(3/2) - 1 | 0.224744871 | |
| G^2 = (3/2) mstar^2 | 5.319095 GeV^2 | |
| ratio seed alpha_K^-2/6 | 3.299660 | |

## 3. Conventions (this is where reproductions usually diverge)

- **Loop order: 4** (`nl = 4`) for running AND decoupling. The paper's
  pipeline is 4-loop CRunDec. A 2-loop or 3-loop run does NOT reproduce
  these numbers (see section 5).
- Thresholds at the **self scales** mu = m_q(m_q), via
  `DecAsDownMS(as_nf+1, m_q, m_q, nf, 4)` and `DecMqUpMS/DecMqDownMS`.
- Below mu = m_c(m_c): nf = 3. Between the self scales: nf = 4.
  Above m_b(m_b): nf = 5 (no top decoupling anywhere in the scan).
- `AlphasExact` for alpha_s transport, `mMS2mMS(m0, as0, as1, nf, 4)`
  for mass transport. m(mu) = m0 * c(as(mu))/c(as(mu0)).

## 4. Minimal reproduction (copy-paste)

```python
import math
from rundec import CRunDec
RD = CRunDec(); NL = 4
MZ, ASMZ, MCC, MBB = 91.1876, 0.1180, 1.2729, 4.186
MSTAR = 1.883099374
G2 = 1.5 * MSTAR**2                                  # 5.319095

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

for mu in (4.186, 5.300, 6.000, 10.000, 91.1876):
    print(f"mu={mu:8.3f}  mc={mc(mu):.5f}  mb={mb(mu):.5f}  "
          f"mc*mb/G^2={mc(mu)*mb(mu)/G2:.5f}")
```

Expected output (4-loop, exactly):

```
mu=  4.186  mc=0.92096  mb=4.18600  mc*mb/G^2=0.72478
mu=  5.300  mc=0.88328  mb=4.01471  mc*mb/G^2=0.66668
mu=  6.000  mc=0.86526  mb=3.93283  mc*mb/G^2=0.63976
mu= 10.000  mc=0.80135  mb=3.64233  mc*mb/G^2=0.54874
mu= 91.188  mc=0.63104  mb=2.86785  mc*mb/G^2=0.34021
```

2/3 crossing: `brentq(lambda x: mc(x)*mb(x)/G2 - 2/3, 1, 1000)` = **5.3002 GeV**.
1/3 crossing: = **102.825 GeV**.

## 5. Mismatch diagnostics

If your P(mu) = mc*mb/G^2 at 5.300 GeV is not 0.6667, you changed one of these
(measured shifts from the variant matrix in `recheck_2_3_crossing.py`):

| you get P(5.3) | cause |
|---|---|
| ~0.691, crossing ~5.9-6.0 GeV | **2-loop running** (nl=2). The paper is 4-loop. |
| ~0.672, crossing ~5.44 | 3-loop running (nl=3) |
| ~0.674 / ~0.659, crossing 5.48 / 5.12 | alpha_s(M_Z) at 1sigma edges (0.1171 / 0.1189) |
| ~0.671, crossing ~5.40 | m_c anchored via m_c(3 GeV)=0.9939 instead of m_c(m_c)=1.2729 |
| ~0.35 or ~0.93 | decoupling at m_q/2 or 2 m_q instead of the self scale |
| 0.6667 +- 0.003 | anchor digits (m_c/m_b 1sigma) -- negligible |

The alpha_s 1sigma band on the crossing at 4 loops is 5.12-5.48 GeV,
NOT 5.8-6.2 GeV. A band that wide is another 2-loop fingerprint.

## 6. Full pipeline parity

For the complete conventions (PDG Live fresh inputs, Yukawa RGEs, both
decoupling pipelines), run `verify_atlas_imports.py` in this directory —
it prints every input with its PDG source line and a conventions log.
