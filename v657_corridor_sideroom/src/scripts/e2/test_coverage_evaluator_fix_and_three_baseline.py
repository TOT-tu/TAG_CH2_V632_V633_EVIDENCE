"""Targeted offline tests for evaluator correction and three-baseline entry."""
import json
import math
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts.e2.analyze_79021_simplified_diagnosis import extract_boundary
from scripts.e2.bookstore_coverage_reference import coverage
from scripts.e2.validate_ch2_formal_bookstore import validate
from scripts.e2.read_gazebo_entity_pose import evaluate as evaluate_gazebo_pose, parse_json_stream, latest_entity_document
from scripts.e2.tag_ch2_simple_map_coverage_evaluator import evaluate_episode

ROOT = Path(__file__).resolve().parents[2]
EXPLORER = Path('/home/robot/frontier_exploration_ros2')
WORLD = Path('/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/bookstore/bookstore.world')
CONFIG = ROOT / 'scripts/e2/e2_pilot_configuration.json'
E2 = ROOT / 'scripts/e2/run_e2_experiment.sh'


class EvaluatorFixTests(unittest.TestCase):
    def test_G1_rectangle_boundary_excludes_interior(self):
        region = np.ones((9, 11), dtype=bool)
        boundary = extract_boundary(region)
        self.assertLess(int(boundary.sum()), int(region.sum()))
        self.assertFalse(bool(boundary[4, 5]))

    def test_G2_l_shape_boundary_has_no_interior(self):
        region = np.zeros((8, 8), dtype=bool)
        region[1:7, 1:4] = True; region[4:7, 1:7] = True
        boundary = extract_boundary(region)
        self.assertLess(int(boundary.sum()), int(region.sum()))
        self.assertFalse(bool(boundary[5, 2]))

    def test_G3_hollow_geometry_has_inner_and_outer_boundary(self):
        region = np.ones((15, 15), dtype=bool); region[5:10, 5:10] = False
        boundary = extract_boundary(region)
        self.assertTrue(bool(boundary[4, 7]))
        self.assertTrue(bool(boundary[5, 4]))
        self.assertFalse(bool(boundary[2, 2]))

    def test_G4_G5_G6_status_partition(self):
        mask = np.ones((2, 2), bool); grid = np.array([[0, -1], [100, 0]])
        result = coverage(mask, [0, 0], (np.eye(2), [0, 0]), grid, [0, 0], .05, 'PASS', reference_status='PASS')
        self.assertEqual(result['counts'], {'known_free': 2, 'known_occupied': 1, 'unknown': 1, 'outside_map': 0})
        self.assertEqual(result['status_partition_total'], 4)
        outside = coverage(mask, [0, 0], (np.eye(2), [0, 0]), grid[:1], [0, 0], .05, 'PASS', reference_status='PASS')
        self.assertEqual(outside['counts']['outside_map'], 2)

    def test_G7_origin_translation(self):
        mask = np.ones((1, 1), bool); grid = np.array([[0]])
        result = coverage(mask, [10, 20], (np.eye(2), [0, 0]), grid, [10, 20], .05, 'PASS', reference_status='PASS')
        self.assertEqual(result['counts']['known_free'], 1)

    def test_G8_origin_rotation(self):
        mask = np.ones((1, 2), bool); grid = np.array([[0, 100]])
        angle = math.pi / 2
        r = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
        result = coverage(mask, [0, 0], (r, [3, 4]), grid, [3, 4], .05, 'PASS', grid_yaw=angle, reference_status='PASS')
        self.assertEqual(result['counts']['known_free'], 1)
        self.assertEqual(result['counts']['known_occupied'], 1)

    def test_G9_raw_map_hash_semantics(self):
        value = json.loads((ROOT / 'TAG_CH2_79021_TF_TEMPORAL_CONSISTENCY.json').read_text())
        self.assertEqual(value['raw_occupancy_data_sha256'], 'a14d50022817bade3ff0c84b9b3693082007a11564a7bda69c05a9b6a5e2d9bf')
        self.assertNotEqual(value['raw_occupancy_data_sha256'], value['compressed_artifact_sha256'])

    def test_G10_G11_G12_new_evidence_and_qualification(self):
        result = json.loads((ROOT / 'TAG_CH2_COVERAGE_EVALUATION_V2_RESULT.json').read_text())
        self.assertEqual(result['status'], 'NOT_VERIFIED')
        self.assertEqual(len(result['snapshots']), 6)
        self.assertEqual(result['preferred_formal_exploration_snapshot'], 'exploration_end')
        rows = (ROOT / 'TAG_CH2_79021_GEOMETRY_RESIDUAL_CLASSIFICATION_V2.csv').read_text()
        self.assertIn('unknown_at_registered_cell', rows)

    def test_original_static_validator_is_real_mode_specific(self):
        alg = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
        exp = subprocess.check_output(['git', '-C', str(EXPLORER), 'rev-parse', 'HEAD'], text=True).strip()
        value = validate(ROOT, EXPLORER, WORLD, 'original', 'original_mrtsp', alg, exp, '79021', 'S0')
        self.assertEqual(value['algorithm_id'], 'ORIGINAL_MRTSP')
        self.assertIsNone(value['query_budget'])
        self.assertEqual(value['lightweight'], 'NOT_APPLICABLE')
        self.assertEqual(set(value['expected_parameter_counts']), {'/frontier_explorer'})

    def run_e2_preflight(self, algorithm_id):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); output = root / 'out'; fake = root / 'fake_e1.sh'
            fake.write_text('#!/usr/bin/env bash\nset -eu\nprintf \'%s\\n\' "$@" > "$FAKE_ARGS"\nwhile (($#)); do if [[ "$1" == --output ]]; then out="$2"; shift 2; else shift; fi; done\nmkdir -p "$out"\nprintf \'{"preflight":"PASS"}\\n\' > "$out/preflight_result.json"\nprintf \'{"runtime_started":false}\\n\' > "$out/nav_stall_observer_request.json"\n')
            fake.chmod(0o755)
            args = [str(E2), '--preflight', '--algorithm-id', algorithm_id, '--episode-id', 'THREE_BASELINE_S0_' + algorithm_id, '--output', str(output), '--configuration', str(CONFIG), '--scene', 'bookstore', '--source-revision', 'test', '--deployment-manifest', 'test', '--lifecycle-gate-mode', 'persistent']
            env = dict(os.environ, E2_CONTROLLED_TEST='1', E2_RUNNER_OVERRIDE=str(fake), FAKE_ARGS=str(root / 'args'))
            process = subprocess.run(args, cwd=ROOT, env=env, text=True, capture_output=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            payload = json.loads((output / 'preflight_forwarding_status.json').read_text())
            self.assertEqual(payload['status'], 'PASS')
            self.assertEqual(json.loads((output / 'episode_request.json').read_text())['real_ros_start_count'], 0)
            return (root / 'args').read_text()

    def test_engineering_pilot_is_explicit_and_requires_full_collector_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); output = root / 'out'; fake = root / 'fake_e1.sh'
            fake.write_text('#!/usr/bin/env bash\nset -eu\nprintf \'%s\\n\' "$@" > "$FAKE_ARGS"\nwhile (($#)); do if [[ "$1" == --output ]]; then out="$2"; shift 2; else shift; fi; done\nmkdir -p "$out"\nprintf \'{"preflight":"PASS"}\\n\' > "$out/preflight_result.json"\nprintf \'{"runtime_started":false}\\n\' > "$out/nav_stall_observer_request.json"\n')
            fake.chmod(0o755)
            args = [str(E2), '--preflight', '--engineering-pilot', '--algorithm-id', 'ORIGINAL_MRTSP',
                    '--episode-id', 'THREE_BASELINE_PILOT_ORIGINAL', '--output', str(output),
                    '--configuration', str(CONFIG), '--scene', 'bookstore', '--source-revision', 'test',
                    '--deployment-manifest', 'test', '--lifecycle-gate-mode', 'persistent']
            env = dict(os.environ, E2_CONTROLLED_TEST='1', E2_RUNNER_OVERRIDE=str(fake), FAKE_ARGS=str(root / 'args'))
            process = subprocess.run(args, cwd=ROOT, env=env, text=True, capture_output=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            request = json.loads((output / 'episode_request.json').read_text())
            self.assertEqual(request['execution_class'], 'ENGINEERING_PILOT_ONLY')
            self.assertTrue(request['engineering_pilot'])
            forwarded = (root / 'args').read_text()
            self.assertIn('--engineering-pilot', forwarded)
            self.assertIn('--require-full-map-tf-collector', forwarded)
            self.assertNotIn('--diagnostic-only', forwarded)

    def test_O1_original_common_entry_skips_online_node(self):
        args = self.run_e2_preflight('ORIGINAL_MRTSP')
        self.assertIn('--skip-tag-ch2', args)
        self.assertNotIn('--query-budget', args)

    def test_O2_heuristic_common_entry_keeps_online_node(self):
        self.assertNotIn('--skip-tag-ch2', self.run_e2_preflight('HEURISTIC_DP_ONLINE'))

    def test_heuristic_lightweight_is_forwarded_with_zero_query_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); output = root / 'out'; fake = root / 'fake_e1.sh'
            fake.write_text('#!/usr/bin/env bash\nset -eu\nprintf "%s\\n" "$@" > "$FAKE_ARGS"\nwhile (($#)); do if [[ "$1" == --output ]]; then out="$2"; shift 2; else shift; fi; done\nmkdir -p "$out"\nprintf \'{"preflight":"PASS"}\\n\' > "$out/preflight_result.json"\nprintf \'{"runtime_started":false}\\n\' > "$out/nav_stall_observer_request.json"\n')
            fake.chmod(0o755)
            args = [str(E2), '--preflight', '--algorithm-id', 'HEURISTIC_DP_ONLINE',
                    '--enable-lightweight-raw-cost-currency', '--episode-id', 'heuristic-lightweight',
                    '--output', str(output), '--configuration', str(CONFIG), '--scene', 'bookstore',
                    '--source-revision', 'test', '--deployment-manifest', 'test', '--lifecycle-gate-mode', 'persistent']
            env = dict(os.environ, E2_CONTROLLED_TEST='1', E2_RUNNER_OVERRIDE=str(fake), FAKE_ARGS=str(root / 'args'))
            process = subprocess.run(args, cwd=ROOT, env=env, text=True, capture_output=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertIn('--enable-lightweight-raw-cost-currency', (root / 'args').read_text())
            request = json.loads((output / 'episode_request.json').read_text())
            self.assertEqual(request['configuration']['query_budget'], 0)
            self.assertEqual(request['configuration']['mode'], 'tag_ch2_refinement')

    def test_O3_ours_common_entry_keeps_online_node(self):
        self.assertNotIn('--skip-tag-ch2', self.run_e2_preflight('TWO_STAGE_OURS_ONLINE'))

    def test_O4_original_bad_strategy_is_rejected(self):
        alg = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
        exp = subprocess.check_output(['git', '-C', str(EXPLORER), 'rev-parse', 'HEAD'], text=True).strip()
        with self.assertRaisesRegex(ValueError, 'ALGORITHM_STRATEGY_MISMATCH'):
            validate(ROOT, EXPLORER, WORLD, 'original', 'heuristic_dp', alg, exp, '79021', 'S0')

    def test_O5_original_yaml_contract(self):
        text = (ROOT / 'scripts/e2/config/original_mrtsp_explorer.yaml').read_text()
        self.assertIn('mrtsp_solver: dp', text)
        self.assertIn('tag_ch2_candidate_export_enabled: false', text)

    def test_P1_gazebo_pose_gate_rejects_wrong_entity_or_start(self):
        payload = {'header': {'stamp': {'sec': 12, 'nsec': 3}}, 'pose': [
            {'name': 'mogi_bot', 'position': {'x': 1, 'y': 2, 'z': 0.1},
             'orientation': {'x': 0, 'y': 0, 'z': 0, 'w': 1}}]}
        start = {'world_x_m': 1, 'world_y_m': 2, 'world_z_m': .1, 'world_yaw_rad': 0}
        self.assertEqual(evaluate_gazebo_pose(payload, 'mogi_bot', start)['status'], 'PASS')
        with self.assertRaisesRegex(ValueError, 'IDENTITY_NOT_UNIQUE'):
            evaluate_gazebo_pose({'header': payload['header'], 'pose': []}, 'mogi_bot', start)
        wrong = dict(start, world_x_m=9)
        self.assertEqual(evaluate_gazebo_pose(payload, 'mogi_bot', wrong)['status'], 'GAZEBO_START_POSE_MISMATCH')

    def test_P2_historical_missing_pose_is_not_a_crash_or_roi_qualification(self):
        episode = Path('/home/robot/TAG_CH2_HEURISTIC_LIGHTWEIGHT_S0_REAL_PILOT_98302/episode')
        result = evaluate_episode(episode, ROOT / 'TAG_CH2_BOOKSTORE_SIMPLE_INDOOR_ROI_V1.json')
        self.assertEqual(result['raw_map_metric_status'], 'PASS')
        self.assertEqual(result['gazebo_initial_pose_status'], 'NOT_VERIFIED')
        self.assertEqual(result['formal_coverage_qualification'], 'INDOOR_COVERAGE_NOT_VERIFIED')

    def test_P3_start_name_is_forwarded_by_production_e2_entry(self):
        args = self.run_e2_preflight('HEURISTIC_DP_ONLINE')
        self.assertIn('--start-name', args)
        self.assertIn('S0', args)
        source = (ROOT / 'scripts/e1/run_e1_online.sh').read_text()
        self.assertIn('--start "$START_NAME"', source)
        self.assertNotIn('--start S1 --world default', source)

    def test_P4_gz_json_stream_uses_pose_document(self):
        first = {'pose': [{'name': 'mogi_bot'}]}
        second = {'pose': [{'name': 'mogi_bot', 'position': {'x': 1}}]}
        value = parse_json_stream(json.dumps(first) + '\n' + json.dumps(second) + '\n')
        self.assertEqual(value, second)

    def test_P5_pose_stream_identity_clock_and_geometry(self):
        def doc(sec, names=('mogi_bot',), x=1.23):
            return {'header': {'stamp': {'sec': sec, 'nsec': 0}}, 'pose': [
                {'name': name, 'position': {'x': x, 'y': 6.35, 'z': .11},
                 'orientation': {'x': 0, 'y': 0, 'z': -0.999135, 'w': .041581}}
                for name in names]}
        encode = lambda *rows: '\n'.join(json.dumps(row) for row in rows)
        stamp, selected, count = latest_entity_document(encode(doc(1), doc(2)), 'mogi_bot', 1_000_000_000)
        self.assertEqual((stamp, count), (2_000_000_000, 2))
        self.assertEqual(selected, doc(2))
        self.assertEqual(latest_entity_document(encode(doc(3)), 'mogi_bot')[0], 3_000_000_000)
        for raw, cause in [
            (encode(doc(1), doc(2, ('other',))), 'GAZEBO_ENTITY_IDENTITY_NOT_UNIQUE_OR_MISSING'),
            (encode(doc(2, ('mogi_bot', 'mogi_bot'))), 'GAZEBO_ENTITY_IDENTITY_NOT_UNIQUE_OR_MISSING'),
            (encode(doc(2, ('other',))), 'GAZEBO_ENTITY_IDENTITY_NOT_UNIQUE_OR_MISSING'),
            (encode(doc(0)), 'GAZEBO_POSE_STAMP_INVALID'),
            (encode(doc(2), doc(2)), 'GAZEBO_POSE_TIMESTAMP_AMBIGUOUS'),
        ]:
            with self.subTest(cause=cause), self.assertRaisesRegex(ValueError, cause):
                latest_entity_document(raw, 'mogi_bot')
        with self.assertRaisesRegex(ValueError, 'STALE'):
            latest_entity_document(encode(doc(2)), 'mogi_bot', 2_000_000_000)
        malformed = doc(2)
        malformed['pose'][0]['orientation']['w'] = 9
        with self.assertRaisesRegex(ValueError, 'GAZEBO_POSE_INVALID'):
            latest_entity_document(encode(malformed), 'mogi_bot')
        start = {'world_x_m': 1.23, 'world_y_m': 6.35, 'world_z_m': .11, 'world_yaw_rad': -3.10}
        self.assertEqual(evaluate_gazebo_pose(doc(2), 'mogi_bot', start)['status'], 'PASS')
        self.assertEqual(evaluate_gazebo_pose(doc(2, x=4), 'mogi_bot', start)['status'], 'GAZEBO_START_POSE_MISMATCH')


if __name__ == '__main__':
    unittest.main(verbosity=2)
