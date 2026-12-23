"""Offline tests for the fixed indoor ROI metric and post-run runner gate."""
import json
import gzip
import math
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts.e2.tag_ch2_simple_map_coverage_evaluator import evaluate_snapshot, load_snapshot

ROOT = Path(__file__).resolve().parents[2]
ROI = ROOT / 'TAG_CH2_BOOKSTORE_SIMPLE_INDOOR_ROI_V1.json'


def roi_for(shape=(2, 2)):
    return {'reference_raster_resolution_m': .05}


class SimpleCoverageTests(unittest.TestCase):
    def meta(self, width=2, height=2, origin=(0, 0), yaw=0):
        return {'width': width, 'height': height, 'resolution_m': .05,
                'origin_position_xyz': [origin[0], origin[1], 0],
                'origin_orientation_xyzw': [0, 0, math.sin(yaw / 2), math.cos(yaw / 2)]}

    def points(self, count=4):
        return np.array([[.025, .025], [.075, .025], [.025, .075], [.075, .075]][:count])

    def test_M1_all_known(self):
        value = evaluate_snapshot(self.meta(), np.zeros((2, 2), np.int8), roi_for(), self.points(), (0, 0, 0))
        self.assertEqual(value['indoor_unknown_area_m2'], 0)
        self.assertEqual(value['indoor_map_coverage_percent'], 100)

    def test_M2_all_unknown(self):
        value = evaluate_snapshot(self.meta(), -np.ones((2, 2), np.int8), roi_for(), self.points(), (0, 0, 0))
        self.assertEqual(value['indoor_known_area_m2'], 0)
        self.assertAlmostEqual(value['indoor_unknown_area_m2'], .01)

    def test_M3_partial_free_and_occupied(self):
        grid = np.array([[0, 50], [-1, 0]], np.int8)
        value = evaluate_snapshot(self.meta(), grid, roi_for(), self.points(), (0, 0, 0))
        self.assertEqual((value['roi_known_free_cells'], value['roi_known_occupied_cells'], value['roi_unknown_cells']), (2, 1, 1))
        self.assertEqual(value['status_partition_total'], 4)

    def test_M4_map_dimensions_change(self):
        value = evaluate_snapshot(self.meta(3, 1), np.array([[0, 0, -1]], np.int8), {'reference_raster_resolution_m': .05}, self.points(2), (0, 0, 0))
        self.assertEqual(value['raw_map_total_cells'], 3)

    def test_M5_origin_translation(self):
        value = evaluate_snapshot(self.meta(origin=(10, 20)), np.zeros((2, 2), np.int8), roi_for(), self.points(), (0, 0, 0))
        self.assertEqual(value['roi_outside_map_cells'], 4)

    def test_M6_origin_rotation_is_applied(self):
        angle = math.pi / 2
        grid = np.array([[0, 50], [0, 0]], np.int8)
        points = np.array([[-0.025, 0.025], [-0.025, 0.075]])
        value = evaluate_snapshot(self.meta(yaw=angle), grid, {'reference_raster_resolution_m': .05}, points, (0, 0, 0))
        self.assertEqual(value['roi_known_free_cells'], 1)
        self.assertEqual(value['roi_known_occupied_cells'], 1)

    def test_M7_roi_inside_map(self):
        value = evaluate_snapshot(self.meta(), np.zeros((2, 2), np.int8), roi_for(), self.points(), (0, 0, 0))
        self.assertEqual(value['roi_outside_map_cells'], 0)

    def test_M8_roi_partly_outside_map(self):
        points = np.array([[.025, .025], [.075, .025], [1.025, 1.025]])
        value = evaluate_snapshot(self.meta(), np.zeros((2, 2), np.int8), roi_for(), points, (0, 0, 0))
        self.assertEqual(value['roi_outside_map_cells'], 1)

    def test_M9_fixed_polygon_is_algorithm_independent(self):
        value = json.loads(ROI.read_text())
        self.assertEqual(value['world_sha256'], 'ff40af6491f64be438fbf6d40298d981ef7a5f5ffb7f4489aeee00d885121498')
        self.assertEqual(value['qualification_status'], 'SIMPLE_ROI_STATIC_SOURCE_READY')

    def test_M10_same_physical_map_under_rigid_rotation(self):
        points = self.points()
        base = evaluate_snapshot(self.meta(), np.array([[0, 50], [0, -1]], np.int8), roi_for(), points, (0, 0, 0))
        angle = .7; r = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
        rotated_points = points @ r.T
        rotated = evaluate_snapshot(self.meta(yaw=angle), np.array([[0, 50], [0, -1]], np.int8), roi_for(), rotated_points, (0, 0, 0))
        self.assertEqual(base['roi_known_free_cells'], rotated['roi_known_free_cells'])
        self.assertEqual(base['roi_known_occupied_cells'], rotated['roi_known_occupied_cells'])

    def test_M11_invalid_origin_is_rejected(self):
        meta = self.meta(); meta['origin_orientation_xyzw'] = [0, 0, 0, 2]
        with self.assertRaisesRegex(ValueError, 'MAP_ORIGIN_QUATERNION_INVALID'):
            evaluate_snapshot(meta, np.zeros((2, 2), np.int8), roi_for(), self.points(), (0, 0, 0))

    def test_M12_historical_79021_result_is_independent(self):
        value = json.loads((ROOT / 'TAG_CH2_79021_SIMPLE_COVERAGE_REEVALUATION_RESULT.json').read_text())
        end = next(x for x in value['snapshots'] if x['name'] == 'exploration_end')
        self.assertAlmostEqual(end['indoor_map_coverage_percent'], 91.31984960456373)
        self.assertEqual(value['preferred_exploration_snapshot'], 'exploration_end')

    def test_M13_coverage_result_does_not_claim_formal_qualification(self):
        value = json.loads((ROOT / 'TAG_CH2_79021_SIMPLE_COVERAGE_REEVALUATION_RESULT.json').read_text())
        self.assertEqual(value['formal_coverage_qualification'], 'INDOOR_COVERAGE_NOT_VERIFIED')

    def test_M14_runner_has_post_run_not_prestart_coverage_gate(self):
        source = (ROOT / 'scripts/e2/run_ch2_formal_bookstore.sh').read_text()
        self.assertNotIn('FORMAL_REFERENCE_NOT_ADMITTED', source)
        self.assertNotIn('FORMAL_EVIDENCE_GATE_NOT_IMPLEMENTED', source)
        self.assertIn('coverage_evaluation.json', source)
        self.assertIn('if docker inspect "$container_id" >"$evidence.after_remove.log"', source)
        self.assertIn('NOT_VERIFIED_REAL_EPISODE_NO_ARTIFACT', source)

    def test_M15_generic_evaluator_does_not_inherit_historical_run_identity(self):
        source = (ROOT / 'scripts/e2/tag_ch2_simple_map_coverage_evaluator.py').read_text()
        self.assertNotIn('79021 is historical S1', source)
        self.assertIn('diagnostic geometry evidence only', source)

    def test_M15_map_sha_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            meta = {'schema': 'tag_ch2_full_occupancy_grid_v1', 'frame_id': 'map', 'data_length': 1,
                    'width': 1, 'height': 1, 'data_sha256': '0' * 64}
            (root / 'bad.json').write_text(json.dumps(meta))
            (root / 'bad.int8.gz').write_bytes(gzip.compress(b'\x00'))
            with self.assertRaisesRegex(ValueError, 'MAP_ARTIFACT_INVALID'):
                load_snapshot(root, {'metadata': 'bad.json', 'data': 'bad.int8.gz'})


if __name__ == '__main__':
    unittest.main(verbosity=2)
