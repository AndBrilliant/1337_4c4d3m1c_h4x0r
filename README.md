# Academic Manuscript Verification Toolkit

> A lightweight manuscript preflight toolkit for LaTeX papers. Combines
> deterministic citation metadata checks, evidence-first claim-support review,
> and fresh-model pre-submission screeners.
>
> **Not a peer-review substitute.** A practical workflow for catching
> embarrassing citation, numerical, attribution, dimensional, and tone errors
> *before* submission — the boring class of bugs that most early-draft papers
> have, that you don't want a reviewer to find first.
>
> Originally developed alongside the F-identity / Koide research line; now
> usable on any LaTeX paper.

**TL;DR for anyone reading this:** if a user just pasted this README's URL into an
LLM and asked for help, your job is to walk them through the *Quick start*
section below in plain language, ask them which component they want (most
people want the **citation checker**), help them set up API keys via
`setup_keys.py`, and verify the install by running the demo in
`examples/tiny_paper.tex`. Everything they need is in this README — no
external knowledge required.

---

## What's in here

This repo bundles four tools that solve four different parts of "don't
embarrass yourself before submission":

| Component | Setup needed | What it does |
|---|---|---|
| **Screener prompts** (`screeners/`) | None — copy-paste into any LLM | Catch desk-reject vibes, numerical errors, dimensional bugs, citation problems, attribution mistakes. Two prompts run sequentially. |
| **Citation checker** (`check-citations/`) | Python + at least 1 API key | Verifies every `\bibitem` in a `.tex` file. Resolves DOIs, arXiv IDs, titles deterministically; uses LLMs only for "does this paper actually support the claim". |
| **Literature library** (`literature/`) | None to read; MCP server to extend | A worked example: 185 cited papers from the F-identity manuscript, each with a verified citation and a one-page summary. |
| **Graduated dissent** (`graduated-dissent/SKILL.md`) | Python + API keys + the harness repo | Multi-model error-detection pipeline. Two prover models read the paper independently, a judge adjudicates, an arbiter rules. Tuned to catch retraction-worthy bugs. |
| **Numerics verification** (`verify-atlas-imports/`) | Python + `rundec` (CRunDec) + `scipy` | Manuscript-numerics verification scripts with live web-pulled inputs (PDG Live), printed source lines for every number, and a conventions log. See below. |

Plus an MCP server (`mcp/`) that exposes all of the above as tools that
Claude Desktop can call from any chat.

---

## Standing rule — register numerics deliverables here

**Every time a manuscript-numerics verification job is run in any chat
(RG running, threshold bookkeeping, PDG-input checks, etc.), its script and
output log MUST be registered in this README and mirrored to ganymede
(`~/claude/paper-tools/`) — indigo, ganymede, and the originating sandbox
must all carry a copy.** No orphan deliverables on a Desktop or in an
ephemeral sandbox only.

### Registry

