#!/usr/bin/env python3
"""Fail-closed predicate tests for model normalization and source policy."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check_citations as C  # noqa: E402


class PredicateTest(unittest.TestCase):
    def result_with_quote(self, quote: str) -> C.CitationResult:
        raw = {
            "occurrences": [{"id": 1, "verdict": "PASS", "evidence": quote,
                             "location": "abstract", "note": "support"}],
            "standard": {"status": "PASS", "note": "journal"},
            "overall_note": "support",
        }
        state, occs, note = C.normalize_model_verdict(raw, 1)
        raw.update(v4_verdict=state, v4_occurrences=occs, v4_note=note)
        return C.CitationResult(
            key="k", bibitem_raw="A, T.", canonical_url="", orphan_in_body=False,
            contexts=["The source supports this claim."],
            evidence=C.Evidence(source="pdf", pdf_text="x" * 4000),
            by_model={m: dict(raw) for m in C.MODELS_TO_USE},
        )

    def test_adequate_source_quote_passes(self):
        result = self.result_with_quote("A complete supporting sentence.")
        self.assertTrue(result.unanimous_pass)
        occurrence = C.occurrence_predicates(result)[0]
        self.assertEqual(occurrence["claim_support"], "PASS")
        self.assertEqual(C.citation_predicates(result, None)["source_type_policy"],
                         "PASS")

    def test_short_source_quote_cannot_pass_gate_predicates(self):
        result = self.result_with_quote("m2H = mZ mt")
        self.assertFalse(result.unanimous_pass)
        self.assertEqual(result.model_state("opus"), "FLAG")
        occurrence = C.occurrence_predicates(result)[0]
        self.assertEqual(occurrence["claim_support"], "UNKNOWN")
        self.assertEqual(occurrence["quotation_check"], "NOT_APPLICABLE")

    def test_quote_repair_is_narrow(self):
        short = {"occurrences": [{"id": 1, "verdict": "PASS", "evidence": "short"}],
                 "standard": {"status": "PASS"}}
        self.assertTrue(C.needs_evidence_quote_repair(short, 1))
        long = {"occurrences": [{"id": 1, "verdict": "PASS",
                                 "evidence": "A full supporting passage."}],
                "standard": {"status": "PASS"}}
        self.assertFalse(C.needs_evidence_quote_repair(long, 1))
        failed = {"occurrences": [{"id": 1, "verdict": "FAIL", "evidence": "short"}],
                  "standard": {"status": "PASS"}}
        self.assertFalse(C.needs_evidence_quote_repair(failed, 1))


if __name__ == "__main__":
    unittest.main()
