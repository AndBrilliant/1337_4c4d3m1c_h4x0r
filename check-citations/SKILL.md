---
name: check-citations
description: Verify every citation in a LaTeX paper. Deterministic DOI/arXiv/title/author matching in code; LLMs only for fuzzy claim-support. Requires a readable local <key>.pdf (>=3000 chars of text) in ~/refs/ or --refs-dir before any LLM call - no PDF = automatic fail. Drive as a convergence loop, not one-shot.
whenToUse: When asked to check citations, verify a bibliography, confirm every reference resolves, or validate claim support in a .tex manuscript
---

# check-citations (v4.1)

Verifies every citation in a LaTeX manuscript. The metadata-matching layer is **deterministic code** (`metadata_check.py`); LLMs are reserved for fuzzy judgments (claim support, archival quality).

## v4.1 — Phase I PDF hard lockout + deterministic gate (BINDING)

v4.1 makes a false green light **programmatically impossible**. Two hard stops:

**Phase I — PDF hard lockout (runs FIRST, before any LLM call).** Every
citation must have a readable local PDF before the audit starts. The
acquisition ladder (`open/preprint → journal → github → sci-hub`, sci-hub ON by
default) runs up-front for every key. If **any** source is unobtainable, the
whole run STOPS (exit `4`), prints the missing papers with their DOI/arXiv
http links for the user to obtain, and makes **zero** model calls. A manuscript
that can never pass the gate must not cost model money to audit.

**Phase II — the deterministic gate.** The auditor emits `citation_audit.json`
(a canonical three-state PASS/FAIL/UNKNOWN record) and reports only
`AUDITOR RUN: COMPLETED`/`ABORTED`. It **never** decides publication readiness.
A separate executable — `publication_gate.py` — is the *only* thing that can
emit `PUBLICATION READINESS: PASS`:

```bash
python ~/claude/paper-tools/check-citations/publication_gate.py citation_audit.json
```

The gate applies a strict schema, independently re-verifies the input hashes
and the cited-key set against the CURRENT files, then ANDs **every** mandatory
predicate (build, citation_keys, each bibliography entry's identity/metadata/
fulltext/source_type_policy, each occurrence's claim_support/claim_strength/
quantitative/quotation, consistency). Any `UNKNOWN`/`FAIL`/absent field is
false. On PASS it writes `.publication_ready` (hashes + timestamp); on any
failure it deletes `.publication_ready` and writes `.publication_failed`. Exit
`0` = PASS, `1` = FAIL.

Manual overrides are **record-only**: they may supply new evidence, never
bypass a required predicate. A missing full text is `fulltext != PASS` and
fails the gate no matter what.

Full spec: `ARCHITECTURE.md` beside this file. Tests:
`tests/test_publication_gate.py`.

## v4.0 — the publication gate (BINDING)

v4.0 turns the checker from a *report* into a *gate*: the run ends in an explicit
`PUBLICATION READINESS: PASS`/`FAIL` verdict with strict exit codes, and nothing
becomes PASS silently.

- **Final gate + exit codes** — reaching the end of the program is not success.
  `0` = PASS (no blockers), `1` = FAIL (every unresolved blocker is listed), `3`
  = ABORTED (an input file changed mid-run). The report's last block enumerates
  the blockers; there is no "close enough".
