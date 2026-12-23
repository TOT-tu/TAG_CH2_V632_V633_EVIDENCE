"""Offline acceptance tests for TAG_CH2-CH2-79021 simplified diagnosis."""
import json
import subprocess
import unittest
from pathlib import Path

from scripts.e2.bookstore_coverage_reference import registration_gate
from scripts.e2.bookstore_coverage_reference_v2 import create
from scripts.e2.analyze_79021_simplified_diagnosis import tf_report
from scripts.e2.evaluate_ch2_calibration_map import evaluate
from scripts.e2.validate_ch2_formal_bookstore import validate


ROOT = Path(__file__).resolve().parents[2]
WORLD = Path('/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/bookstore/bookstore.world')
STARTS = ROOT / 'scripts/e2/config/bookstore_multistart_starts.json'
NAV = Path('/home/robot/autonomous-exploration-demo-benchmark/simulation/Week-7-8-ROS2-Navigation/bme_ros2_navigation/config/navigation.yaml')
V1 = ROOT / 'TAG_CH2_BOOKSTORE_S1_REFERENCE_MASK_V1.npz'
TF = ROOT / 'TAG_CH2_79021_TF_TEMPORAL_CONSISTENCY.json'
RAW = Path('/home/robot/TAG_CH2_CH2_CALIBRATION_20261212_PILOT_79021')
RVIZ = Path('/home/robot/autonomous-exploration-demo-benchmark/simulation/Week-7-8-ROS2-Navigation/bme_ros2_navigation/rviz/navigation.rviz')
EXPLORER = Path('/home/robot/frontier_exploration_ros2')
HISTORICAL_EXPLORER_SHA = '11bf6c2a542d05c924d1902e1e72588f9932ece2'


