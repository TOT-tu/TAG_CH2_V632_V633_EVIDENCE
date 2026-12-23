#!/usr/bin/env python3
import json, tempfile, unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parents[1] / 'e1'))
from analyze_e1_runtime import analyze

class MonitorRegressionTests(unittest.TestCase):
    def test_non_numeric_and_incomplete_json_are_ignored_safely(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'frontier_explorer.log').write_text('REDECISION_EXHAUSTED\n')
            (root / 'decision_navigation_closure_summary.json').write_text('{"partial":true}')
            (root / 'decision_1.json.tmp').write_text('{')
            result = analyze(root)
            self.assertEqual(result['statistics']['formal_decision_request_count'], 0)
            self.assertTrue(result['statistics']['redecision_exhausted_observed'])

if __name__ == '__main__': unittest.main()