- **Occurrence-level claim audit** — each `\cite{key}` occurrence is checked
  individually (the checker extracts every occurrence, not just "is the key
  cited somewhere"). A citation is judged on its **worst** occurrence, and a
  verbatim-quote citation whose quoted wording is not in the paper text is a
  FAIL even if the surrounding claim is fine. This catches "the quote is a
  paraphrase with quote marks" and "one of three claims about a paper is
  wrong".
- **Model-unavailable ≠ dissent (A12)** — a model that errors out (API outage,
  PARSE_ERROR) does not vote against the citation; it leaves the panel
  incomplete (`MODEL PANEL INCOMPLETE`), which still blocks PASS until a full
  panel has seen it. Two agreeing models + one crashed is not a 2/3 PASS.
- **Manual-override ledger (E)** — `refs_dir/overrides.json`
  (`{key: {evidence, rationale, by, ts}}`) converts a *non-identity* FAIL into a
  recorded PASS with a written rationale. It can **never** rescue a
  wrong-paper (identity) FAIL. Use it for books, paywalled sources, and — with
  an evidence-backed rationale — false negatives where the claim is verifiably
  correct but the LLM could not see it (e.g. the passage sits past the excerpt,
  or a PDF layout artifact broke a verbatim quote). An override without a
  rationale is a checker bug.
- **Canonical JSON (A16)** — `--json out.json` emits per-key per-model
  `v4_verdict` + occurrence objects + `gate.blockers`, with consistency
  assertions that fail the run on contradictory state.
- **SHA-256 staleness abort** — the manuscript + bib are hashed at start; if
  either changes during the run, the run aborts (`exit 3`) rather than emit a
  report against a moving target.
- **Duplicate-key check** — the `.bib`/`\bibitem` scan flags a key defined
  twice (previously silently shadowed).

## v3.6 — the bibliographic-completeness lint (BINDING)

**True is not findable.** Identity (DOI/arXiv/title/author) and claim-support can
BOTH pass for an entry like `Madaan et al., Self-Refine, 2023.` printed with no
venue, no volume, no pages. That is exactly the class of defect journal referees
desk-reject over (JACIII desk reject, 2026-09: "Many references are not fully
accessible because their journal (or proceedings) titles, volume numbers, and
page numbers are missing") — and no earlier layer of this skill could see it,
because v2–v3.5 only ever asked *does this cite point to the right real paper,
and does it support the claim?* — never *does the entry itself carry the fields a
reader needs to locate the paper?*

Now enforced by a deterministic, free lint over the **original `.bib`**
(`--bib refs.bib`; auto-detected from `\bibliography{...}` beside the `.tex`, so
pass `--bib` explicitly when checking a `bib_to_bibitems.py`-converted copy):

| entry type | fields REQUIRED (missing → entry can never be unanimous PASS) |
|---|---|
| `@article` | journal + volume + pages |
| `@inproceedings` / `@conference` | booktitle + pages |
| `@incollection` | booktitle + publisher + pages |
| `@book` | publisher |
| `@misc` | eprint OR howpublished OR note (preprint rule) |

Advisories (reported, do not block): missing DOI when there is no arXiv eprint;
`@misc` cited as arXiv-only (check for a published version with venue/volume/
pages — the local lint cannot know publication status, the human must). The
report gains a "Bibliographic completeness" section listing every entry with
its missing fields.

## v3.5 — the mechanical PDF lock (BINDING)

**No readable local PDF → automatic HARD FAIL, before any LLM call.** This is a mechanical pre-LLM gate, not a judgment:

- For each `\bibitem{key}`, the checker requires a file named exactly `<key>.pdf` in `--refs-dir` (or `~/refs/`, or the literature stash) that yields **≥ `FULL_TEXT_MIN_CHARS` (3000)** of `pdftotext`-extractable text.
- **No file** → `no_pdf` HARD FAIL. **File present but scanned/empty** (e.g. a Project Euclid image scan, 368 chars) → `pdf_no_text` HARD FAIL — OCR it (`ocrmypdf`, or `pdftoppm` + `tesseract … pdf`) and rerun.
- The model layer is **never reached** for these. Zero API spend on un-verifiable citations.
- The deterministic **Crossref identity check still runs** (free, never bot-blocked) so a *fabricated* DOI is labeled `METADATA FAIL` even with no PDF — but identity alone can never upgrade a no-PDF citation to PASS. Claim-support is judged only against the actual paper text.
- Rationale: a publisher landing page or a Crossref record proves a citation *points to a real paper*, not that the paper *supports the manuscript's claim*. Verifying support without the text is verification-in-name-only. That is the exact hole this lock closes.
- Escape hatch: `--no-pdf-required` restores the older URL-fallback behavior (not recommended).

### The acquisition ladder (automatic, in strict order)

On a missing PDF, `acquire_pdf()` tries to fetch one itself, **in this order**, and stops at the first VERIFIED hit:

1. **OPEN / PREPRINT** — Unpaywall (`api.unpaywall.org/v2/<doi>`), Semantic Scholar (`openAccessPdf`), OpenAlex (`oa_url` / `pdf_url` / per-location), arXiv (by eprint id, else title search), institutional repositories. Legal, free, **preferred**.
2. **JOURNAL** — the publisher's own PDF via the Crossref `link` records / DOI. Usually paywalled or bot-blocked, but tried.
3. **LAST RESORT — shadow-library mirrors.** Sci-Hub and **Anna's Archive / LibGen** — **both ON by default** (Drew, 2026-10-08: "default to allow Anna's Archive, Sci-Hub, all of that"). Sci-Hub by DOI (`sci-hub.ru`, DDos-Guard+ALTCHA — the ALTCHA is a solvable proof-of-work, see below); Anna's Archive / LibGen for **books** (`libgen.li/index.php?req=<title>`, prefer the `pdf` format). Disable with `--no-scihub`.

When the **whole ladder fails**, the citation HARD-FAILS with a `PAYWALL/BOT — you MUST download it by hand` message. The skill does **not** silently pass it, and does **not** keep retrying — it stops and tells the user to fetch the PDF manually (and gives the DOI).

**Verify-before-save (mandatory).** A downloaded PDF is written to `~/refs/<key>.pdf` only if it (a) starts with `%PDF`, (b) yields ≥ `FULL_TEXT_MIN_CHARS` of text, (c) the **title** tokens overlap ≥ 60%, AND (d) the **first-author surname appears in the body**. Title alone collides — a 2009 Nature paper and a 2021 arXiv paper both titled *"Early warning signals for critical transitions…"* share every title word; only the author check (`Scheffer` ∉ the arXiv impostor) rejects it. Never hand over or save a source you have not resolved to the right paper.

### The three no-PDF-no-audit guards (defense in depth)

The "you can never audit a citation without a PDF" rule is enforced at **three** independent points — bypassing one still hits the others:

- **Guard #1** — `gather_evidence` classifies a missing/scanned PDF as `no_pdf` / `pdf_no_text`, which `is_hard_fail` turns into a HARD FAIL before the model loop.
- **Guard #2** — immediately before the LLM dispatch, `if not ev.has_full_text → HARD FAIL, skip`.
- **Guard #3** — `build_prompt` itself `raise`s if asked to build an LLM prompt without full-text evidence.

Plus the PASS gate: `unanimous_pass` requires `ev.has_full_text`, so even a green model vote can't pass a metadata-only citation.

**Code lives at `~/claude/paper-tools/check-citations/`** — `check_citations.py` (driver) and `metadata_check.py` (deterministic matcher). The companion screener prompts live next door at `~/claude/paper-tools/screeners/`.

## When to invoke

- "check citations in tmp.tex"
- "verify the bibliography for <paper>"
- "make sure every reference resolves"
- "find orphaned citations"
- "make the paper clean" (when context is a .tex with cites)

## v3 design — what's deterministic vs LLM

The previous version asked LLMs four questions per citation, including "does the bibitem's metadata match what the evidence reports?" — a fuzzy judgment models hallucinated either way on. v3 splits the job:

**Deterministic (code in `metadata_check.py`, every rule justified inline):**
- `url_resolves` — HTTP status check (already deterministic).
- DOI match — case-folded exact-equality after whitespace strip.
- arXiv ID match — case-folded equality after stripping `vN` version suffix.
- Title match — aggressive normalization (strip LaTeX / punctuation / whitespace; lowercase) then **substring containment in either direction**. Rejected alternatives (Levenshtein with threshold, word-overlap fraction) are noted in the docstring of `normalize_title()`.
- **Author match (v3.1)** — extract surnames from both bib and source. The bib's *first* surname must appear in the source's surname set; if the bib lists multiple distinct authors (not truncated by `et al.`), all of them must appear. Catches the "wrong first author" class of error (e.g. bib says `Jiayi Li et al.` for a paper actually by `Jiayi Ye et al.`). Triggers `FAIL` separately from title — the same paper can match by DOI/arXiv/title but still have a fabricated author list.

**LLM (3 models in parallel, only when deterministic check doesn't already decide it):**
- `supports_claim` — does the cited paper actually support the manuscript's specific claim? Quote evidence.
- `standard` — archival source? (rule is fuzzy because GitHub-without-DOI is borderline depending on venue policy.)

## Local PDF stash discovery (v3.3, BINDING)

Before fetching anything from the web or declaring HARD FAIL, `gather_evidence` probes these locations in order:

1. **`<refs_dir>/<key>.pdf`** — the active `--refs-dir` (existing behavior).
2. **`~/refs/<key>.pdf`** — the user's personal PDF cache (exact-key match, case-preserving).
3. **`~/claude/paper-tools/literature/<topic>/<slot>/<slot>.pdf`** — the curated literature library. The cite-key is converted to snake_case (`KaneMele2005` → `kane_mele_2005`) and the library is globbed for matching slots across all topic folders. Both `<slot>/<slot>.pdf` and fuzzy substring matches are tried.

**When a fallback hit is found, the PDF is copied into `<refs_dir>` as `<key>.pdf`** so subsequent runs find it directly without re-traversing the stash.

**Hard rule — library PDFs only.** The library is consulted only for the PDF *file itself*. Its metadata sidecars (`one_pager.md`, `TOC.md`, `RESEARCH_REPORT_*.md`) are **never** read by the verifier — they can be stale, partially reconstructed, or LLM-summarized and would defeat the audit. The PDF bytes are the evidence; everything else in the library is hearsay.

This applies to the assistant driving the loop too: when a citation HARD-FAILs, **before** asking the user for a manual PDF, check `~/refs/` and the library yourself for any PDF that might match the cite-key under a non-obvious naming convention. The code auto-checks these locations, but if the slot name doesn't match the cite-key by the snake_case rule, a manual symlink / copy into `<refs_dir>` (or into `~/refs/` for global reuse) recovers it without a web fetch.

## What it does

1. Parses `\bibitem{key}` entries and every `\cite{...}` call in the body.
2. Reports **orphans**: bibitems never cited, and cites with no bibitem.
3. For each bibitem, resolves evidence: **(a) local PDF stashes** per the discovery rules above, otherwise **(b)** the canonical URL (DOI > arXiv > raw URL).
4. **Classifies the fetch BEFORE calling LLMs**:
   - `ok` — substantive content, proceed.
   - `blocked` — Cloudflare / cookie wall / "Redirecting" stub → **HARD FAIL**, no LLM call.
   - `http_error` — 4xx/5xx → **HARD FAIL**.
   - `network_error` — timeout/DNS → **HARD FAIL**.
   - `no_url` — ISBN-only book → LLM still called on bibitem text alone.
5. **Runs the deterministic metadata check.** Outcomes:
   - `PASS` — DOI or arXiv ID exact-match (and title matches if both IDs and titles present), or title substring containment. → Proceed to LLM `supports_claim` / `standard`.
   - `FAIL` — DOI/arXiv/title actively disagree → **no LLM call**, the citation points to a different paper than the bib claims. Surfaced in the "Metadata FAILs" section of the report.
   - `WRONG_ARXIV_SAME_PAPER` — arXiv IDs differ but titles agree → autofix surfaced (swap the eprint, no body text change needed).
   - `FLAG` — insufficient signal for code to decide; LLM `supports_claim` runs as usual.
6. Aggregates: PASS = deterministic PASS + unanimous LLM PASS. FAIL = anything else.

**Why the hard-fail behavior matters.** Previous versions let `opus` pass landmark citations from prior knowledge even when the URL returned 403, because "the model knows it's a real paper." Defeats the audit. New rule: no evidence, no LLM verdict, automatic FAIL. Drop a PDF at `<refs_dir>/<key>.pdf` to recover.

## BINDING — run this in a convergence loop, not one-shot

When invoking this skill, you (the assistant) are expected to drive it as a loop. The loop **uses the deterministic verdict to decide which kind of fix is needed**:

1. Run the verifier; read the report.
2. For each non-PASS entry, classify by the deterministic verdict and act:

   | Deterministic verdict | Action |
   |---|---|
   | `FAIL` (different paper) | **Hallucinated cite — present alternative candidates to the user.** Search arXiv / INSPIRE / Google Scholar for what the surrounding manuscript text actually wants to cite. Surface 1–3 options for the user to pick. Don't auto-replace. |
   | `WRONG_ARXIV_SAME_PAPER` | **Auto-apply the eprint swap.** Don't bother the user — same paper, just a wrong-ID typo. Update the bib and rerun. |
   | `PASS` + LLM `supports_claim` FAIL | **Wording or numerical mismatch.** Present a before/after rewrite to the user, **one at a time**, for approval. The user must approve each rewrite before it lands in the .tex. |
   | `PASS` + LLM `standard` FAIL | Non-archival source (GitHub w/o DOI, etc.). Tell the user; recommend Zenodo deposit. Not auto-fixable. |
   | `HARD FAIL` (bot-block) | Goes into the **Bot-blocked URLs table at the end of the report** for the user to manually grab PDFs. Do NOT keep looping on these — surface, stop, wait for the user. |
   | `HARD FAIL` (404 / true unfindable) | Surface as unfindable. Stop the loop. |

3. Continue until convergence: zero non-PASS entries, or the only remaining items are user-blocked (manual PDF needed / source genuinely doesn't exist).

The only stopping conditions are: (a) convergence, (b) the remaining issues all require user action you cannot take on your own.

## How to invoke

API keys load automatically from `~/.keys/{anthropic,openai,deepseek}`.

```bash
VENV=~/claude/paper-tools/.venv/bin/python
SCRIPT=~/claude/paper-tools/check-citations/check_citations.py

# Default: full report to stdout, $5 cap, 3 models in parallel
$VENV $SCRIPT <path/to/paper.tex>

# Write a Markdown report
$VENV $SCRIPT paper.tex --report report.md

# Use local PDFs in addition to URLs (recommended for any paper with
# bot-blocked publishers — APS, Elsevier, T&F, Springer paywall, etc.)
$VENV $SCRIPT paper.tex --refs-dir <dir>/refs

# Spot-check a subset of keys
$VENV $SCRIPT paper.tex --only Shulga2026,FLAG2024

# Raise the cap for a long bibliography
$VENV $SCRIPT paper.tex --cap-usd 15.00
```

### Argument summary

| flag         | default | meaning                                                       |
|--------------|---------|---------------------------------------------------------------|
| `<tex>`      | required| Path to the manuscript .tex                                    |
| `--bib`      | auto    | Original `.bib` for the v3.6 completeness lint (auto-detected from `\bibliography{}` beside the tex; pass explicitly for converted copies) |
| `--refs-dir` | none    | Directory of `<key>.pdf` files. Used in place of URL fetch.   |
| `--report`   | stdout  | Write Markdown report to this path                            |
| `--json`     | none    | Write canonical JSON (per-key per-model v4_verdict + gate)    |
| `--cap-usd`  | 5.00    | Hard cost ceiling; harness aborts before exceeding            |
| `--workers`  | 3       | Parallel model calls per citation                             |
| `--only`     | (all)   | Comma-separated bibitem keys to verify (debugging)            |
| `--allow-scihub` | off  | Permit the Sci-Hub last-resort step in the acquisition ladder |

### Cost expectation

Cheaper than v2 — deterministic verdicts skip LLM calls. HARD FAILs and metadata FAILs are free. Citations that reach the LLM cost ~$0.02–$0.05 (3 models × cached prompt). A 30-entry bibliography typically lands at $0.50–$1.50 per pass. Plan ~$3–$5 for a full convergence loop.

## Browser-automation fallback (v3.2)

When `fetch_url()` classifies as `blocked` or `http_error`, the driver auto-invokes `browser_fetch.fetch_url_browser()` (Playwright + headless Chromium). This defeats Cloudflare's "Just a moment..." JS challenge that protects many publishers and returns the landing page's metadata (title, citation_* tags, body text) — sufficient for the deterministic metadata check to PASS.

**Install once per machine:**
```bash
pip install playwright              # in the bench venv
python -m playwright install chromium
```

If Playwright is not installed, the driver still works — the bot-blocked entries just remain HARD FAIL and the user must grab a PDF.

**What the browser fallback handles:**
- Cloudflare interstitial challenge (defeats with anti-detection flags + navigator.webdriver spoof + viewport sizing + real UA).
- OneTrust cookie-consent banners (clicks "Accept All" / similar on Oxford, Elsevier, Springer, T&F).
- Recovers landing-page metadata cleanly — the citation checker only needs that.

**What it does NOT handle:**
- Direct PDF GETs through Cloudflare (OUP, Elsevier 403 `/article-pdf/...` URLs even with valid session cookies). The user must grab those manually in a real browser.
- Real paywalls (paid content like vintage APS PRL articles). No bypass; user needs institutional access or to purchase.

## Local acquisition stack (ganymede — USE THESE, don't hand off prematurely)

Full inventory of what this box can do for acquisition. Reach for these before telling the user "grab it by hand". (Note: `~/.claude/skills/check-citations/SKILL.md` is the same file — hardlinked.)

- **Real browser** — `/home/Drew/bin/gui-validate` (scratch Xvfb + real Chrome + `xdotool` + `import -window root`). `start [url] | open <url> | shot <png> | click <x> <y> | type <text> | key <keys> | display | stop`. This is the SANCTIONED browser (raw CDP/Playwright/Puppeteer is BANNED by Drew's CLAUDE.md, but gui-validate's real Chrome via xdotool is allowed). It renders JS, passes some Cloudflare checks, and can click through cookie banners / simple "are you human" gates that curl cannot.
- **Google search** — drive it through the `:0` console Chrome (Drew logged in). ⚠️ Google's reCAPTCHA keys on *this network's public IP* (219.104.130.104 — a residential/office line, NOT a datacenter), so a fresh automated session often gets "unusual traffic". Drew's logged-in cookies pass; a logged-out automation may still get the checkbox (he clicks it). DDG (`html.duckduckgo.com/html/?q=...`) is a good captcha-free fallback for finding direct PDFs. Read results with `tesseract` OCR of the screenshot.
- **Cloudflare/captcha clicks** — gui-validate's real Chrome + xdotool can click "Accept"/checkboxes; for JS proof-of-work walls, solve in code where possible (see Sci-Hub ALTCHA below).
- **Sci-Hub ALTCHA solver** — `sci-hub.ru` is behind DDos-Guard + an ALTCHA proof-of-work. It is SOLVABLE in pure Python: GET `/captcha/challenge/<id>` → brute-force `n` in `[0,maxNumber]` where `sha256(salt + str(n)) == challenge` → POST `/captcha/solution/<id>` with `{"captcha": b64(json{algorithm,challenge,number,salt,signature,took})}`. (DDos-Guard's `__ddg` cookie layer can still reject — retry / persist cookies.)
- **OCR (for scanned books)** — no `ocrmypdf`, but `pdftoppm -r 150 -gray` + `tesseract <img> stdout` per page, then `enscript -B -f Courier9 -o x.ps x.txt && ps2pdf x.ps x.pdf` builds a searchable text PDF that passes the ≥3000-char lock. (Used for Lakatos 1978.)
- **Vision (read screenshots / scans)** — two backends: (1) **photek APEX** local vision model at `100.126.98.128:8080` (`/home/Drew/bin/vision IMG` defaults to it); (2) **GPT-4o via OpenRouter** — key in `~/.keys/openrouter` (VALID; note `/home/Drew/bin/vision` does NOT auto-find this key, so call the API directly or it 403s). Use vision to read gui-validate screenshots (search results, captcha state) instead of guessing pixel coordinates.
- **Machine access** — root, full CLI, `apt`/`pip`. Nothing is sandboxed away.
- **Shadow libraries (DEFAULT-ALLOW per Drew 2026-10-08)** — Sci-Hub (articles), Anna's Archive / LibGen (`libgen.li`, `en.annas-archive.*`) for books. The checker's `_ALLOW_SCIHUB` is already ON by default; treat Anna's/LibGen as the default book source too.

### Borrowing a book chapter from archive.org (WORKS — for paywalled book chapters)

The reliable recipe for a paywalled book chapter that has no free PDF (e.g. a Wimsatt / Lakatos chapter). **Requires Drew to log in once** — do NOT hand the whole task off; drive the shared display yourself.

1. **Drive ganymede's shared display `:0`** (NOT a headless Xvfb). Screenshot with `DISPLAY=:0 import -window root out.png`; send keys/clicks with `DISPLAY=:0 xdotool ...`. (The gui-validate Xvfb on `:70` is a separate throwaway; the point here is the real console Drew can see and log into.)
2. **Drew logs in** — to Google (for search) and to archive.org (to borrow) in the `:0` Chrome. You cannot create accounts; he logs in once, you do the rest.
3. **Borrow the book** — navigate `https://archive.org/details/<itemid>` (find the itemid via `archive.org/advancedsearch.php?q=...&output=json`), open the web reader (`/page/n0/mode/2up`), Borrow it (he clicks if it asks).
4. **Navigate to the chapter** — jump to the chapter's first page via the reader URL (`/page/<n>/mode/1up`), or use the table of contents. Confirm you're on the right page via a screenshot + `tesseract` OCR (look for the chapter title/author).
5. **Capture the chapter — the loop.** For each screen:
   - screenshot: `DISPLAY=:0 import -window root p.png`
   - OCR: `tesseract p.png stdout >> chapter.txt`
   - press Down ~10× to advance: `for i in $(seq 1 10); do DISPLAY=:0 xdotool key Down; sleep 0.25; done`
   - **Do NOT zoom** — a book page zoomed into a low-res display just gets blurrier; capture at the reader's natural size and rely on tesseract.
   - repeat until the page number passes the chapter's end (grep the OCR for `Page <n>`).
6. **Dedup** — collapse consecutive duplicate lines, drop OCR-noise lines (browser chrome, "Return now / Renew / archive.org" UI), strip to clean prose. A chapter lands at ~40-60KB of text.
7. **Build the searchable PDF** — wrap the dedup'd text in a LaTeX header (title / author / "captured via archive.org web-reader OCR") and `pdflatex` it. Result passes the ≥3000-char lock and verifies fine.

This is how `wimsatt1981` (pp. 124-163) was captured. The screenshot-OCR of a borrowed scan is the only route when there's no downloadable PDF and Springer/ResearchGate want a login/payment.

## Publisher access notes (updated as we learn)

Document publisher behaviors here so future runs save time. Add a row per new publisher hit.

| Publisher | Behavior | Best workaround |
|---|---|---|
| **Oxford Academic** (`academic.oup.com`) — NAR, PTP, BJPS, etc. | Cloudflare + OneTrust. Direct PDF URLs 403 even from authenticated browser sessions. Landing page scrapes cleanly with the browser fallback. | Browser fallback handles metadata. PDFs: user grabs in real browser. |
| **APS Journals** (`journals.aps.org`) — PR, PRL, PRD, etc. | Vintage papers (pre-~1980) paywalled at ~$35. Intermittent CF block on landing pages. APS sometimes double-charges; refund via `cust-serv@aps.org`. | PDG (PR D) is CC-BY at `pdg.lbl.gov/2024/download/db2024.pdf`. Other APS papers: institutional sub or purchase. |
| **Science / AAAS** (`science.org`) | CF + 1y embargo for some. | Mirrored copies on institutional repos (e.g. osc2015 at U Dundee). |
| **PNAS** (`pnas.org`) | CF on landing; PDFs open after 6mo embargo. | PMC mirrors: `pmc.ncbi.nlm.nih.gov/articles/PMC<id>/pdf/<filename>.pdf` (often serves a 1.8KB redirect; use the PMC landing instead). OSF preprints from author also work. |
| **Elsevier / ScienceDirect** | Heavy CF, returns "Redirecting" stub even from browser. | Author-hosted PDFs (e.g. Mayo & Spanos 2011 at `errorstatistics.com`). |
| **University of Chicago Press** (`journals.uchicago.edu`) — Phil Sci, etc. | Paywalled. | PhilSci-Archive preprints (`philsci-archive.pitt.edu`) — but PhilSci itself bot-blocks direct PDF curls; user grabs in browser. |
| **PDG** (Particle Data Group) | Always free, CC-BY 4.0. | `https://pdg.lbl.gov/<year>/download/db<year>.pdf` |
| **arXiv** | Open, friendly to curl. | No fallback needed. |
| **viXra** | Open, used for non-arXiv preprints (e.g. Brannen, Kosinov). | Direct PDF URL works with curl. |
| **TechRxiv** | Migrating (May 2026), bot-blocks downloads. | Cross-posted copies on Preprints.org work. |
| **PhilSci-Archive** (`philsci-archive.pitt.edu`) | Bot-blocks direct PDF curls; landing page works in real browser. | User grabs in browser. |
| **errorstatistics.com** (Mayo's blog) | Open, friendly to curl. Hosts free PDFs of most Mayo/Spanos papers. | `/wp-content/uploads/...` URL pattern; the `/mayo-publications/` page indexes them. |
| **JSTOR** (`jstor.org`) | Most philosophy-of-science back-issues (BJPS, Phil Review, Philosophy of Science, PSA, Synthese, Science, Psych Science, American Scientist, Nature) live here. Free account needed to download. | **A $20/mo JSTOR membership covers ~80% of paywalled humanities/philosophy cites** — cheaper than buying individual PDFs (Drew spent ~$1000 on single PDFs before). Get the membership, then grab PDFs by the stable URL `https://www.jstor.org/stable/<id>`. Books (Lakatos, Popper, Mayo, Tukey, Howson & Urbach, Wimsatt) are NOT on JSTOR — use archive.org lending (`archive.org/details/...`, free account). |

## Preflight - check the environment before the first run

This skill depends on several local paths and binaries. If any are missing the
verifier degrades silently (bot-blocked entries just HARD FAIL), so run this
once per machine before trusting the output:

```bash
command -v pdftotext >/dev/null      || echo "MISSING: poppler (pdftotext)"
test -x ~/claude/paper-tools/.venv/bin/python || echo "MISSING: check-citations venv"
test -f ~/claude/paper-tools/check-citations/check_citations.py || echo "MISSING: check_citations.py"
for k in anthropic openai deepseek; do test -s ~/.keys/$k || echo "MISSING: ~/.keys/$k"; done
```

If any line prints `MISSING`, fix it (or tell the user) before starting a
convergence loop - a citation HARD FAIL is indistinguishable from a missing
`pdftotext` or absent venv, and you do not want to spend the loop budget
diagnosing the wrong thing.

## Underlying assumptions

- `pdftotext` (Poppler) must be on PATH. macOS: `brew install poppler`.
- The harness expects `api_client.py` at `~/Desktop/Academic/AI_Research/graduated_dissent_bench/harness/api_client.py`.
- Keys at `~/.keys/{anthropic,openai,deepseek}` via `api_client.load_keys()`.
- `--cap-usd` enforced by the shared `CostTracker`.
- Playwright + Chromium for the browser fallback (optional but recommended; install per above).

## Related tools

- `~/claude/paper-tools/check-citations/bib_to_bibitems.py` — converts a BibTeX `.bib` file to an inline `\thebibliography` block so the `\bibitem`-only parser can process BibTeX papers. Use with `<tex> <bib> -o <output.tex>` then run the checker on the output.
- `~/claude/paper-tools/check-citations/browser_fetch.py` — Playwright fallback. Can also be invoked standalone for ad-hoc URL fetches: `python browser_fetch.py <url> [download_dir] [key]`.
- `~/claude/paper-tools/screeners/` — preprint and preflight screener prompts, designed to be pasted into a fresh model session (different vendor preferred). Use after this skill converges and before submission.
- `~/claude/paper-tools/literature/<topic>/<slot>/<slot>.pdf` — the unified citation library (one `<slot>/` per source, `<slot>` = snake_case of the cite-key, e.g. `SeniorZhang2001` → `senior_zhang_2001`). This is what the checker auto-probes before any web fetch (`_local_stash_paths`); drop a paper here once and every future run finds it with no `--refs-dir`. Library *PDF bytes* are trusted evidence; library *metadata* sidecars (`one_pager.md`, `TOC.md`) are never read by the verifier. See `~/claude/paper-tools/literature/ADDING_FILES.md`. (The old `~/Desktop/Academic/library/` path was a photek-migration stale pointer and does not exist on indigo-3.)

## When to redirect the user

- If the user wants verification against an archival-only policy (no preprints), the `standard` dimension already flags non-archival sources; harden the prompt if needed.
