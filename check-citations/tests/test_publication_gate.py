#!/usr/bin/env python3
"""
Integration tests for the deterministic publication gate.

Each test builds a valid all-PASS citation_audit.json (with real main.tex /
refs.bib files on disk whose hashes match), then mutates exactly one condition
and asserts the gate's exit code and sentinel behavior.

The invariant under test: a false green light must be programmatically
impossible — every mandatory predicate must be explicitly PASS.

Run:  python3 tests/test_publication_gate.py
"""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE = Path(__file__).resolve().parent.parent / "publication_gate.py"
N = 3  # small N keeps the tests fast; logic is independent of count


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def build_files(tmp: Path, keys: list[str]) -> tuple[Path, Path]:
    """Write main.tex (with \\cite{...}) and refs.bib; return their paths."""
    tex = tmp / "main.tex"
    tex.write_text("Test paper. " + " ".join(f"\\cite{{{k}}}" for k in keys)
                   + "\n\\bibliography{refs}\n", encoding="utf-8")
    bib = tmp / "refs.bib"
    bib.write_text("".join(f"@article{{{k}, author={{A}}, title={{T}}, "
                           f"journal={{J}}, volume={{1}}, pages={{1--2}}, "
                           f"year={{2024}}}}\n" for k in keys), encoding="utf-8")
    return tex, bib


def build_audit(keys: list[str]) -> dict:
    """A fully-PASS audit for `keys` (1 occurrence each)."""
    return {
        "schema_version": "1",
        "checker_version": "4.1",
        "inputs": {
            "main_tex": {"path": "", "sha256": ""},
            "refs_bib": {"path": "", "sha256": ""},
            "git_commit": "test",
        },
        "build": {"status": "PASS"},
        "citation_keys": {"status": "PASS",
                          "expected_count": len(keys),
                          "audited_count": len(keys)},
        "bibliography": [
            {"key": k, "identity": "PASS", "metadata": "PASS",
             "fulltext": "PASS", "source_type_policy": "PASS"}
            for k in keys
        ],
        "citation_occurrences": [
            {"id": f"{k}:1", "key": k, "claim_support": "PASS",
             "claim_strength": "PASS", "quantitative_check": "NOT_APPLICABLE",
             "quotation_check": "NOT_APPLICABLE"}
            for k in keys
        ],
        "consistency": {"summary_counts": "PASS", "input_hashes": "PASS",
                        "no_stale_cache": "PASS"},
    }


def materialize(tmp: Path, audit: dict) -> Path:
    """Write main.tex/refs.bib to disk, bind hashes into the audit, and write
    the audit JSON.  Return the audit JSON path."""
    keys = [e["key"] for e in audit["bibliography"]]
    tex, bib = build_files(tmp, keys)
    audit = copy.deepcopy(audit)
    audit["inputs"]["main_tex"]["path"] = str(tex)
    audit["inputs"]["main_tex"]["sha256"] = sha256(tex.read_bytes())
    audit["inputs"]["refs_bib"]["path"] = str(bib)
    audit["inputs"]["refs_bib"]["sha256"] = sha256(bib.read_bytes())
    p = tmp / "citation_audit.json"
    p.write_text(json.dumps(audit), encoding="utf-8")
    return p


def run_gate(tmp: Path, audit_path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GATE), str(audit_path), "--out-dir", str(tmp)],
        capture_output=True, text=True)


