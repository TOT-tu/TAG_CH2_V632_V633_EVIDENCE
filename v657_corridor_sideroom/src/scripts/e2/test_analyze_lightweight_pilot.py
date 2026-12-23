#!/usr/bin/env python3
import json
from pathlib import Path
import tempfile
import unittest
from analyze_lightweight_pilot import analyze


class PilotAnalysisTests(unittest.TestCase):
    def test_metadata_is_not_counted_as_decision_or_quality(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); episode = root / "episode"; episode.mkdir()
            (episode / "decision_navigation_closure_summary.json").write_text(json.dumps({
                "episode_completion": {"episode_complete": True}}))
            (episode / "decision_1.json").write_text(json.dumps({"decision_id": 1,
                "lightweight_raw_cost_currency_enabled": True, "lightweight_noncertified_estimate": True}))
            (episode / "decision_1_traces.json").write_text(json.dumps({"query_trace": [{
                "submitted": True, "phase": "PHASE2", "admission_accepted": True,
                "admission_kind": "LIGHTWEIGHT_NONCERTIFIED_ESTIMATE", "original_b3_status": "STALE"}],
                "selection_trace": [{"phase": "PHASE2", "status": "NO_CANDIDATE"}],
                "currency_diagnostics": [{"full_currency_status": "STALE", "raw_cost_changed": True,
                                           "decision_hard_invalid": False}]}))
            result = analyze(root)
            self.assertEqual(result["decision_audit_count"], 1)
            self.assertEqual(result["accepted_admission_counts"], {"LIGHTWEIGHT_NONCERTIFIED_ESTIMATE": 1})
            self.assertEqual(result["strict_final_currency_observation_count"], 0)
            self.assertEqual(result["phase2_selected_count"], 0)
            self.assertFalse(result["decision_quality_verified"])
            self.assertTrue(result["missing_evidence"])


if __name__ == "__main__":
    unittest.main()
