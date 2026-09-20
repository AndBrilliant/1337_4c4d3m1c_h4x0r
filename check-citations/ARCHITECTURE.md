# check-citations — Architecture: Hard PDF Lockout + Deterministic Publication Gate

Two phases. **Phase I must be implemented and enforced first** — it is the
hard stop that makes a false green light impossible by refusing to even start
the audit without every source in hand.

---

## PHASE I — PDF HARD LOCKOUT (first priority, BINDING)

The auditor must **FULL STOP before any LLM API call** unless every citation
already has a readable local PDF.

### Rule

1. Parse the `.tex` / `.bib`. Get the full set of bibitem keys.
2. **Acquisition pass (front-loaded, before the audit loop):** for every key
   that does not already have a readable `<refs_dir>/<key>.pdf`, run the full
   acquisition ladder:
   1. local stash (`~/refs/`, literature library)
   2. OPEN / PREPRINT — Unpaywall, Semantic Scholar, OpenAlex, arXiv
   3. JOURNAL — publisher PDF via Crossref `link` records
   4. **GITHUB LIBRARIES** — search public GitHub repositories that mirror the
      paper (paper-collection repos, course-reading repos) to defeat
      publisher bot-blocks / Cloudflare
   5. LAST RESORT — Sci-Hub mirrors (**always ON by default**)
3. If, after the entire ladder, **any** citation still has no readable PDF:
   - print, to stderr and the report, the list of missing papers, each with a
     **DOI `https://doi.org/...` http link** (or arXiv link if no DOI) so the
     user can go obtain/purchase it;
   - print `PDF HARD LOCKOUT — cannot proceed: N source(s) unobtainable`;
   - **EXIT immediately with a nonzero code.**
4. **No LLM calls. No claim verification. Nothing past this point.**
5. Only when **every** citation has a readable PDF does the audit proceed to
   the metadata check + LLM claim pass + Phase II gate.

A citation with no obtainable full text is not "a blocker we skip" — it stops
the whole run. The run does not spend model money on a manuscript that can
never pass the gate.

### Missing-source report format (each line)

```
- `<key>` — <title> — DOI: https://doi.org/<doi>   (or arXiv: https://arxiv.org/abs/<id>)
```

---

## PHASE II — DETERMINISTIC PUBLICATION GATE (BINDING)

### II.0 — The invariant

**No LLM, no override, no Markdown report may decide publication readiness.**
A separate deterministic executable `publication_gate.py` is the *only* thing
allowed to emit `PUBLICATION READINESS: PASS`.

### II.1 — Three-state internal status

Every mandatory check resolves to exactly one of `PASS`, `FAIL`, `UNKNOWN`.

`UNKNOWN` covers: source unavailable, model unavailable where agreement is
required, extraction failure, missing field, missing evidence, missing/malformed
record, checker crash, manual review pending, anything not conclusively
verified.

Final gate truth map: `PASS -> true`, `FAIL -> false`, `UNKNOWN -> false`.

### II.2 — LLM / report role

LLMs may inspect claims, identify evidence, suggest fixes, classify claim
support, explain disagreements. They may **NOT** emit `PUBLICATION READINESS:
PASS`. The Markdown report may not either. Both must consume `gate_result`.

### II.3 — Canonical machine-readable audit state

All stages write into one artifact `citation_audit.json`:

```json
{
  "schema_version": "1",
  "checker_version": "4.1",
  "inputs": {
    "main_tex": {"path": "...", "sha256": "..."},
    "refs_bib": {"path": "...", "sha256": "..."},
    "git_commit": "..."
  },
  "build": {"status": "PASS|FAIL|UNKNOWN"},
  "citation_keys": {"status": "PASS|FAIL|UNKNOWN", "expected_count": 42, "audited_count": 42},
  "bibliography": [
    {"key": "...", "identity": "PASS|FAIL|UNKNOWN",
     "metadata": "PASS|FAIL|UNKNOWN",
     "fulltext": "PASS|FAIL|UNKNOWN",
     "source_type_policy": "PASS|FAIL|UNKNOWN"}
  ],
  "citation_occurrences": [
    {"id": "...", "key": "...",
     "claim_support": "PASS|FAIL|UNKNOWN",
     "quantitative_check": "PASS|FAIL|UNKNOWN|NOT_APPLICABLE",
     "quotation_check": "PASS|FAIL|UNKNOWN|NOT_APPLICABLE",
     "claim_strength": "PASS|FAIL|UNKNOWN"}
  ],
  "consistency": {
    "summary_counts": "PASS|FAIL|UNKNOWN",
    "input_hashes": "PASS|FAIL|UNKNOWN",
    "no_stale_cache": "PASS|FAIL|UNKNOWN"
  }
}
```

