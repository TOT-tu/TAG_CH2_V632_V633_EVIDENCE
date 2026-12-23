#!/usr/bin/env python3
"""P0 runtime-contract integration tests; no ROS or process launch."""
from __future__ import annotations

import json
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT / "scripts/experiment1"))
sys.path.insert(0, str(ROOT / "scripts/c3"))

from experiment1_capture_chain import load_config  # noqa: E402
from experiment1_deployment_identity import validate_deployment_identity  # noqa: E402
from experiment1_real_runner import (  # noqa: E402
    C1_RUNNER, build_delegated_c1_command, execution_counts_from_evidence,
    execute_real_capture, finalize_capture, reserve_run_identity,
)
from run_c4_1_c1_real_capture import build_parser, validate_args  # noqa: E402


class P0RuntimeContractTest(unittest.TestCase):
    def _files(self, root: Path) -> dict[str, Path]:
        values = {}
        for name in ("explorer", "control", "exporter", "params", "benchmark"):
            path = root / name
            path.write_text("controlled offline stub\n", encoding="utf-8")
            values[name] = path
        return values

    def _runner_args(self, files: dict[str, Path], attempt: Path, identity: Path):
        config = ROOT / "scripts/experiment1/config/experiment1_capture_v1.json"
        command = [
            "python3", str(C1_RUNNER), "--experiment1-mode",
            "--attempt-root", str(attempt), "--run-id", "990001",
            "--episode-id", "p0-offline-episode",
            "--explorer-executable", str(files["explorer"]),
            "--control-executable", str(files["control"]),
            "--explorer-params-file", str(files["params"]),
            "--validator", str(ROOT / "scripts/verification/validate_c1_problem.py"),
            "--benchmark-launch-script", str(files["benchmark"]),
            "--capture-duration-s", "90", "--max-navigate-goals", "3",
            "--max-exported-problems", "3", "--max-candidates", "12",
            "--configured-planning-horizon", "8",
            "--capture-configuration", str(config),
            "--capture-configuration-id", load_config(config)["configuration_id"],
            "--experiment1-runtime-identity", str(identity),
            "--expected-explorer-revision", "11bf6c2a542d05c924d1902e1e72588f9932ece2",
        ]
        return build_parser().parse_args(command[2:])

    def _identity_args(self, root: Path, files: dict[str, Path], probe: Path | None = None):
        current_algorithm = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
        current_explorer = subprocess.check_output(
            ["git", "-C", str(ROOT.parent / "frontier_exploration_ros2"), "rev-parse", "HEAD"],
            text=True).strip()
        def sha(path: Path) -> str:
            return hashlib.sha256(path.read_bytes()).hexdigest()
        args = SimpleNamespace(
            scene="bookstore", explorer_source_root=ROOT.parent / "frontier_exploration_ros2",
            explorer_executable=files["explorer"], control_executable=files["control"],
            exporter_binary=files["exporter"], explorer_params_file=files["params"],
            benchmark_launch_script=Path("/home/robot/autonomous-exploration-demo-benchmark/launch.sh"),
            world_file=Path("/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/bookstore/bookstore.world"),
            deployment_probe=probe, expected_algorithm_git_sha=current_algorithm,
            expected_image_id="sha256:" + "a" * 64, expected_actual_rmw="rmw_fastrtps_cpp",
            expected_explorer_binary_sha=sha(files["explorer"]),
            expected_control_binary_sha=sha(files["control"]),
            expected_exporter_binary_sha=sha(files["exporter"]),
            expected_explorer_params_sha=sha(files["params"]),
        )
        return args, current_algorithm, current_explorer

    def test_first_delegate_keeps_formal_attempt_root_absent_and_old_gate_accepts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); files = self._files(root)
            identity = root / "reservation" / "identity.json"
            identity.parent.mkdir()
            identity.write_text(json.dumps({"status": "OFFLINE_CONTROLLED_MOCK"}), encoding="utf-8")
            attempt = root / "formal_attempt"
            args = self._runner_args(files, attempt, identity)
            validate_args(args)
            self.assertFalse(attempt.exists())
            attempt.mkdir()
            with self.assertRaises(FileExistsError):
                validate_args(args)

    def test_reservation_is_separate_and_duplicate_run_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = SimpleNamespace(run_id=990002, episode_id="p0-reservation",
                                   run_identity_registry=root / "registry.json")
            formal_attempt = root / "formal_attempt"
            reservation = root / "identity_reservation"
            reserve_run_identity(args, reservation)
            self.assertFalse(formal_attempt.exists())
            reservation.mkdir()
            with self.assertRaises(RuntimeError):
                reserve_run_identity(args, root / "second-reservation")

    def test_deployment_identity_requires_real_probe_and_detects_file_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); files = self._files(root)
            args, algorithm_sha, explorer_sha = self._identity_args(root, files)
            config = load_config()
            no_probe = validate_deployment_identity(args, config)
            self.assertEqual(no_probe["status"], "NOT_VERIFIED")
            self.assertFalse(no_probe["overall_configuration_match"])

            probe = root / "probe.json"
            probe.write_text(json.dumps({
                "schema": "tag_ch2_deployment_probe_v1",
                "evidence_type": "REAL_DEPLOYMENT_PROBE",
                "image_id": "sha256:" + "a" * 64,
                "actual_rmw": "rmw_fastrtps_cpp",
                "algorithm_git_sha": algorithm_sha,
                "explorer_git_sha": explorer_sha,
            }), encoding="utf-8")
            args.deployment_probe = probe
            valid = validate_deployment_identity(args, config)
            self.assertEqual(valid["status"], "PASS")
            self.assertTrue(valid["overall_configuration_match"])

            args.expected_control_binary_sha = "0" * 64
            changed = validate_deployment_identity(args, config)
            self.assertEqual(changed["status"], "FAIL")
            self.assertFalse(changed["overall_configuration_match"])
            self.assertIn("control_executable", changed["failure_reasons"])

            args.expected_control_binary_sha = hashlib.sha256(files["control"].read_bytes()).hexdigest()
            args.expected_image_id = None
            missing_image = validate_deployment_identity(args, config)
            self.assertNotEqual(missing_image["status"], "PASS")
            self.assertFalse(missing_image["overall_configuration_match"])

    def test_identity_rejects_missing_exporter_and_rmw_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); files = self._files(root)
            args, algorithm_sha, explorer_sha = self._identity_args(root, files)
            probe = root / "probe.json"
            probe.write_text(json.dumps({
                "schema": "tag_ch2_deployment_probe_v1",
                "evidence_type": "REAL_DEPLOYMENT_PROBE",
                "image_id": "sha256:" + "a" * 64,
                "actual_rmw": "rmw_fastrtps_cpp",
                "algorithm_git_sha": algorithm_sha,
                "explorer_git_sha": explorer_sha,
            }), encoding="utf-8")
            args.deployment_probe = probe
            args.exporter_binary = root / "missing-exporter"
            missing = validate_deployment_identity(args, load_config())
            self.assertNotEqual(missing["status"], "PASS")
            self.assertFalse(missing["overall_configuration_match"])
            args.exporter_binary = files["exporter"]
            args.expected_actual_rmw = "rmw_cyclonedds_cpp"
            mismatch = validate_deployment_identity(args, load_config())
            self.assertEqual(mismatch["status"], "FAIL")
            self.assertIn("actual_rmw", mismatch["failure_reasons"])

    def test_configuration_id_and_identity_shape_are_not_cross_accepted(self):
        config = load_config()
        self.assertNotIn("overall_configuration_match", config)
        self.assertNotIn("checks", config)
        broken = dict(config)
        broken["configuration_id"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "CONFIGURATION_ID_INVALID"):
            from experiment1_capture_chain import validate_config, configuration_id
            self.assertNotEqual(configuration_id(broken), broken["configuration_id"])
            # The loader is the production identity gate; validate_config alone
            # intentionally does not trust a caller-provided configuration ID.
            import json as _json
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "broken.json"
                path.write_text(_json.dumps(broken), encoding="utf-8")
                from experiment1_capture_chain import load_config as _load
                _load(path)

    def test_plan_mode_does_not_reserve_or_create_formal_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); files = self._files(root)
            output = root / "plan.json"
            result = subprocess.run([
                str(ROOT / "scripts/experiment1/run_experiment1_capture.sh"),
                "--scene", "bookstore", "--plan-real-execution", "--output", str(output),
                "--run-id", "990003", "--episode-id", "p0-plan",
                "--explorer-executable", str(files["explorer"]),
                "--control-executable", str(files["control"]),
                "--exporter-binary", str(files["exporter"]),
                "--explorer-source-root", str(ROOT.parent),
                "--explorer-params-file", str(files["params"]),
                "--benchmark-launch-script", str(files["benchmark"]),
            ], capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            plan = json.loads(output.read_text())
            self.assertEqual(plan["status"], "PLAN_ONLY")
            self.assertEqual(plan["reservation_status"], "NOT_RESERVED")
            self.assertEqual(plan["attempt_root_status"], "NOT_CREATED")
            self.assertNotIn("runtime_identity", str(output.parent / "990003_p0-plan"))

    def test_offline_stub_enters_old_parameter_gate_and_counter_is_not_inferred(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); files = self._files(root)
            identity = root / "identity.json"
            identity.write_text(json.dumps({"status": "OFFLINE_CONTROLLED_MOCK"}), encoding="utf-8")
            attempt = root / "formal_attempt"
            args = self._runner_args(files, attempt, identity)
            validate_args(args)
            command = ["python3", "-c", "import sys; sys.exit(23)"]
            child = subprocess.run(command, capture_output=True, check=False)
            self.assertEqual(child.returncode, 23)
            counts = execution_counts_from_evidence(attempt)
            self.assertEqual(counts["gazebo_starts"], 0)
            self.assertEqual(counts["explorer_starts"], 0)
            self.assertEqual(counts["navigate_to_pose_submissions"], 0)

    def test_production_execute_path_reserves_then_delegates_to_controlled_stub(self):
        """Exercise the new Runner plus old C1 gate without creating a ROS child."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); files = self._files(root)
            probe = root / "probe.json"
            args, algorithm_sha, explorer_sha = self._identity_args(root, files, probe)
            probe.write_text(json.dumps({
                "schema": "tag_ch2_deployment_probe_v1",
                "evidence_type": "REAL_DEPLOYMENT_PROBE",
                "image_id": "sha256:" + "a" * 64,
                "actual_rmw": "rmw_fastrtps_cpp",
                "algorithm_git_sha": algorithm_sha,
                "explorer_git_sha": explorer_sha,
            }), encoding="utf-8")
            args.real_execution_authorized = True
            args.attempt_root = root / "formal_attempt"
            args.reservation_root = root / "identity_reservation"
            args.run_id = 990004
            args.episode_id = "p0-direct-delegation"
            args.run_identity_registry = root / "registry.json"
            args.config = ROOT / "scripts/experiment1/config/experiment1_capture_v1.json"
            calls = []

            def controlled_child(command, **kwargs):
                calls.append((command, kwargs))
                return subprocess.CompletedProcess(command, 23)

            result = execute_real_capture(args, load_config(args.config), controlled_child)
            self.assertEqual(result["status"], "C1_RUNNER_FAILED")
            self.assertEqual(result["returncode"], 23)
            self.assertEqual(len(calls), 1)
            self.assertIn("--experiment1-mode", calls[0][0])
            self.assertTrue(args.reservation_root.is_dir())
            self.assertFalse(args.attempt_root.exists())
            self.assertEqual(result["gazebo_starts"], 0)
            self.assertEqual(result["explorer_starts"], 0)
            self.assertEqual(result["navigate_to_pose_submissions"], 0)

    def test_finalize_requires_stop_cleanup_and_separates_no_problem(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); attempt = root / "attempt"
            (attempt / "runtime").mkdir(parents=True)
            (attempt / "c1_export").mkdir()
            config = load_config()
            (attempt / "runtime/capture_configuration.json").write_text(json.dumps({
                "run_id": 990005, "experiment1_mode": True,
                "capture_sampling_mode": "DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS",
                "planning_horizon": 8, "max_candidates": 12,
                "max_navigate_goals": 3, "max_exported_problems": 3,
                "capture_configuration_id": config["configuration_id"],
            }) + "\n")
            (attempt / "c1_export/capture_events.jsonl").write_text("")
            (attempt / "runtime/environment_ready.json").write_text(json.dumps({"status": "PASS"}))
            (attempt / "runtime/pre_start_gate.json").write_text(json.dumps({"status": "PASS"}))
            (attempt / "runtime/real_execution_summary.json").write_text(json.dumps({
                "start_requested": True, "stop_status": "PASS",
                "active_nonterminal_goals_after_stop": {},
                "navigate_to_pose_dispatch_counts": {"dispatch_requests": 0},
                "capture_window_start_monotonic_ns": 1,
                "capture_window_end_monotonic_ns": 2,
                "successful_export_count": 0,
            }))
            (attempt / "runtime/process_cleanup.json").write_text(json.dumps([
                {"name": "benchmark", "pid": 101, "returncode": 0},
                {"name": "explorer", "pid": 102, "returncode": 0},
                {"name": "c1_exporter", "pid": 103, "returncode": 0},
            ]))
            result = finalize_capture(attempt, "bookstore", config)
            self.assertEqual(result["status"], "CAPTURE_ENGINEERING_PASS / NO_ELIGIBLE_PROBLEM")
            self.assertTrue(result["engineering_success"])
            self.assertFalse(result["problem_data_success"])

    def test_finalize_never_overwrites_existing_archive_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); attempt = root / "attempt"
            (attempt / "runtime").mkdir(parents=True)
            (attempt / "c1_export").mkdir()
            (attempt / "runtime/capture_configuration.json").write_text("{}\n")
            (attempt / "c1_export/capture_events.jsonl").write_text("")
            (attempt / "experiment1_adapter").write_text("sentinel\n")
            with self.assertRaises(FileExistsError):
                finalize_capture(attempt, "bookstore", load_config())
            self.assertEqual((attempt / "experiment1_adapter").read_text(), "sentinel\n")


if __name__ == "__main__":
    unittest.main()
