# Ground-Effect Porpoising — citation library + manifest

Canonical, verified sources for *The Standing Wave Under Your Car* (Applied Dynamics
Research). Every DOI/title/author below was checked against Crossref; every PDF is
full-text (extractable) and title+author-verified against its cite-key.

**This manifest is the single source of truth.** The bibliography in the paper
(`~/tmp.tex` `\thebibliography`), the cite-keys, and these library slots must all carry
**identical** metadata — hardcore correct, one citation per source, everywhere, always.

Slot = snake_case of the cite-key (`SeniorZhang2001` → `senior_zhang_2001`); the checker
auto-discovers `…/literature/ground_effect_porpoising/<slot>/<slot>.pdf` with no `--refs-dir`.

> Note: the verifier reads only the **PDF bytes** in each slot — this `TOC.md` is for
> humans / Claude-web and is never trusted as evidence.

| cite-key | slot | DOI | full-text |
|---|---|---|---|
| `SeniorZhang2001` | senior_zhang_2001 | 10.1115/1.1340637 | ✓ 35.8k |
| `RuhrmannZhang2003` | ruhrmann_zhang_2003 | 10.1115/1.1537252 | ✓ 30.4k |
| `Ehirim2019` | ehirim_2019 | 10.1115/1.4040501 | ✓ 86.9k |
| `MolinaZhang2011` | molina_zhang_2011 | 10.2514/1.J050369 | ✓ 70.3k |
| `Grandemange2013` | grandemange_2013 | 10.1017/jfm.2013.83 | ✓ 81.3k |
| `Scheffer2009` | scheffer_2009 | 10.1038/nature08227 | ✓ 51.1k |
| `Hartigan1985` | hartigan_1985 | 10.1214/aos/1176346577 | ✓ 34.5k (OCR'd) |
| `Gadola2022` | gadola_2022 | 10.3390/en15186677 | ✓ 99.7k |
| `Smith2002` | smith_2002 | 10.1109/TAC.2002.803532 | ✓ 60.6k |

## Canonical entries — and what each supports in the paper

### SeniorZhang2001
A. E. Senior and X. Zhang, "The Force and Pressure of a Diffuser-Equipped Bluff Body in
Ground Effect," ASME J. Fluids Eng. **123**(1), 105–111 (2001). doi:10.1115/1.1340637.
**Supports:** the ground-effect downforce mechanism — air accelerates under the floor,
low pressure forms, downforce rises as the car nears the ground.

### RuhrmannZhang2003
A. Ruhrmann and X. Zhang, "Influence of Diffuser Angle on a Bluff Body in Ground Effect,"
ASME J. Fluids Eng. **125**(2), 332–338 (2003). doi:10.1115/1.1537252.
**Supports:** downforce breaks down below a peak ride height; ride-height sensitivity.
*(Free copy: Southampton ePrints.)*

### Ehirim2019
O. H. Ehirim, K. Knowles, and A. J. Saddington, "A Review of Ground-Effect Diffuser
Aerodynamics," ASME J. Fluids Eng. **141**(2), 020801 (2019). doi:10.1115/1.4040501.
**Supports:** the standard "ride-height sensitivity" explanation; ground-effect review.

### MolinaZhang2011
J. Molina and X. Zhang, "Aerodynamics of a Heaving Airfoil in Ground Effect," AIAA J.
**49**(6), 1168–1179 (2011). doi:10.2514/1.J050369.
**Supports:** unsteady aerodynamic force on a body heaving in ground effect (the dynamic
oscillation through the peak).

### Grandemange2013
M. Grandemange, M. Gohlke, and O. Cadot, "Turbulent wake past a three-dimensional blunt
body. Part 1. Global modes and bi-stability," J. Fluid Mech. **722**, 51–84 (2013).
doi:10.1017/jfm.2013.83.
**Supports:** THE core claim — bistable flow snapping between two global topologies
(antinodes). The load-bearing citation.

### Scheffer2009
M. Scheffer, J. Bascompte, W. A. Brock, et al., "Early-warning signals for critical
transitions," Nature **461**, 53–59 (2009). doi:10.1038/nature08227.
**Supports:** statistical signatures (variance/kurtosis) as early-warning of a bistable
critical transition.

### Hartigan1985
J. A. Hartigan and P. M. Hartigan, "The Dip Test of Unimodality," Ann. Statist. **13**(1),
70–84 (1985). doi:10.1214/aos/1176346577.
**Supports:** Hartigan's dip test for confirming bimodality of the force distribution.
*(Library PDF is OCR'd — the Project Euclid original is a no-text-layer scan.)*

### Gadola2022
M. Gadola, D. Chindamo, P. Magri, and G. Sandrini, "Analyzing Porpoising on High Downforce
Race Cars: Causes and Possible Setup Adjustments to Avoid It," Energies **15**(18), 6677
(2022). doi:10.3390/en15186677.
**Supports:** the 2022 F1 porpoising context and setup adjustments.

### Smith2002
M. C. Smith, "Synthesis of Mechanical Networks: The Inerter," IEEE Trans. Autom. Control
**47**(10), 1648–1662 (2002). doi:10.1109/TAC.2002.803532.
**Supports:** inerter physics ($F_i = b\,\ddot{x}$); the J-damper / inerter discussion.

## Non-archival (NOT in the library — no PDF, will never PASS the archival check)

### Brilliant2022
A. M. Brilliant, "Mystery or Magic? The Science Behind Porpoising in F1 Today," MotoIQ
(April 2022). https://www.motoiq.com/mystery-or-magic-the-science-behind-porpoising-in-f1-today/
**Status:** author's own popular-press article. Fine as a self-reference for a web white
paper, but it is non-archival — the checker will always FLAG it on the `standard`
dimension. Keep or drop is an editorial call, not a correctness one.
