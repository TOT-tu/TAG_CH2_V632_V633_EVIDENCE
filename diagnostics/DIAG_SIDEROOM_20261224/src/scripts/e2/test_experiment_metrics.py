#!/usr/bin/env python3
import tempfile
import unittest
from pathlib import Path
from experiment_metrics import coverage_percent, cumulative_distance, target_metrics, write_samples

class MetricsTests(unittest.TestCase):
    def grid(self, data, width=2):
        return {'info': {'width': width, 'height': len(data)//width, 'resolution': 1.0, 'origin': {'x':0.0,'y':0.0,'yaw':0.0}}, 'data': data}
    def test_fixed_denominator_and_expansion(self):
        ref = self.grid([0,0,0,0])
        self.assertEqual(coverage_percent(ref, self.grid([0,-1,0,-1]))['coverage_percent'], 50.0)
        self.assertEqual(coverage_percent(ref, self.grid([0,-1,0,-1,-1,-1], 3))['reference_free_cells'], 4)
    def test_distance_and_unreached_target(self):
        self.assertAlmostEqual(cumulative_distance([{'x':0,'y':0},{'x':3,'y':4},{'x':3,'y':5}]), 6.0)
        self.assertIsNone(target_metrics([{'sim_time_s':1,'distance_m':2,'coverage_percent':40}], 90)['time_to_target_coverage'])
    def test_csv_output(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'samples.csv'; write_samples(path, [{'sim_time_s':1,'wall_time_s':2,'coverage_percent':3,'distance_m':4}]); self.assertIn('coverage_percent', path.read_text())

if __name__ == '__main__': unittest.main()
