#!/usr/bin/env python3
"""Production-interface tests for the Experiment 1 C1 integration.

The positive adapter cases intentionally point at existing historical C1
directories outside Git.  They are not generated fixtures and their K=4
configuration is expected to be rejected by the new K=8 selection gate.
"""
from __future__ import annotations

import json
import copy
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from experiment1_c1_adapter import AdapterError, adapt_real_c1_problem
from experiment1_capture_chain import load_config, select_problems
from experiment1_real_runner import (
    C1_RUNNER, EXPORTER_LAUNCH, production_entrypoint_review,
    build_delegated_c1_command, runtime_identity_preflight,
)


ROOT = Path(__file__).resolve().parents[2]
HISTORICAL_CASES = {
    2: (
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/c1_export/problem_0b7702fcf09a7f4edeb4d9043cc3e0df23f7f231f84fc4e8d604024215cfdaf6",
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/c1_export/capture_events.jsonl",
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/runtime/capture_configuration.json",
    ),
    5: (
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/c1_export/problem_963ca9e3e69e21cdb88f82e84986ed31123b1ed0936905fa4985d090c2e03e09",
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/c1_export/capture_events.jsonl",
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/runtime/capture_configuration.json",
    ),
    6: (
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP05/attempt_01/attempt/c1_export/problem_5c89279c049f489df323e11f6dfe368da81993a2ba608c37ce936598c38e37ac",
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP05/attempt_01/attempt/c1_export/capture_events.jsonl",
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP05/attempt_01/attempt/runtime/capture_configuration.json",
    ),
    7: (
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/c1_export/problem_7b66cbee59b39f104d51b062b5be10b21ac967d3fdb9f947abf642d88491a802",
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/c1_export/capture_events.jsonl",
        ROOT.parent / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/runtime/capture_configuration.json",
    ),
}


