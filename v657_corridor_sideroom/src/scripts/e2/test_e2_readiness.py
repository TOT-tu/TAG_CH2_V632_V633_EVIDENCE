#!/usr/bin/env python3
import json, tempfile, unittest
from pathlib import Path
from e2_experiment_config import ALGORITHMS, validate_config, write_default
from e2_readiness import case_review

class ReadinessTests(unittest.TestCase):
    def test_config_has_three_distinct_modes(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'config.json'; write_default(path); cfg = validate_config(json.loads(path.read_text()))
            self.assertEqual(set(cfg['algorithms']), set(ALGORITHMS)); self.assertEqual(cfg['algorithms']['HEURISTIC_DP_ONLINE']['query_budget'], 0)
    def test_case_review_preserves_exclusions(self):
        rows = {row['case_id']: row['status'] for row in case_review(Path('TAG_CH2_DATASET_V1_1'))}
        self.assertEqual(rows['EP03_M2'], 'ELIGIBLE_FOR_PILOT'); self.assertEqual(rows['EP04_M7'], 'EXCLUDED'); self.assertEqual(rows['EP05_M6'], 'DIAGNOSTIC_ONLY')

if __name__ == '__main__': unittest.main()
