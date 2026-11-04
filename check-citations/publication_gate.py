#!/usr/bin/env python3
"""
publication_gate — the deterministic FINAL GATE for check-citations.

This is the ONLY program allowed to emit ``PUBLICATION READINESS: PASS``.

It reads a canonical ``citation_audit.json`` produced by check_citations.py,
validates it against a strict schema, independently re-verifies the input
hashes and the cited-key set against the CURRENT files on disk, then applies a
pure boolean AND over every mandatory predicate.

Design rules (binding):
  * Three-state statuses are PASS / FAIL / UNKNOWN.  Only PASS is true.
    FAIL and UNKNOWN are both false.
  * Missing data fails closed: an absent key, null, empty string, UNKNOWN,
    ERROR, SKIPPED, NOT_CHECKED, malformed status, or parser exception is
    FALSE, never PASS.
  * No weighted score, no majority vote, no "N/M is enough", no
    "verified by prior knowledge", no override-to-PASS.
  * The LLM, the override ledger, and the Markdown report are forbidden from
    deciding readiness.  This program is the single source of truth.

Exit codes:
  0  PUBLICATION READINESS: PASS
  1  PUBLICATION READINESS: FAIL — DO NOT SUBMIT

On PASS it atomically writes `.publication_ready` (hashes + timestamp).  On any
failure it deletes `.publication_ready` and writes `.publication_failed`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

PASS = "PASS"
FAIL = "FAIL"
UNKNOWN = "UNKNOWN"
NA = "NOT_APPLICABLE"

BIB_STATUS = {PASS, FAIL, UNKNOWN}
OCC_QUAD = {PASS, FAIL, UNKNOWN, NA}

SCHEMA_VERSION = "1"


# ── strict schema validation ─────────────────────────────────────────────
def _err(msg: str, errors: list[str]) -> None:
    errors.append(msg)


def validate_audit(audit: dict) -> list[str]:
    """Return a list of schema violations.  [] == schema-valid.

    Deliberately strict: unknown status strings, wrong types, missing arrays,
    malformed records, duplicate keys/ids are all violations.  The gate never
    "repairs" malformed state — a violation is a publication FAIL.
    """
    e: list[str] = []
    if not isinstance(audit, dict):
        return ["audit is not a JSON object"]

    for req in ("schema_version", "checker_version"):
        if not isinstance(audit.get(req), str):
            _err(f"missing/invalid {req!r}", e)

    # inputs
    inputs = audit.get("inputs")
    if not isinstance(inputs, dict):
        _err("inputs must be an object", e)
    else:
        for fname in ("main_tex", "refs_bib"):
            f = inputs.get(fname)
            if not isinstance(f, dict):
                _err(f"inputs.{fname} must be an object", e)
                continue
            # Inline thebibliography has no refs.bib. Its complete contents are
            # already protected by main_tex.sha256; verify_inputs_current checks
            # that this exception is used only for genuine inline mode.
            if (fname == "refs_bib" and not f.get("path")
                    and not f.get("sha256")):
                continue
            if not isinstance(f.get("path"), str) or not f.get("path"):
                _err(f"inputs.{fname}.path required string", e)
            if not isinstance(f.get("sha256"), str) or not f.get("sha256"):
                _err(f"inputs.{fname}.sha256 required string", e)

    # build
    build = audit.get("build")
    if not isinstance(build, dict) or build.get("status") not in BIB_STATUS:
        _err("build.status must be PASS|FAIL|UNKNOWN", e)

    # citation_keys
    ck = audit.get("citation_keys")
    if not isinstance(ck, dict):
        _err("citation_keys must be an object", e)
    else:
        if ck.get("status") not in BIB_STATUS:
            _err("citation_keys.status must be PASS|FAIL|UNKNOWN", e)
        for n in ("expected_count", "audited_count"):
            if not isinstance(ck.get(n), int):
                _err(f"citation_keys.{n} must be int", e)

    # bibliography
    bib = audit.get("bibliography")
    if not isinstance(bib, list) or not bib:
        _err("bibliography must be a non-empty list", e)
    else:
        seen_keys: set[str] = set()
        for i, entry in enumerate(bib):
            if not isinstance(entry, dict):
                _err(f"bibliography[{i}] not an object", e)
                continue
            key = entry.get("key")
            if not isinstance(key, str) or not key:
                _err(f"bibliography[{i}].key required string", e)
                continue
            if key in seen_keys:
                _err(f"duplicate bibliography key {key!r}", e)
            seen_keys.add(key)
            for field in ("identity", "metadata", "fulltext", "source_type_policy"):
                if entry.get(field) not in BIB_STATUS:
                    _err(f"{key}.{field} must be PASS|FAIL|UNKNOWN", e)

    # citation_occurrences
    occ = audit.get("citation_occurrences")
    if not isinstance(occ, list):
        _err("citation_occurrences must be a list", e)
    else:
        seen_ids: set[str] = set()
        for i, o in enumerate(occ):
            if not isinstance(o, dict):
                _err(f"citation_occurrences[{i}] not an object", e)
                continue
            oid = o.get("id")
            if oid is None:
                _err(f"citation_occurrences[{i}].id required", e)
            else:
                sid = str(oid)
                if sid in seen_ids:
                    _err(f"duplicate occurrence id {sid!r}", e)
                seen_ids.add(sid)
            if not isinstance(o.get("key"), str) or not o.get("key"):
                _err(f"citation_occurrences[{i}].key required string", e)
            for field in ("claim_support", "claim_strength"):
                if o.get(field) not in BIB_STATUS:
                    _err(f"occurrence {oid!r}.{field} must be PASS|FAIL|UNKNOWN", e)
            for field in ("quantitative_check", "quotation_check"):
                if o.get(field) not in OCC_QUAD:
                    _err(f"occurrence {oid!r}.{field} must be "
                         f"PASS|FAIL|UNKNOWN|NOT_APPLICABLE", e)

    # consistency
    cons = audit.get("consistency")
    if not isinstance(cons, dict):
        _err("consistency must be an object", e)
    else:
        for field in ("summary_counts", "input_hashes", "no_stale_cache"):
            if cons.get(field) not in BIB_STATUS:
                _err(f"consistency.{field} must be PASS|FAIL|UNKNOWN", e)

    return e


# ── cited-key extraction (independent of the auditor) ────────────────────
_CITE_RE = re.compile(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])?\{([^}]+)\}")
_BIBITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")


def extract_cited_keys(tex_text: str) -> set[str]:
    keys: set[str] = set()
    for m in _CITE_RE.finditer(tex_text):
        for part in m.group(1).split(","):
            k = part.strip()
            if k:
                keys.add(k)
    return keys


def extract_bibitem_keys(tex_text: str) -> set[str]:
    return {m.group(1) for m in _BIBITEM_RE.finditer(tex_text)}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ── the pure boolean gate ────────────────────────────────────────────────
def require_pass(value, name: str, failures: list[str]) -> None:
    if value != PASS:
        failures.append(f"{name}: {value!r}")


def run_gate(audit: dict) -> tuple[bool, list[str]]:
    failures: list[str] = []

    require_pass(audit["build"]["status"], "build", failures)
    require_pass(audit["citation_keys"]["status"], "citation keys", failures)

    expected = audit["citation_keys"]["expected_count"]
    audited = audit["citation_keys"]["audited_count"]
    if expected != audited:
        failures.append(f"citation count mismatch: expected={expected}, "
                        f"audited={audited}")

    bib = audit["bibliography"]
    if not isinstance(bib, list) or not bib:
        failures.append("bibliography records missing")
    else:
        for entry in bib:
            key = entry.get("key", "<missing-key>")
            require_pass(entry.get("identity"), f"{key}: identity", failures)
            require_pass(entry.get("metadata"), f"{key}: metadata", failures)
            require_pass(entry.get("fulltext"), f"{key}: fulltext", failures)
            require_pass(entry.get("source_type_policy"),
                         f"{key}: source-type evidence policy", failures)

    occ = audit["citation_occurrences"]
    if not isinstance(occ, list) or not occ:
        failures.append("citation occurrence records missing")
    else:
        for o in occ:
            oid = o.get("id", "<missing-id>")
            require_pass(o.get("claim_support"), f"{oid}: claim support", failures)
            require_pass(o.get("claim_strength"), f"{oid}: claim strength", failures)
            for field in ("quantitative_check", "quotation_check"):
                if o.get(field) not in {PASS, NA}:
                    failures.append(f"{oid}: {field}: {o.get(field)!r}")

    cons = audit.get("consistency", {})
    require_pass(cons.get("summary_counts"), "summary consistency", failures)
    require_pass(cons.get("input_hashes"), "input hash verification", failures)
    require_pass(cons.get("no_stale_cache"), "stale-cache verification", failures)

    return (not failures), failures


# ── independent cross-checks against CURRENT files ───────────────────────
def verify_inputs_current(audit: dict) -> list[str]:
    """Re-read the CURRENT main.tex / refs.bib and confirm their hashes match
    what the audit recorded, and that the cited-key set matches the audit."""
    failures: list[str] = []
    inputs = audit.get("inputs", {})
    tex_info = inputs.get("main_tex", {})
    bib_info = inputs.get("refs_bib", {})

    tex_text = ""
    tex_path = Path(tex_info.get("path", ""))
    if not tex_path.is_file():
        failures.append(f"main.tex not found at {tex_path}")
    else:
        tex_text = tex_path.read_text(encoding="utf-8")
        if _sha256(tex_path) != tex_info.get("sha256"):
            failures.append("main.tex changed after audit (hash mismatch)")
        else:
            audit_keys = {e.get("key") for e in audit.get("bibliography", [])}
            cited = extract_cited_keys(tex_text)
            if cited != audit_keys:
                only_audit = sorted(audit_keys - cited)
                only_cited = sorted(cited - audit_keys)
                failures.append(
                    "cited-key set mismatch: "
                    f"audited-but-uncited={only_audit or '[]'}, "
                    f"cited-but-unaudited={only_cited or '[]'}")

    bib_path_text = bib_info.get("path", "")
    if not bib_path_text:
        inline = (r"\begin{thebibliography}" in tex_text
                  and bool(extract_bibitem_keys(tex_text)))
        if not inline:
            failures.append("refs.bib missing outside inline-bibitem mode")
    else:
        bib_path = Path(bib_path_text)
        if not bib_path.is_file():
            failures.append(f"refs.bib not found at {bib_path}")
        elif _sha256(bib_path) != bib_info.get("sha256"):
            failures.append("refs.bib changed after audit (hash mismatch)")

    return failures


# ── sentinel management ──────────────────────────────────────────────────
def write_sentinel_ready(audit: dict, out_dir: Path) -> Path:
    sentinel = {
        "manuscript_sha256": audit["inputs"]["main_tex"]["sha256"],
        "refs_bib_sha256": audit["inputs"]["refs_bib"]["sha256"],
        "audit_json_sha256": _sha256(Path(audit.get("_audit_path", "")))
                             if audit.get("_audit_path") else None,
        "checker_version": audit.get("checker_version"),
        "schema_version": audit.get("schema_version"),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    path = out_dir / ".publication_ready"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(sentinel, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    tmp.replace(path)  # atomic on POSIX
    return path


def write_sentinel_failed(failures: list[str], out_dir: Path) -> Path:
    path = out_dir / ".publication_failed"
    path.write_text(json.dumps(
        {"failures": failures,
         "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
        indent=2) + "\n", encoding="utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="publication_gate",
        description="Deterministic publication-readiness gate (PASS only if "
                    "every mandatory predicate is explicitly true).")
    ap.add_argument("audit_json", type=Path, help="citation_audit.json path")
    ap.add_argument("--out-dir", type=Path, default=None,
                    help="Directory for .publication_ready/.publication_failed "
                         "(default: the audit_json directory)")
    args = ap.parse_args()

    if not args.audit_json.is_file():
        print(f"PUBLICATION READINESS: FAIL — DO NOT SUBMIT "
              f"(audit file not found: {args.audit_json})")
        return 1

    try:
        audit = json.loads(args.audit_json.read_text(encoding="utf-8"))
    except Exception as ex:  # noqa: BLE001
        print(f"PUBLICATION READINESS: FAIL — DO NOT SUBMIT "
              f"(audit JSON unparseable: {ex})")
        return 1

    out_dir = args.out_dir or args.audit_json.parent
    audit["_audit_path"] = str(args.audit_json)

    ready = True
    all_failures: list[str] = []

    schema_errors = validate_audit(audit)
    if schema_errors:
        ready = False
        all_failures += [f"schema: {x}" for x in schema_errors]

    current_failures = verify_inputs_current(audit)
    if current_failures:
        ready = False
        all_failures += [f"cross-check: {x}" for x in current_failures]

    g_ready, g_failures = run_gate(audit)
    if not g_ready:
        ready = False
        all_failures += g_failures

    ready_path = out_dir / ".publication_ready"
    if not ready:
        ready_path.unlink(missing_ok=True)
        failed_path = write_sentinel_failed(all_failures, out_dir)
        print("PUBLICATION READINESS: FAIL — DO NOT SUBMIT")
        for f in all_failures:
            print(f"  - {f}")
        print(f"[sentinel] .publication_ready deleted (if any); "
              f"failure recorded at {failed_path}")
        return 1

    # All predicates true.  Write the hard PASS sentinel.
    sentinel_path = write_sentinel_ready(audit, out_dir)
    (out_dir / ".publication_failed").unlink(missing_ok=True)
    print("PUBLICATION READINESS: PASS")
    print(f"[sentinel] {sentinel_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