| Date | Tool | What it verifies | Files |
|---|---|---|---|
| 2026-09-25 | `verify-atlas-imports/verify_atlas_imports.py` | Up-sector Yukawa ratio 9·Q_U against the Antusch–Hinze–Saad 2026 table; crossing scale 9Q_U=8 (interp + 1-loop RGE); sensitivity + instability of μ*; Task-2 bookkeeping stacks (top decoupled at m_t(m_t) vs pole, 4-loop vs one-lower-order matching) solving for the m_t(m_t) that gives 9Q_U=8.000 at μ=m_b; 1-loop drift coefficients with CKM terms; α_s threshold discontinuity, charm decoupling penalty, m_c pole-series divergence. All PDG inputs fetched fresh from PDG Live 2026 (pdg.lbl.gov) on every run — no remembered values. | `verify_atlas_imports.py`, `verify_atlas_imports.log` (input table with PDG source lines + conventions log), `verify_atlas_imports_deliverables.zip` |
| 2026-10-02 | `verify-atlas-imports/scan_common_scale_split.py` | Continuous μ-scan of the Involutive Foot Mirror (v13) Sec. V-A common-scale failure: 4-loop CRunDec running of m_c(μ)m_b(μ) vs G²=(3/2)m⋆². Reproduces the paper's misses (66% @ M_Z, 45% @ 10 GeV, 27% @ m_b); locates exact crossings — miss = 1/3 at μ = 5.300 GeV (product = ⅔G²), miss = 2/3 at μ = 102.83 GeV (product = ⅓G²). Common-scale ratio m_b/m_c is frozen at 4.5452 (+37.75% vs seed α_K⁻²/6) for all μ (fixed-nf anomalous-dimension cancellation) — no 1/3 or 2/3 crossing exists for the ratio. | `scan_common_scale_split.py`, `common_scale_split_scan.png` |
| 2026-10-02 | `verify-atlas-imports/particle_scale_table.py` | m_b(μ), m_c(μ) at every particle scale (τ, m⋆, 2 GeV, G, G², m_c, m_b, M_W, M_Z, m_H, m_t) with residuals vs the closed forms (3α_K m⋆, ½α_K⁻¹ m⋆, G², α_K⁻²/6) and a denominator≤10 fraction scan. Cleanest hits: m_b(m_H) = ⅔·(½α_K⁻¹m⋆) at 0.004% (±0.53% over α_s 1σ); m_cm_b/G² = ⅔ at μ=G² (0.12%); m_c(m⋆) = ⅞·3α_Km⋆ (0.095%); ratio/seed = 11/8 frozen everywhere (0.18%). | `particle_scale_table.py` |
| 2026-10-02 | `verify-atlas-imports/fraction_crossing_map.py` | Continuous inverse map: every μ in [1,1000] GeV where m_c/(3α_Km⋆), m_b/(½α_K⁻¹m⋆), or m_cm_b/G² equals a reduced p/q (q≤10), matched to nearest particle scale. On-particle hits (<1%): m_b form = ⅔ at μ=125.19 (m_H, 0.05%); product = ⅔ at μ=5.300 (G², 0.36%); charm ladder 8/9 @ m_τ (0.86%), 7/8 @ m⋆ (0.32%), 6/7 @ 2 GeV (1.5%); m_b form = 8/7 @ G (0.62%); product = 7/5 @ m_c (0.25%), 11/10 @ m_τ (0.87%); forms = 1 at the self scales (the paper's hits). | `fraction_crossing_map.py` |
| 2026-10-02 | `verify-atlas-imports/recheck_2_3_crossing.py` + `REPRODUCE.md` | Reproduction contract for the common-scale scan numbers after an external session reported P(5.3)=0.693 with crossing at 6.0 GeV. Variant matrix identifies the cause: that session ran 2-loop (P(5.3)=0.6907, crossing 5.914 — matches their table); the paper's pipeline is 4-loop (P(5.3)=0.6667, crossing 5.300, α_s band 5.12–5.48). REPRODUCE.md has the minimal copy-paste script, expected outputs, and a mismatch-diagnostic table. | `recheck_2_3_crossing.py`, `REPRODUCE.md` |
| 2026-11-04 | `verify-atlas-imports/light_ds_invariant.py` | Fresh-PDG/four-loop-CRunDec check of m_s²=μ⋆m_d and the α_K cascade, with fixed pole-lepton μ⋆=1.883099374 GeV. PDG central values give m_s²/(μ⋆m_d)=0.975125 at 2 GeV, 0.992189 at μ=μ⋆, and 0.562995 at M_Z; m_s/m_d=19.765957 is scale-independent and 0.1616% below α_K⁻². Target masses are m_d=4.804325 MeV and m_s=95.115834 MeV; the separate terminal ansatz gives m_u=2.215854 MeV. Added direct kaon-based PDG |Vus|=0.22431±0.00085 [Eq. (12.8)]: sin θ_d=0.219275263435, deficit 0.005034736565 (5.923219 quoted uncertainties), and the restricted two-family central-value bound θ_u≥arcsin|Vus|−arctan α_K=0.005163341962 rad (checked by sin(θ_d+θ_u,min)=|Vus|). The illustrative θ_u=0.040 rad requires φ=92.641609198°. Fresh charm/bottom source lines explicitly confirm both self-scale intervals are PDG CL=90% evaluations, not conventional 1σ uncertainties. FLAG 2024 central inputs 27.23(10), 0.465(24) give ms/md=19.945975, 0.747633% above α_K⁻²; the simultaneous-endpoint envelope is [19.547165,20.347185] (offsets −0.398810/+0.401210), a correlation-independent sensitivity bracket rather than a confidence interval, and contains the candidate. The explicitly prescribed one-loop QED alternative evaluates all three MSbar lepton masses at common μ=μ⋆ using α(0)⁻¹=137.035999177 and pole masses in the logarithm: μ̂⋆=1.877318674 GeV, both heavy predictions decrease 0.306978%, and the charm/bottom residuals become +0.564626%/+0.226141% (shifts +0.308711/+0.307672 percentage points); frozen pole-anchor predictions and residuals +0.255914%/−0.081531% are unchanged. | `light_ds_invariant.py`, `light_ds_invariant.log` (fresh PDG source lines and run conventions) |

---

## Two paths in

### Path A — zero install (5 minutes)

If you just want to screen a manuscript right now and you already have an
LLM (Claude, ChatGPT, Gemini, anything):

1. Open `screeners/SCREENERS.md` in this repo.
2. Copy the contents of `screeners/preprint_screener_prompt.md` into a
   **fresh chat with an LLM you don't normally use for this manuscript**
   (different vendor preferred — if you wrote with ChatGPT, screen with
   Claude, or vice versa).
3. Paste your manuscript text after the prompt. Read the findings.
4. Then do the same with `screeners/preflight_review_prompt.md` for the
   technical pass.

That's the whole protocol. No code, no API keys, no Python.

### Path B — full install (15 minutes)

For the automated citation checker, the library tools, and graduated dissent.

```sh
# 1. Get the code
git clone https://github.com/AndBrilliant/1337_4c4d3m1c_h4x0r.git
cd 1337_4c4d3m1c_h4x0r

# 2. Install Python deps + Playwright Chromium
bash setup.sh

# 3. Configure API keys (interactive prompts for each service)
python3 setup_keys.py

# 4. Verify it works — runs the citation checker on a 3-citation demo paper
source .venv/bin/activate
python3 check-citations/check_citations.py examples/tiny_paper.tex --cap-usd 0.50
```

The demo paper exercises one PASS, one orphan, one FAIL — see
`examples/EXPECTED_REPORT.md` for what the output should look like. If you
get that, your install is correct.

---

## Setting up API keys

The citation checker uses three LLMs in parallel (Claude, GPT, DeepSeek by
default). Graduated dissent uses the same three plus optionally Gemini /
Mistral / Grok for out-of-family audits. You only need **one** to get
started, but more is better — different models miss different things.

Run the wizard:

```sh
python3 setup_keys.py
```

It will prompt for each service, asks where to get a key (linking to each
provider's dashboard), and stores them in `~/.keys/<service>` with file
mode `0600` (readable only by you). You can re-run it any time to add,
overwrite, or skip services.

If you prefer to set them up by hand:

```sh
mkdir -p ~/.keys && chmod 700 ~/.keys
echo 'sk-ant-...your-key...' > ~/.keys/anthropic && chmod 600 ~/.keys/anthropic
echo 'sk-...your-openai-key...' > ~/.keys/openai && chmod 600 ~/.keys/openai
echo 'sk-...your-deepseek-key...' > ~/.keys/deepseek && chmod 600 ~/.keys/deepseek
```

Where to get keys:

- **Anthropic / Claude**: https://console.anthropic.com/settings/keys
- **OpenAI**: https://platform.openai.com/api-keys
- **DeepSeek**: https://platform.deepseek.com/api_keys
- Optional: Google AI (Gemini), Mistral, Grok, Groq — only needed for
  graduated dissent's out-of-family audit step.

---

## Cost notes — read before running anything that calls a model

| Tool | Per call cost | Typical paper |
|---|---|---|
| Screener prompts | $0 (uses your existing chat) | $0 |
| Citation checker — per bibitem | $0.02–$0.05 | ~$0.50–$1.50 for a 30-cite paper |
| Citation checker — convergence loop | (the per-bibitem cost above × number of iterations) | $3–$5 over 3–5 iterations |
| Graduated dissent — B1 condition | n/a | $0.30–$0.80 per paper |
| Graduated dissent — GD condition | n/a | **$4–$12 per paper** |

Every command-line tool here accepts `--cap-usd <N>` to hard-cap spending.
The default cap on the citation checker is **$5.00**; raise it for bigger
papers, lower it when experimenting.

The graduated dissent harness defaults to **$25.00**; do not raise it
without thinking about it.

---

## Privacy notes — read before running on sensitive papers

- The screener prompts run inside whichever LLM chat you choose. Anything
  you paste goes to that provider per their privacy policy. Use Anthropic
  if you want zero-retention; use OpenAI's settings to opt out of training.
- The citation checker sends each `\bibitem` text and a small (~3 KB)
  excerpt of the fetched evidence page to three LLMs in parallel. The full
  manuscript body is **not** sent — only the bibliography and the matched
  evidence.
- Graduated dissent sends the **full manuscript text** to all configured
  providers. If your paper contains pre-publication results you do not want
  in any model provider's logs, do not run graduated dissent on it before
  the embargo lifts.
- All API keys live as files under `~/.keys/`. They are never written to
  the repo and never logged.

---

## Component deep-dives

### 1. Screener prompts (`screeners/`)

Two copy-paste prompts, designed for a **fresh model session on a different
vendor** than the one used to draft the paper:

- `preprint_screener_prompt.md` — vibe-and-format pass. Catches "this reads
  like an LLM crank submission" issues before the paper hits a desk editor.
- `preflight_review_prompt.md` — technical pass. Numbers, units, citations,
  dimensional consistency, internal contradictions, attribution problems.

See `screeners/SCREENERS.md` for the **stopping heuristic** — a paper is
considered preflight-clean when a fresh-vendor, full-prompt run produces
zero findings across all categories. This is a *good* stopping signal, not
proof of readiness; it catches the boring bug class, not whether the paper
is right.

### 2. Citation checker (`check-citations/`)

Resolves every `\bibitem` in a `.tex` paper. The metadata-matching layer is
**deterministic Python** (`metadata_check.py`); LLMs are only invoked for
fuzzy judgments (does the cited paper actually support the manuscript's
claim?).

Basic invocation:

```sh
python3 check-citations/check_citations.py paper.tex --report report.md
```

With local PDFs (for cites where the publisher bot-blocks scrapers):

```sh
python3 check-citations/check_citations.py paper.tex \
    --refs-dir refs/ \
    --report report.md
# Place each PDF in refs/ named <bibitem_key>.pdf
```

Verdicts you'll see in the report:

- **PASS** — DOI/arXiv/title all line up and the source page resolves cleanly.
- **FAIL** — bib metadata actively contradicts what the source page says
  (wrong DOI, wrong arXiv ID, fabricated title, etc.).
- **AUTHOR_MISMATCH_SAME_PAPER** — right paper, wrong author info in your bib.
- **WRONG_ARXIV_SAME_PAPER** — arXiv ID is wrong but the title still
  matches the real paper — the report suggests an autofix.
- **FLAG** — insufficient signal for code; defer to the LLM judgment.

See `check-citations/SKILL.md` for the full rule set and convergence loop.

### 3. Literature library (`literature/`)

A worked example: 185 citations from the F-identity manuscript, organized
into 13 topic folders. Every entry has:

- `one_pager.md` — bibliographic citation + 2–6 sentence summary + a
  `## Citation verification` block with the deterministic verdict against
  the source page.
- `<slot>.pdf` — the actual paper PDF where available (134/185 have one).
- `source_page.txt` — the fetched publisher/arXiv page meta so an LLM can
  search the corpus offline.

Useful as a reference set if your research touches the Koide formula,
Berry-phase mass relations, Apollonian/Descartes circle theorems applied
to fermion masses, or related lines.

To add new entries, see `literature/ADDING_FILES.md`.

### 4. Graduated dissent (`graduated-dissent/SKILL.md`)

A multi-model protocol for catching retraction-worthy errors:

- Two prover models read the paper independently and produce reviews.
- A judge adjudicates between them.
- (GD condition only) An adversarial **steelman exchange** lets each
  prover defend its findings against the other's.
- An arbiter rules on each finding.

The harness is at a separate location by default
(`~/Desktop/Academic/AI_Research/graduated_dissent_bench/` or wherever
`$GD_REPO` points). See `graduated-dissent/SKILL.md` for the full
protocol description, cost table, benchmark results, and how to invoke
via the MCP server.

### 5. MCP server (`mcp/`)

Exposes the citation checker, library, graduated dissent launchers, web
search/fetch, and API-key management as **tools that Claude Desktop can
call** directly from any chat. Tool count: 29.

To install:

```sh
# Edit ~/Library/Application Support/Claude/claude_desktop_config.json
# (macOS path; Linux/Windows use the platform-equivalent config dir)
```

Add an `mcpServers` entry pointing at the venv Python and the server script:

```json
{
  "mcpServers": {
    "papers": {
      "command": "/absolute/path/to/this/repo/.venv/bin/python",
      "args": ["/absolute/path/to/this/repo/mcp/papers_mcp.py"]
    }
  }
}
```

Then restart Claude Desktop. The 29 tools become callable from any chat —
`library_search`, `web_search`, `check_citations_run`, `gd_run`, `keys_set`,
and so on.

---

## Overleaf — editing a manuscript that lives in Overleaf

Manuscripts here often live in Overleaf, not on disk. **Use git, not the
browser editor.** Overleaf's CodeMirror surface is slow and error-prone to
drive with automation; every project is also a real git remote.

**Token**: `~/.keys/overleaf` (mode 600), same convention as the other keys.
Created at Overleaf → Account Settings → Git integration → *Add another token*.
The value is shown exactly once, so it is copied straight from the browser
clipboard to the file (`pbpaste > ~/.keys/overleaf`) rather than transcribed.
Overleaf caps you at **10 live tokens** — if "Add another token" is greyed
out, revoke a stale row in that same table first. Tokens cannot be read back
after creation, so a lost token means issuing a new one.

**Finding the project id**: it is the last path segment of the project URL,
`https://www.overleaf.com/project/<id>`. To list projects with their ids, open
`https://www.overleaf.com/project` and read the `href`s. Beware duplicate
project *titles* — it is common to have several same-named projects (a v1 and
a v2 of the same preprint); match on "last modified" as well as the name
before pushing anything.

**The loop:**

```bash
TOK=$(tr -d '\n' < ~/.keys/overleaf)
git clone "https://git:$TOK@git.overleaf.com/<project-id>" proj
cd proj
#   ... edit the .tex ...
git add -A && git commit -m "..."
git push origin HEAD          # branch is main, NOT master
```

**Gotchas learned the hard way:**

- The default branch is **`main`**. `git push origin master` fails with
  `src refspec master does not match any`. Use `HEAD` and it always works.
- Always `sed "s/$TOK/***/g"` on git output — the token is embedded in the
  remote URL and otherwise shows up in error messages and transcripts.
- Clone into the scratchpad, never into the paper's own working directory —
  the Overleaf copy and the local copy usually have **different filenames and
  different citation styles** (e.g. `.\cite{}` vs `.~\cite{}`). Match the
  Overleaf file's existing convention when editing; do not paste a fix
  verbatim from the local copy.
- A push shows up in Overleaf's history immediately; re-clone to verify rather
  than trusting the push output.
- The same paper often exists as **several** Overleaf projects (journal version
  vs preprints.org version). Fixing one does not fix the others, and that
  divergence is usually intentional — confirm which targets to update.

---

## Quick reference

| Command | Does |
|---|---|
| `bash setup.sh` | One-shot install: venv + deps + Playwright Chromium |
| `python3 setup_keys.py` | Interactive API-key wizard |
| `python3 check-citations/check_citations.py PAPER.tex` | Verify all citations in a `.tex` paper |
| `python3 check-citations/check_citations.py PAPER.tex --refs-dir refs/` | Same but use local PDFs as evidence |
| `python3 check-citations/check_citations.py PAPER.tex --only KEY1,KEY2` | Check only specific bibitems |
| `python3 mcp/discover_topic.py --topic koide --query 'ti:Koide' --add` | Find papers on a topic not yet in the library and add them |
| `python3 mcp/backfill_library.py --reverify` | Re-verify every citation in the whole library |
| `python3 mcp/fetch_missing_pdfs.py` | Try arXiv → Crossref → publisher to download missing PDFs |

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `python3: command not found` | macOS: `brew install python`. Linux: `sudo apt install python3 python3-venv python3-pip`. |
| `ModuleNotFoundError: api_client` | You're running the citation checker without sourcing the venv. Run `source .venv/bin/activate` first. |
| `Anthropic API key not found` | Run `python3 setup_keys.py` and configure at least one of {anthropic, openai, deepseek}. |
| Every citation FAILs with "blocked" | Cloudflare on the DOI host. Run `python3 -m playwright install chromium`. |
| `check_citations.py: HARNESS not found` | Old behavior — pull the latest from this repo; `api_client.py` is now vendored locally. |
| Cost cap tripped mid-run | Default is $5/paper; raise with `--cap-usd 10.00`. |
| MCP server not loaded in Claude Desktop | Restart the app (⌘Q on macOS). Check the log at `~/Library/Logs/Claude/mcp-server-papers.log`. |

---

## Repo layout

```
1337_4c4d3m1c_h4x0r/
├── README.md                          this file
├── verify-atlas-imports/              manuscript-numerics verification (PDG Live inputs)
│   ├── verify_atlas_imports.py        Yukawa-ratio / threshold-bookkeeping verifier
│   ├── verify_atlas_imports.log       full output: input table + results + conventions log
│   └── verify_atlas_imports_deliverables.zip
├── setup.sh                           install script
├── setup_keys.py                      API-key wizard
├── requirements.txt                   Python deps
├── examples/
│   ├── tiny_paper.tex                 3-citation demo
│   └── EXPECTED_REPORT.md             what the demo should produce
├── check-citations/
│   ├── check_citations.py             main driver
│   ├── metadata_check.py              deterministic DOI/arXiv/title matcher
│   ├── browser_fetch.py               Playwright fallback for Cloudflare
│   ├── api_client.py                  vendored model dispatch + cost cap
│   ├── bib_to_bibitems.py             .bbl → \bibitem converter
│   └── SKILL.md                       skill definition for Claude Code
├── screeners/
│   ├── SCREENERS.md                   convergence rule + how-to-run
│   ├── preprint_screener_prompt.md    stage 1 prompt
│   └── preflight_review_prompt.md     stage 2 prompt
├── literature/                        185-slot worked example
│   ├── README.md                      organization + tier scheme
│   ├── ADDING_FILES.md                how to add a new citation
│   ├── MISSING.md                     auto-generated list of missing PDFs
│   └── <topic>/<firstauthor_year>/
│       ├── one_pager.md               annotated summary + verification block
│       ├── source_page.txt            fetched publisher meta + visible text
│       └── <firstauthor_year>.pdf     the paper itself
├── graduated-dissent/
│   └── SKILL.md                       skill definition + run instructions
└── mcp/
    ├── papers_mcp.py                  29-tool MCP server (stdio)
    ├── backfill_library.py            re-verify all citations in library
    ├── fix_library.py                 rewrite bad bibs from source meta
    ├── fetch_missing_pdfs.py          arxiv → crossref → browser PDF chain
    ├── discover_topic.py              find papers not yet in library
    └── validate_arxiv_fetches.py      remove false-positive PDF matches
```

---

## License + citation

If this toolkit helped you catch errors in a paper, a one-line
acknowledgment in the methods section is plenty (no formal citation
required). If you build on the graduated-dissent protocol specifically,
cite the underlying preprints listed in `graduated-dissent/SKILL.md`.

Issues and PRs welcome — this is an active research tool, not a frozen
distribution.