class GateTest(unittest.TestCase):
    def _case(self, audit: dict):
        tmp = Path(tempfile.mkdtemp(prefix="gate_test_"))
        p = materialize(tmp, audit)
        return tmp, run_gate(tmp, p)

    def test_all_pass_exits_0(self):
        tmp, cp = self._case(build_audit([f"k{i}" for i in range(N)]))
        self.assertEqual(cp.returncode, 0, cp.stderr + cp.stdout)
        self.assertTrue((tmp / ".publication_ready").exists())
        sentinel = json.loads((tmp / ".publication_ready").read_text())
        self.assertEqual(sentinel["manuscript_sha256"],
                         sha256((tmp / "main.tex").read_bytes()))

    def test_fulltext_unknown_fails(self):
        a = build_audit([f"k{i}" for i in range(N)])
        a["bibliography"][0]["fulltext"] = "UNKNOWN"
        tmp, cp = self._case(a)
        self.assertEqual(cp.returncode, 1)
        self.assertFalse((tmp / ".publication_ready").exists())
        self.assertTrue((tmp / ".publication_failed").exists())

    def test_remove_one_citation_fails(self):
        a = build_audit([f"k{i}" for i in range(N)])
        a["bibliography"].pop(0)          # removed record
        a["citation_occurrences"].pop(0)  # keep occurrence set consistent
        a["citation_keys"]["audited_count"] = N - 1
        tmp, cp = self._case(a)
        # cross-check: cited-key set != audit keys
        self.assertEqual(cp.returncode, 1)

    def test_override_does_not_rescue_fulltext_fail(self):
        a = build_audit([f"k{i}" for i in range(N)])
        a["bibliography"][0]["fulltext"] = "FAIL"
        # a "manual override" record must NOT rescue it — the gate never
        # consults overrides, so add one and confirm still FAIL
        a["bibliography"][0]["_override"] = {"rationale": "human says ok"}
        tmp, cp = self._case(a)
        self.assertEqual(cp.returncode, 1)
        self.assertFalse((tmp / ".publication_ready").exists())

    def test_manuscript_changed_after_audit_fails(self):
        a = build_audit([f"k{i}" for i in range(N)])
        tmp = Path(tempfile.mkdtemp(prefix="gate_test_"))
        p = materialize(tmp, a)
        # mutate the manuscript WITHOUT updating the audit hash
        (tmp / "main.tex").write_text((tmp / "main.tex").read_text()
                                      + " extra\n", encoding="utf-8")
        cp = run_gate(tmp, p)
        self.assertEqual(cp.returncode, 1)
        self.assertIn("changed after audit", cp.stdout + cp.stderr)

    def test_refs_bib_changed_after_audit_fails(self):
        a = build_audit([f"k{i}" for i in range(N)])
        tmp = Path(tempfile.mkdtemp(prefix="gate_test_"))
        p = materialize(tmp, a)
        (tmp / "refs.bib").write_text((tmp / "refs.bib").read_text()
                                      + "\n@article{x,title={x}}\n",
                                      encoding="utf-8")
        cp = run_gate(tmp, p)
        self.assertEqual(cp.returncode, 1)
        self.assertIn("changed after audit", cp.stdout + cp.stderr)

    def test_one_fail_blocks(self):
        a = build_audit([f"k{i}" for i in range(N)])
        a["bibliography"][0]["metadata"] = "FAIL"
        tmp, cp = self._case(a)
        self.assertEqual(cp.returncode, 1)

    def test_one_unknown_blocks(self):
        a = build_audit([f"k{i}" for i in range(N)])
        a["citation_occurrences"][0]["claim_support"] = "UNKNOWN"
        tmp, cp = self._case(a)
        self.assertEqual(cp.returncode, 1)

    def test_sentinel_deleted_on_later_failure(self):
        a = build_audit([f"k{i}" for i in range(N)])
        tmp = Path(tempfile.mkdtemp(prefix="gate_test_"))
        p = materialize(tmp, a)
        cp1 = run_gate(tmp, p)
        self.assertEqual(cp1.returncode, 0)
        self.assertTrue((tmp / ".publication_ready").exists())
        # now break a predicate in the audit and re-gate
        a["bibliography"][0]["fulltext"] = "UNKNOWN"
        p.write_text(json.dumps(a), encoding="utf-8")
        cp2 = run_gate(tmp, p)
        self.assertEqual(cp2.returncode, 1)
        self.assertFalse((tmp / ".publication_ready").exists())
        self.assertTrue((tmp / ".publication_failed").exists())

    def test_stale_sentinel_wrong_hash_invalid(self):
        a = build_audit([f"k{i}" for i in range(N)])
        tmp = Path(tempfile.mkdtemp(prefix="gate_test_"))
        p = materialize(tmp, a)
        # forge a .publication_ready with a wrong manuscript hash
        ready = tmp / ".publication_ready"
        ready.write_text(json.dumps({
            "manuscript_sha256": "0" * 64,
            "refs_bib_sha256": "0" * 64,
            "checker_version": "4.1",
            "timestamp": "x",
        }), encoding="utf-8")
        cp = run_gate(tmp, p)
        # gate passes (audit still valid) and OVERWRITES the stale sentinel
        self.assertEqual(cp.returncode, 0)
        sentinel = json.loads(ready.read_text())
        self.assertEqual(sentinel["manuscript_sha256"],
                         sha256((tmp / "main.tex").read_bytes()))

    def test_inline_bibitem_mode_passes_without_refs_bib(self):
        keys = [f"k{i}" for i in range(N)]
        audit = build_audit(keys)
        tmp = Path(tempfile.mkdtemp(prefix="gate_test_inline_"))
        tex = tmp / "main.tex"
        items = "".join(f"\\bibitem{{{k}}} A, T, J 1, 1 (2024).\n" for k in keys)
        tex.write_text("Test. " + " ".join(f"\\cite{{{k}}}" for k in keys)
                       + "\n\\begin{thebibliography}{99}\n" + items
                       + "\\end{thebibliography}\n", encoding="utf-8")
        audit["inputs"]["main_tex"] = {"path": str(tex),
                                       "sha256": sha256(tex.read_bytes())}
        audit["inputs"]["refs_bib"] = {"path": "", "sha256": ""}
        audit_path = tmp / "citation_audit.json"
        audit_path.write_text(json.dumps(audit), encoding="utf-8")
        cp = run_gate(tmp, audit_path)
        self.assertEqual(cp.returncode, 0, cp.stderr + cp.stdout)
        self.assertTrue((tmp / ".publication_ready").exists())

    def test_empty_refs_bib_outside_inline_mode_fails(self):
        audit = build_audit([f"k{i}" for i in range(N)])
        tmp, audit_path = Path(tempfile.mkdtemp(prefix="gate_test_")), None
        audit_path = materialize(tmp, audit)
        audit["inputs"]["refs_bib"] = {"path": "", "sha256": ""}
        audit_path.write_text(json.dumps(audit), encoding="utf-8")
        cp = run_gate(tmp, audit_path)
        self.assertEqual(cp.returncode, 1)
        self.assertIn("inline-bibitem", cp.stdout + cp.stderr)

    def test_duplicate_key_schema_rejected(self):
        a = build_audit([f"k{i}" for i in range(N)])
        a["bibliography"].append(copy.deepcopy(a["bibliography"][0]))
        tmp, cp = self._case(a)
        self.assertEqual(cp.returncode, 1)
        self.assertIn("duplicate", cp.stdout + cp.stderr)

    def test_malformed_status_rejected(self):
        a = build_audit([f"k{i}" for i in range(N)])
        a["bibliography"][0]["fulltext"] = "MAYBE"
        tmp, cp = self._case(a)
        self.assertEqual(cp.returncode, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
