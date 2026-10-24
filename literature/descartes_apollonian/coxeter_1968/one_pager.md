# Coxeter 1968 — The Problem of Apollonius (Descartes circle theorem, bends/curvatures)

## Reference
H. S. M. Coxeter, *The Problem of Apollonius*, **The American Mathematical Monthly 75:1 (1968) 5–15**; DOI: 10.1080/00029890.1968.11970941. University of Toronto.

## Source
- Acquired 2026-06-17 from Taylor & Francis (institutional/paywalled; purchased copy, $69 — not open-access anywhere, Unpaywall negative).
- Topic §1 (Descartes/Apollonian) primary-historical slot in `descartes_apollonian/`.

## Beyond-abstract summary
Coxeter's expository paper on the classical Apollonius problem — given three "things" (point, line, or circle), construct a circle tangent to all three — focusing on the hardest case of three mutually tangent circles. §2 reproduces the **Descartes Circle Theorem** from Descartes's November 1643 letters to Princess Elisabeth of Bohemia: for four mutually (externally) tangent circles of radii d, e, f, x, Descartes's clumsy degree-relation is recast in the now-standard **curvature ("bend") form**. With bends b_i = 1/r_i (zero bend = straight line, concave/internally-tangent bends taken negative — Soddy's poem rule), the theorem reads

  (b₁ + b₂ + b₃ + b₄)² = 2(b₁² + b₂² + b₃² + b₄²).

Coxeter traces the rediscovery history: Beecroft (1842), then Frederick **Soddy (1936)** "The Kiss Precise", and gives the higher-dimensional generalization (n+2 mutually tangent (n−1)-spheres in n dimensions: (Σbᵢ)² = n·Σbᵢ²). This is the **exact identity** the manuscript invokes as `Coxeter1968` for "the Descartes circle theorem for four mutually tangent circles," and it is the n=2 root of the Soddy/F-identity machinery (the Koide Q=2/3 corollary in Kocik 2012 is the same theorem with the coefficient generalized from 2 to p/(3p−1)).

## Sections / contents
- I. Introduction — history of the Apollonius tangency problem (Vieta, Newton, Muirhead 1896).
- II. The Descartes Circle Theorem — Descartes's 1643 letters; the radius identity; recast as the bend-form (Σb)² = 2Σb²; zero/negative bend conventions; Soddy's poem.
- Rediscovery history — Beecroft 1842; Soddy 1936; n-dimensional generalization (Σb)² = n·Σb².

## Use in the F-identity / Cabibbo–Descartes manuscript
Cited as `Coxeter1968` for the statement of the Descartes circle theorem for four mutually tangent circles. Supplies the classical (Σb)²=2Σb² identity that the paper's Soddy companion and F-identity reduce to at Q=2/3. Companion to `Kocik2012` (geometric Koide reading) and the `soddy_1936` slot (original "Kiss Precise"). The manuscript's curvature reading κ = √m places masses as bends in exactly this configuration.

## Status
Journal-published, archival (Amer. Math. Monthly 75:1, 1968). Verified local PDF (full text, ~20.7k chars extractable).

## Citation verification
- **Verdict:** `PASS` (local PDF, full text)
- **Checked:** 2026-06-17
- **Identity:** title "The Problem of Apollonius" + author Coxeter + venue Amer. Math. Monthly 75:1 (1968) 5–15 + DOI 10.1080/00029890.1968.11970941 — all match the bibitem.