def current_source_shas():
    algorithm_sha = subprocess.check_output(
        ['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True
    ).strip()
    explorer_sha = subprocess.check_output(
        ['git', '-C', str(EXPLORER), 'rev-parse', 'HEAD'], text=True
    ).strip()
    return algorithm_sha, explorer_sha


class SimplifiedDiagnosisTests(unittest.TestCase):
    def test_s0_and_s1_are_explicit_and_distinct(self):
        starts = json.loads(STARTS.read_text())['starts']
        self.assertEqual(starts['S0']['source'], 'benchmark_launch_default')
        self.assertNotEqual(starts['S0']['world_x_m'], starts['S1']['world_x_m'])

    def test_s0_s1_orientation_difference_is_frozen(self):
        starts = json.loads(STARTS.read_text())['starts']
        self.assertAlmostEqual(starts['S1']['world_yaw_rad'] - starts['S0']['world_yaw_rad'], .446282243509, places=9)

    def test_historical_relative_rotation_is_recorded(self):
        result = json.loads((ROOT / 'TAG_CH2_78002_MAP_ORIENTATION_VERIFICATION_RESULT.json').read_text())
        self.assertAlmostEqual(result['map_s1_to_s0_registration']['theta_deg'], 25.405417891516535, places=12)

    def test_s0_reference_has_same_static_primary_and_named_secondary(self):
        _, s0, _, _, _, d0 = create(WORLD, STARTS, NAV, V1, 'S0')
        _, s1, _, _, _, d1 = create(WORLD, STARTS, NAV, V1, 'S1')
        self.assertEqual(int(s0.sum()), int(s1.sum()))
        self.assertEqual(d0['secondary_definition'], 'ROBOT_CENTER_TRAVERSABLE_S0')
        self.assertEqual(d1['secondary_definition'], 'ROBOT_CENTER_TRAVERSABLE_S1')

    def test_registration_positive_and_negative(self):
        import numpy as np
        world = np.array([[0, 0], [1, 0], [0, 1], [2, 2], [3, 1]], float)
        theta = .3
        r = np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
        mapped = world @ r.T + [2, -1]
        regions = ['a', 'b', 'c', 'd', 'e']
        self.assertEqual(registration_gate(world, mapped, r, [2, -1], regions), 'PASS')
        self.assertEqual(registration_gate(world, mapped + [1, 0], r, [2, -1], regions), 'NOT_VERIFIED')

    def test_tf_evidence_preserves_unverified_temporal_status(self):
        value = json.loads(TF.read_text())
        self.assertEqual(value['start_transform_status'], 'START_TRANSFORM_TEMPORAL_CONSISTENCY_UNVERIFIED')
        self.assertGreater(value['max_abs_tf_map_stamp_delta_s'], 0)
        self.assertEqual(value['samples'][0]['sample'], 'cleanup_final')

    def test_six_map_origins_and_tf_pairs_exist(self):
        report = tf_report(RAW / 'episode/metrics/full_map_artifacts')
        self.assertEqual(len(report['samples']), 7)
        self.assertEqual(json.loads((RAW / 'episode/metrics/full_map_artifacts/artifact_manifest.json').read_text())['snapshot_count'], 6)
        self.assertTrue(all('map_to_odom_stamp_delta_s' in row for row in report['samples']))

    def test_initial_and_final_transform_are_not_claimed_identical(self):
        value = json.loads(TF.read_text())
        start = next(x for x in value['samples'] if x['sample'] == 'exploration_start')
        final = next(x for x in value['samples'] if x['sample'] == 'cleanup_final')
        self.assertGreater(final['map_to_odom_delta_from_start_m'], .1)

    def test_geometry_categories_are_source_defined(self):
        rows = (ROOT / 'TAG_CH2_79021_GEOMETRY_RESIDUAL_CLASSIFICATION.csv').read_text()
        for category in ('RELIABLE_WALL_STRUCTURE', 'RELIABLE_BUILDING_BOUNDARY', 'COMPLEX_MESH_PROXY'):
            self.assertIn(category, rows)

    def test_proxy_error_is_reported_separately(self):
        lines = (ROOT / 'TAG_CH2_79021_GEOMETRY_RESIDUAL_CLASSIFICATION.csv').read_text().splitlines()
        proxy = next(line for line in lines if line.startswith('COMPLEX_MESH_PROXY'))
        self.assertIn('SOURCE_BOUNDARY_CLASSIFIED', proxy)

    def test_original_0637_result_is_reproducibly_recorded(self):
        result = json.loads((ROOT / 'TAG_CH2_CHAPTER2_CALIBRATION_BOOKSTORE_RESULT.json').read_text())
        self.assertAlmostEqual(result['registration']['registration']['global_p95_m'], .6374857476848712)
        recomputed = evaluate(RAW / 'episode/metrics/full_map_artifacts',
                              RAW / 'episode/gazebo_initial_entity_pose.json',
                              ROOT / 'TAG_CH2_BOOKSTORE_S1_REFERENCE_V2.json',
                              ROOT / 'TAG_CH2_BOOKSTORE_S1_REFERENCE_V2.npz')
        self.assertEqual(recomputed['status'], 'CH2_REAL_MAP_REGISTRATION_FAILED')
        self.assertAlmostEqual(recomputed['registration']['global_p95_m'], .6374857476848712)

    def test_rotation_gate_rejects_reflection(self):
        import numpy as np
        points = np.array([[0, 0], [1, 0], [0, 1], [2, 2]], float)
        self.assertEqual(registration_gate(points, points, np.diag([-1, 1]), [0, 0], list('abcd')), 'NOT_VERIFIED')

    def test_rviz_fixed_frame_is_map_and_map_topic_is_present(self):
        text = RVIZ.read_text()
        self.assertIn('Fixed Frame: map', text)
        self.assertIn('Value: /map', text)
        self.assertIn('Value: /map_updates', text)

    def test_s0_static_entry_is_valid_for_both_modes(self):
        alg, exp = current_source_shas()
        h = validate(ROOT, EXPLORER, WORLD, 'heuristic', 'heuristic_dp', alg, exp, '79021', 'S0')
        o = validate(ROOT, EXPLORER, WORLD, 'ours', 'two_stage_ours', alg, exp, '79021', 'S0')
        self.assertEqual((h['start'], o['start']), ('S0', 'S0'))
        self.assertEqual((h['status'], o['status']), ('PASS_STATIC', 'PASS_STATIC'))
        self.assertEqual((h['algorithm_id'], o['algorithm_id']),
                         ('HEURISTIC_DP_ONLINE', 'TWO_STAGE_OURS_ONLINE'))
        self.assertEqual((h['strategy'], o['strategy']), ('heuristic_dp', 'two_stage_ours'))

    def test_endgame_and_lightweight_are_isolated(self):
        alg, exp = current_source_shas()
        h = validate(ROOT, EXPLORER, WORLD, 'heuristic', 'heuristic_dp', alg, exp, '79021', 'S0')
        o = validate(ROOT, EXPLORER, WORLD, 'ours', 'two_stage_ours', alg, exp, '79021', 'S0')
        self.assertTrue(h['lightweight']); self.assertTrue(o['lightweight'])
        self.assertEqual((h['endgame'], o['endgame']), ('off', 'off'))
        self.assertEqual((h['query_budget'], o['query_budget']), (0, 3))

    def test_historical_explorer_sha_is_rejected_for_both_modes(self):
        algorithm_sha, current_explorer_sha = current_source_shas()
        self.assertNotEqual(current_explorer_sha, HISTORICAL_EXPLORER_SHA)
        for algorithm, strategy in (
            ('heuristic', 'heuristic_dp'),
            ('ours', 'two_stage_ours'),
        ):
            with self.subTest(algorithm=algorithm):
                with self.assertRaisesRegex(ValueError, '^SOURCE_SHA_MISMATCH$'):
                    validate(
                        ROOT, EXPLORER, WORLD, algorithm, strategy,
                        algorithm_sha, HISTORICAL_EXPLORER_SHA, '79021', 'S0',
                    )

    def test_archived_run_identity_is_unchanged(self):
        manifest = json.loads((RAW / 'episode/metrics/full_map_artifacts/artifact_manifest.json').read_text())
        self.assertEqual(manifest['run_id'], 'CH2_CALIBRATION_TWO_STAGE_OURS_ONLINE_S1_79021')
        self.assertEqual(manifest['source_identity']['explorer_runtime_sha'], '11bf6c2a542d05c924d1902e1e72588f9932ece2')


if __name__ == '__main__':
    unittest.main()
