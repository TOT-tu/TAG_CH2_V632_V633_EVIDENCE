#!/usr/bin/env python3
import json, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'scripts/e2/e2_pilot_configuration.json'
RUNNER = ROOT / 'scripts/e2/run_e2_experiment.sh'

class OnlineReadinessCloseoutTests(unittest.TestCase):
    def test_all_modes_and_explicit_scene_limits(self):
        cfg = json.loads(CONFIG.read_text())
        self.assertEqual(cfg['scenes'], ['bookstore', 'corridor'])
        self.assertEqual(cfg['algorithms']['ORIGINAL_MRTSP']['max_candidates'], 12)
        self.assertEqual(cfg['algorithms']['ORIGINAL_MRTSP']['planning_horizon'], 8)
        self.assertEqual(cfg['algorithms']['HEURISTIC_DP_ONLINE']['query_budget'], 0)
        self.assertEqual(cfg['algorithms']['TWO_STAGE_OURS_ONLINE']['query_budget'], 3)

    def test_configuration_rejects_budget_contract_changes(self):
        from e2_experiment_config import validate_config
        cfg = json.loads(CONFIG.read_text())
        for algorithm, value in [('TWO_STAGE_OURS_ONLINE', 5), ('HEURISTIC_DP_ONLINE', 1)]:
            bad = json.loads(json.dumps(cfg)); bad['algorithms'][algorithm]['query_budget'] = value
            with self.assertRaises(ValueError): validate_config(bad)
        bad = json.loads(json.dumps(cfg)); bad['algorithms']['ORIGINAL_MRTSP']['query_budget'] = 0
        with self.assertRaises(ValueError): validate_config(bad)

    def test_invalid_scene_rejected_before_output(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / 'out'
            p = subprocess.run([str(RUNNER), '--preflight', '--algorithm-id', 'ORIGINAL_MRTSP',
                                '--episode-id', 'invalid-scene', '--scene', 'unknown', '--output', str(out),
                                '--configuration', str(CONFIG)], text=True, capture_output=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn('E2_SCENE_INVALID', p.stderr)
            self.assertFalse(out.exists())

    def test_readiness_request_is_non_action(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); out = root / 'out'; fake = root / 'fake_runner.sh'
            fake.write_text('#!/usr/bin/env bash\nwhile (($#)); do if [[ "$1" == "--output" ]]; then out="$2"; shift 2; else shift; fi; done\nprintf \'{"preflight":"PASS"}\\n\' > "$out/preflight_result.json"\nprintf \'{"runtime_started":false}\\n\' > "$out/nav_stall_observer_request.json"\n')
            fake.chmod(0o755)
            env = dict(__import__('os').environ, E2_CONTROLLED_TEST='1', E2_RUNNER_OVERRIDE=str(fake))
            p = subprocess.run([str(RUNNER), '--preflight', '--algorithm-id', 'HEURISTIC_DP_ONLINE',
                                '--episode-id', 'readiness-only', '--scene', 'bookstore', '--output', str(out),
                                '--configuration', str(CONFIG), '--source-revision', 'test', '--deployment-manifest', 'test'],
                               text=True, capture_output=True, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            payload = json.loads((out / 'episode_request.json').read_text())
            self.assertEqual(payload['status'], 'PREFLIGHT_ONLY')
            self.assertEqual(payload['real_action_submission_count'], 0)
            self.assertEqual(json.loads((out / 'preflight_forwarding_status.json').read_text())['status'], 'PASS')

    def test_readiness_only_executes_production_branch_without_finalizer(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); out = root / 'out'; fake = root / 'fake_runner.sh'
            fake.write_text('#!/usr/bin/env bash\nwhile (($#)); do if [[ "$1" == "--output" ]]; then out="$2"; shift 2; else shift; fi; done\nmkdir -p "$out"\nprintf \'{"status":"READY_NO_START","explorer_start_sent":false,"action_submission_count":0}\\n\' > "$out/readiness_only_result.json"\nexit 0\n'); fake.chmod(0o755)
            env = dict(__import__('os').environ, E2_CONTROLLED_TEST='1', E2_RUNNER_OVERRIDE=str(fake))
            p = subprocess.run([str(RUNNER), '--readiness-only', '--algorithm-id', 'HEURISTIC_DP_ONLINE',
                                '--episode-id', 'readiness-production-branch', '--scene', 'bookstore', '--output', str(out),
                                '--configuration', str(CONFIG), '--source-revision', 'test', '--deployment-manifest', 'test'],
                               text=True, capture_output=True, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            result = json.loads((out / 'readiness_only_result.json').read_text())
            self.assertEqual(result['status'], 'READY_NO_START')
            finalization = json.loads((out / 'metric_finalization_status.json').read_text())
            self.assertEqual(finalization['metric_finalization_status'], 'NOT_APPLICABLE')
            self.assertFalse((out / 'metrics' / 'episode_metric_admission.json').exists())

    def test_readiness_only_preserves_runner_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); out = root / 'out'; fake = root / 'fake_runner.sh'
            fake.write_text('#!/usr/bin/env bash\nexit 17\n'); fake.chmod(0o755)
            env = dict(__import__('os').environ, E2_CONTROLLED_TEST='1', E2_RUNNER_OVERRIDE=str(fake))
            p = subprocess.run([str(RUNNER), '--readiness-only', '--algorithm-id', 'HEURISTIC_DP_ONLINE',
                                '--episode-id', 'readiness-production-failure', '--scene', 'bookstore', '--output', str(out),
                                '--configuration', str(CONFIG), '--source-revision', 'test', '--deployment-manifest', 'test'],
                               text=True, capture_output=True, env=env)
            self.assertEqual(p.returncode, 17)
            self.assertFalse((out / 'metrics' / 'episode_metric_admission.json').exists())

    def test_metric_status_never_passes_without_samples(self):
        import sys
        sys.path.insert(0, str(ROOT / 'scripts/e2'))
        from collect_episode_metrics import collector_status
        self.assertEqual(collector_status(0, True, 'SIGTERM'), 'NOT_MEASURED')
        self.assertEqual(collector_status(2, True, 'SIGTERM'), 'PASS')

    def test_node_gate_modes(self):
        import sys
        sys.path.insert(0, str(ROOT / 'scripts/e1'))
        from node_gate import node_counts_allowed
        self.assertTrue(node_counts_allowed(True, 1, 0)); self.assertFalse(node_counts_allowed(True, 1, 1))
        self.assertTrue(node_counts_allowed(False, 1, 1)); self.assertFalse(node_counts_allowed(False, 1, 0))

    def test_episode_intervals_require_sim_boundaries(self):
        import sys
        sys.path.insert(0, str(ROOT / 'scripts/e2'))
        from experiment_metrics import episode_interval_metrics
        result = episode_interval_metrics({'start_sim_time': 10, 'frontier_end_sim_time': 25, 'return_success_sim_time': 40,
                                           'start_distance_m': 1, 'frontier_end_distance_m': 4, 'return_success_distance_m': 6}, [])
        self.assertEqual(result['explore_time_s'], 15); self.assertEqual(result['return_time_s'], 15)
        self.assertEqual(result['explore_distance_m'], 3)
        missing = episode_interval_metrics({'start_sim_time': 10}, [])
        self.assertEqual(missing['explore_time_s'], 'NOT_MEASURED')
        self.assertEqual(episode_interval_metrics({'episode_id_start': 'a', 'episode_id_end': 'b', 'start_sim_time': 1,
                                                   'frontier_end_sim_time': 2, 'return_success_sim_time': 3}, [])['explore_time_s'], 'NOT_MEASURED')

    def test_historical_natural_completion_requires_return_terminal(self):
        import sys, shutil, os
        sys.path.insert(0, str(ROOT / 'scripts/e1'))
        from analyze_e1_runtime import analyze
        historical = Path('/home/robot/TAG_CH2_E2_RUNTIME_RECOVERY_AND_FULL_EXPLORATION_20261130_EVIDENCE_REPO/current_attempt/attempt_01/explorer.log')
        self.assertTrue(historical.is_file())
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); shutil.copy2(historical, root / 'explorer.log')
            result = analyze(root)['episode_completion']
            self.assertTrue(result['start_confirmed']); self.assertTrue(result['exploration_phase_complete'])
            self.assertTrue(result['return_success']); self.assertTrue(result['episode_complete'])
            text = historical.read_text(); text = text.replace('Returned to start pose', 'Return completion unavailable')
            (root / 'explorer.log').write_text(text)
            self.assertFalse(analyze(root)['episode_completion']['episode_complete'])

    def test_monitor_final_runtime_trigger_uses_experiment_completion(self):
        import os, shutil, sys
        historical = Path('/home/robot/TAG_CH2_E2_RUNTIME_RECOVERY_AND_FULL_EXPLORATION_20261130_EVIDENCE_REPO/current_attempt/attempt_01/explorer.log')
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); shutil.copy2(historical, root / 'explorer.log')
            output = root / 'summary.json'
            p = subprocess.run([sys.executable, str(ROOT / 'scripts/e1/monitor_e1_runtime.py'), '--evidence-root', str(root), '--run-id', 'e2-test-run',
                                '--duration-s', '1', '--pid', str(os.getpid()), '--output', str(output), '--mode', 'EXPERIMENT_MODE'],
                               text=True, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            trigger = json.loads((root / 'runtime_stop_trigger.json').read_text())
            self.assertEqual(trigger['reason'], 'FRONTIER_EXHAUSTED')
            self.assertTrue(trigger['episode_complete'])
            self.assertFalse(trigger['validation_target_met'])

if __name__ == '__main__': unittest.main()
