import json
from pathlib import Path
import tempfile
import unittest

from scripts.e2.analyze_bookstore_motion import summarize
from scripts.e2.audit_bookstore_motion_parity import audit, explorer_defaults


class MotionFairnessTests(unittest.TestCase):
    def test_historical_parity_has_unverified_nav2(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = audit(Path(directory) / 'parity.csv')
        self.assertGreater(len(rows), 50)
        vmax = next(row for row in rows if row['parameter_name'] == 'explorer.max_linear_speed_vmax')
        self.assertEqual([vmax[k] for k in ('original_value', 'heuristic_value', 'ours_value')], ['0.5']*3)
        nav = next(row for row in rows if row['parameter_name'] == 'nav2.controller_server.FollowPath')
        self.assertEqual(nav['comparison_status'], 'NOT_VERIFIED')
        self.assertIn('MPPIController', nav['original_value'])

    def test_motion_statistics_and_missing_samples(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'odom.jsonl'
            self.assertEqual(summarize(path) if path.exists() else {'status': 'NOT_VERIFIED'}, {'status': 'NOT_VERIFIED'})
            rows = []
            for stamp, vx, omega in ((100, 0, 0), (200000100, .3, 0), (400000100, .3, .1)):
                rows.append({'header_stamp_ns': stamp, 'record_validity': 'VALID', 'payload': {'twist': {'linear_x': vx, 'linear_y': 0, 'angular_z': omega}}})
            path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
            result = summarize(path)
            self.assertAlmostEqual(result['stationary_observed_time_s'], .2)
            self.assertAlmostEqual(result['moving_observed_time_s'], .2)
            self.assertAlmostEqual(result['max_observed_linear_speed_mps'], .3)
            path.write_text(''.join(json.dumps(row)+'\n' for row in reversed(rows)))
            self.assertEqual(summarize(path)['status'], 'NOT_VERIFIED')


if __name__ == '__main__':
    unittest.main()