class ProductionIntegrationTest(unittest.TestCase):
    def test_real_runtime_scene_identity_fallback_is_hash_bound(self):
        """Container path differences use the saved runtime identity, not path existence."""
        problem, events, runtime_path = (
            Path("/home/robot/TAG_CH2_EXPERIMENT1_FIRST_BOOKSTORE_REAL_C1_PILOT_20261213/attempt_02/attempt/c1_export/problem_5b0099ccfddc4278ebda0e75c9c7619f5e6c863cfc8698aed5488324dff9eee1"),
            Path("/home/robot/TAG_CH2_EXPERIMENT1_FIRST_BOOKSTORE_REAL_C1_PILOT_20261213/attempt_02/attempt/c1_export/capture_events.jsonl"),
            Path("/home/robot/TAG_CH2_EXPERIMENT1_FIRST_BOOKSTORE_REAL_C1_PILOT_20261213/attempt_02/attempt/runtime/capture_configuration.json"),
        )
        if not all(path.exists() for path in (problem, events, runtime_path)):
            self.skipTest("real pilot evidence is external and unavailable")
        config = copy.deepcopy(load_config())
        config["scenes"]["bookstore"]["world_path"] = "/container-only/missing/bookstore.world"
        config["scenes"]["bookstore"]["benchmark_launch_path"] = "/container-only/missing/launch.sh"
        record = adapt_real_c1_problem(problem, events, runtime_path, "bookstore", config)
        self.assertEqual(record["scene_static_preflight"]["status"], "PASS")
        self.assertEqual(record["scene_static_preflight"]["evidence_scope"],
                         "REAL_RUNTIME_DEPLOYMENT_IDENTITY_FALLBACK")

    def test_real_historical_c1_m2_m5_m6_m7_adapter_and_strict_loader(self):
        config = load_config()
        records = []
        for expected_m, (problem, events, runtime) in HISTORICAL_CASES.items():
            self.assertTrue(problem.is_dir(), f"HISTORICAL_C1_RAW_EVIDENCE_UNAVAILABLE:{problem}")
            for path in (events, runtime):
                self.assertTrue(path.is_file(), f"HISTORICAL_C1_RAW_EVIDENCE_UNAVAILABLE:{path}")
            record = adapt_real_c1_problem(problem, events, runtime, "bookstore", config)
            self.assertEqual(record["candidate_count"], expected_m)
            self.assertEqual(record["c1_validation_origin"], "STRICT_C1_LOADER")
            self.assertEqual(record["relation_count"], expected_m ** 2)
            self.assertFalse(record["k8_configuration_match"])
            self.assertEqual(record["configured_planning_horizon"], 4)
            self.assertTrue(all(isinstance(c["candidate_id"], int) for c in record["candidates"]))
            self.assertTrue(all("frontier_size" in c for c in record["candidates"]))
            records.append(record)
        selected = select_problems(records, config)
        self.assertTrue(all(item["selection_status"] == "INVALID" for item in selected))
        self.assertTrue(all(item["selection_reason"] == "CONFIGURATION_MISMATCH" for item in selected))

    def test_real_c1_hash_and_missing_file_fail_closed(self):
        problem, events, runtime = HISTORICAL_CASES[5]
        with tempfile.TemporaryDirectory() as directory:
            copied = Path(directory) / problem.name
            shutil.copytree(problem, copied)
            raw = copied / "raw_costmap.bin"
            raw.chmod(0o644)
            data = bytearray(raw.read_bytes())
            data[0] = (data[0] + 1) % 255
            raw.write_bytes(bytes(data))
            with self.assertRaisesRegex(AdapterError, "STRICT_C1_LOADER_REJECTED"):
                adapt_real_c1_problem(copied, events, runtime, "bookstore")
        with tempfile.TemporaryDirectory() as directory:
            copied = Path(directory) / problem.name
            shutil.copytree(problem, copied)
            missing = copied / "candidate_pool.json"
            missing.chmod(0o644)
            copied.chmod(0o755)
            missing.unlink()
            with self.assertRaisesRegex(AdapterError, "HISTORICAL_C1_RAW_EVIDENCE_UNAVAILABLE"):
                adapt_real_c1_problem(copied, events, runtime, "bookstore")

    def test_production_entrypoints_and_cpp_parameter_chain_are_real_paths(self):
        config = load_config()
        review = production_entrypoint_review(config)
        self.assertEqual(review["status"], "PASS")
        launch = EXPORTER_LAUNCH.read_text(encoding="utf-8")
        exporter = (ROOT / "src/tag_ch2_ros_adapter/src/tag_ch2_fixed_problem_exporter.cpp").read_text(encoding="utf-8")
        self.assertIn("planning_horizon", launch)
        self.assertIn("capture_sampling_mode", launch)
        self.assertIn("horizon_ = positive(\"planning_horizon\",3)", exporter)
        self.assertIn("build_ros_frozen_decision_bundle", exporter)
        self.assertIn("capture_sampling_mode", exporter)
        self.assertEqual(C1_RUNNER.name, "run_c4_1_c1_real_capture.py")

    def test_experiment1_identity_fails_closed_without_trusted_deployment_probe(self):
        config = load_config()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = {}
            for name in ("explorer", "control", "exporter", "params", "benchmark"):
                path = root / name
                path.write_text("stub\n", encoding="utf-8")
                files[name] = path
            args = type("Args", (), {
                "scene": "bookstore",
                "explorer_executable": files["explorer"],
                "control_executable": files["control"],
                "exporter_binary": files["exporter"],
                "explorer_source_root": ROOT.parent,
                "explorer_params_file": files["params"],
                "benchmark_launch_script": files["benchmark"],
                "world_file": files["benchmark"],
                "deployment_probe": None,
                "expected_algorithm_git_sha": "0" * 40,
                "expected_image_id": "sha256:" + "a" * 64,
                "expected_actual_rmw": "rmw_fastrtps_cpp",
                "expected_explorer_binary_sha": "a" * 64,
                "expected_control_binary_sha": "b" * 64,
                "expected_exporter_binary_sha": "c" * 64,
                "expected_explorer_params_sha": "d" * 64,
                "run_id": 999001,
                "episode_id": "e1-test",
                "run_identity_registry": root / "registry.json",
            })()
            identity = runtime_identity_preflight(args, config)
            self.assertIn(identity["status"], {"FAIL", "NOT_VERIFIED"})
            self.assertFalse(identity["overall_configuration_match"])
            self.assertNotEqual(identity["deployment_validation"]["status"], "PASS")

    def test_experiment1_runner_forwards_k8_and_requires_real_preflight_inputs(self):
        config = load_config()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = {}
            for name in ("explorer", "control", "exporter", "params", "benchmark"):
                path = root / name
                path.write_text("stub\n", encoding="utf-8")
                files[name] = path
            args = type("Args", (), {
                "config": None,
                "explorer_executable": files["explorer"],
                "control_executable": files["control"],
                "exporter_binary": files["exporter"],
                "explorer_source_root": ROOT.parent,
                "explorer_params_file": files["params"],
                "benchmark_launch_script": files["benchmark"],
                "run_id": 999002,
                "episode_id": "e1-test-command",
            })()
            identity_path = root / "identity.json"
            identity_path.write_text(json.dumps({"status": "OFFLINE_CONTROLLED_MOCK",
                                                  "configuration_id": config["configuration_id"]}), encoding="utf-8")
            command = build_delegated_c1_command(args, identity_path, root / "attempt")
            self.assertIn("--experiment1-mode", command)
            self.assertIn("--configured-planning-horizon", command)
            self.assertEqual(command[command.index("--configured-planning-horizon") + 1], "8")
            self.assertIn("--experiment1-runtime-identity", command)
            blocked = subprocess.run([
                str(ROOT / "scripts/experiment1/run_experiment1_capture.sh"),
                "--scene", "bookstore", "--real-execution-authorized"],
                capture_output=True, text=True, check=False)
            self.assertEqual(blocked.returncode, 1)
            self.assertNotIn("REAL_EXECUTION_NOT_ENABLED_IN_THIS_TASK", blocked.stderr)


if __name__ == "__main__":
    unittest.main()