Markdown is **generated FROM** this JSON, never the other way around. Prose is
never canonical state.

### II.4 — The gate is a pure boolean AND

```
ready =
    build.status == PASS
    AND citation_keys.status == PASS
    AND citation_keys.expected_count == citation_keys.audited_count
    AND every bibliography entry: identity==PASS AND metadata==PASS
                                  AND fulltext==PASS AND source_type_policy==PASS
    AND every occurrence: claim_support==PASS AND claim_strength==PASS
                          AND quantitative_check in {PASS, NOT_APPLICABLE}
                          AND quotation_check in {PASS, NOT_APPLICABLE}
    AND consistency.summary_counts==PASS
    AND consistency.input_hashes==PASS
    AND consistency.no_stale_cache==PASS
```

No weighted score. No majority vote. No "38/42 is enough". No
"verified by prior knowledge". No automatic override-to-PASS. **Every**
mandatory predicate must be true.

### II.5 — Fail closed

All of the following resolve to `false` (not PASS): field absent, JSON key
absent, `null`, empty string, `UNKNOWN`, `ERROR`, `SKIPPED`, `NOT_CHECKED`,
`SOURCE_UNAVAILABLE`, `MODEL_UNAVAILABLE` (where required), malformed status,
unexpected status, parser exception. Defaults resolve missing data to **FAIL**,
never PASS.

### II.6 — Overrides supply evidence, never bypass

Remove `if override: citation = PASS`.

Correct model:
```
failure -> human supplies valid evidence -> checker verifies evidence -> predicate becomes PASS
```

Incorrect (forbidden) model:
```
failure -> override=true -> PASS
```

If scholarly-paper policy requires full text and none exists, `fulltext != PASS`
and the manuscript FAILS, override or not.

For source types with a different legitimate policy (e.g. **books**), define a
**deterministic source-type rule** that makes `source_type_policy == PASS`
because the required evidence *exists* for that type (e.g. publisher + ISBN +
edition are present, and the claim is a definitional/identity fact) — not
because an override bypassed a rule. The gate checks `source_type_policy`
independently of `fulltext`; a book still needs `fulltext==PASS` **unless** the
source-type rule explicitly declares full text not required for that type, in
which case `fulltext` is set by the *auditor* to `NOT_APPLICABLE` and the gate
treats `NOT_APPLICABLE` as satisfied **only** for that declared type.

### II.7 — Hard PASS sentinel

- On PASS: atomically write `.publication_ready` containing manuscript SHA-256,
  refs.bib SHA-256, audit JSON SHA-256, checker version, timestamp.
- On ANY failure: delete `.publication_ready` (if present), write
  `.publication_failed`, exit nonzero.
- A manuscript is publication-ready only if: `publication_gate.py` exits 0
  **and** `.publication_ready` exists **and** the hashes inside it match the
  current files. Any hash change invalidates the sentinel.

### II.8 — JSON schema validation before gating

Strict JSON Schema for `citation_audit.json`. Reject: missing required
properties, unknown status strings, wrong types, missing arrays, malformed
records, duplicate citation-occurrence IDs, duplicate bibliography keys.
Schema failure = publication FAIL. No "repair" of malformed state during gating.

### II.9 — Cross-check expected sets

The gate independently determines (or receives cryptographically bound) the
expected sets. Verify:

- `set(cited_keys_from_current_main_tex) == set(keys in audit)`
- every citation occurrence extracted from current main.tex has exactly one
  audit record
- `count(required occurrences) == count(audited occurrence records)`

Never trust only a top-level count supplied by the auditor.

### II.10 — Reporting cannot override the gate

Markdown is generated **after** deterministic gating; its final status is
populated from `gate_result.ready` and `gate_result.failures`. One source of
truth.

### II.11 — Integration tests (NOT optional)

Mutate one condition at a time and assert the exit code:

| mutation | expect |
|---|---|
| fulltext PASS -> UNKNOWN | exit 1 |
| remove one citation record | exit 1 |
| add manual override while fulltext=FAIL | exit 1 |
| change manuscript after audit | exit 1 |
| change refs.bib after audit | exit 1 |
| 41/42 PASS + one FAIL | exit 1 |
| 41/42 PASS + one UNKNOWN | exit 1 |
| all 42 PASS | exit 0 |
| create `.publication_ready`, then cause failure | sentinel deleted |
| stale `.publication_ready` with wrong hash | invalid / exit 1 |

### II.12 — Separate auditor success from publication success

`AUDITOR RUN COMPLETED` ≠ `PUBLICATION READY`. The auditor can finish
successfully and still yield `PUBLICATION READINESS: FAIL — DO NOT SUBMIT`.
"PASS" for execution = the program ran; "PASS" for publication = every
predicate true. Never conflate them.
