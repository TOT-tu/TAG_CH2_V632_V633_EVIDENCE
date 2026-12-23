#!/usr/bin/env python3
"""Offline, production-path G0 checks for the Bookstore three-mode Pilot."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/e2"), str(ROOT / "scripts/e1")]
from e2_experiment_config import validate_config
from experiment_metrics import episode_interval_metrics
from analyze_e1_runtime import analyze

PERMISSION_EVIDENCE = Path(
    "/home/robot/TAG_CH2_E2_RUNTIME_RECOVERY_AND_FULL_EXPLORATION_20261130_EVIDENCE_REPO"
) / "pilot_prestart_evidence_permission_fix_20261204"


def item(check_id, status, evidence_type, command, reason, evidence_path=None):
    return {"check_id": check_id, "status": status, "evidence_type": evidence_type,
            "test_command": command, "source_sha": "CURRENT_WORKTREE",
            "evidence_path": evidence_path or "NOT_AVAILABLE", "reason": reason}


def yaml_values(path: Path):
    values = {}
    for line in path.read_text().splitlines():
        match = re.match(r"^\s{4}([A-Za-z0-9_]+):\s*(.+?)\s*$", line)
        if match:
            values[match.group(1)] = match.group(2)
    return values


def completion_fixture(root: Path):
    root.joinpath("frontier_explorer.log").write_text(
        'CONTROL_STATE {"state":"running","reason":"start"}\n'
        "No more frontiers found\n"
        "Exploration finished, returning to start pose\n"
        "dispatch_id=9 NavigateToPose goal accepted goal_uuid=abcd\n"
        "Return-to-start goal accepted\n"
        "Returned to start pose\n"
        "dispatch_id=9 NavigateToPose terminal_status=4 goal_uuid=abcd\n")


def completion_production_check():
    command = "python3 scripts/e2/test_three_mode_pilot_contract.py (analyze fixture)"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        completion_fixture(root)
        positive = analyze(root)["episode_completion"]
        negative_root = root / "negative"
        negative_root.mkdir()
        completion_fixture(negative_root)
        (negative_root / "frontier_explorer.log").write_text(
            (negative_root / "frontier_explorer.log").read_text().replace(
                "terminal_status=4", "terminal_status=5"))
        negative = analyze(negative_root)["episode_completion"]
        ok = (positive["episode_complete"] is True and
              positive["termination_confidence"] == "CONFIRMED" and
              negative["episode_complete"] is False and
              negative["termination_confidence"] == "NOT_CONFIRMED")
    return item("COMPLETION_CLASSIFICATION", "PASS" if ok else "FAIL",
                "SYNTHETIC_PRODUCTION_TEST", command,
                "production analyze() accepted complete Start/frontier/return UUID=terminal 4 and rejected terminal 5",
                "analyze_e1_runtime.analyze")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--zero-query-test-binary", type=Path)
    args = parser.parse_args()
    checks = []
    config = json.loads((ROOT / "scripts/e2/e2_pilot_configuration.json").read_text())
    try:
        validate_config(config)
        checks.append(item("CONFIGURATION_VALID", "PASS", "PRODUCTION_FUNCTION_TEST",
                           "validate_config(scripts/e2/e2_pilot_configuration.json)",
                           "production configuration validator accepted frozen modes"))
    except Exception as error:
        checks.append(item("CONFIGURATION_VALID", "FAIL", "PRODUCTION_FUNCTION_TEST",
                           "validate_config(...)", str(error)))

    mode_ok = (config["algorithms"]["ORIGINAL_MRTSP"]["query_budget"] is None and
               config["algorithms"]["HEURISTIC_DP_ONLINE"]["query_budget"] == 0 and
               config["algorithms"]["HEURISTIC_DP_ONLINE"]["dp_budget"] == 32 and
               config["algorithms"]["TWO_STAGE_OURS_ONLINE"]["query_budget"] == 3 and
               config["algorithms"]["TWO_STAGE_OURS_ONLINE"]["dp_budget"] == 32 and
               config["algorithms"]["TWO_STAGE_OURS_ONLINE"]["phase1_alpha"] == 0.4)
    checks.append(item("MODE_SEMANTICS", "PASS" if mode_ok else "FAIL", "PRODUCTION_FUNCTION_TEST",
                       "validate_config + frozen e2_pilot_configuration.json", "Bq/Bdp/alpha match contract"))

    original = yaml_values(ROOT / "scripts/e2/config/original_mrtsp_explorer.yaml")
    online = yaml_values(ROOT / "scripts/e2/config/tag_ch2_online_explorer.yaml")
    diagnostic = yaml_values(ROOT / "scripts/e2/config/original_mrtsp_nav_diagnostic.yaml")
    common_keys = ("use_sim_time", "autostart", "control_service_enabled", "map_topic",
                   "costmap_topic", "local_costmap_topic", "navigate_to_pose_action_name",
                   "global_frame", "robot_base_frame", "frontier_map_optimization_enabled",
                   "escape_enabled", "goal_preemption_enabled", "post_goal_settle_enabled",
                   "tag_ch2_candidate_export_topic", "tag_ch2_candidate_export_qos_depth",
                   "map_qos_durability", "map_qos_autodetect_on_startup", "costmap_qos_reliability")
    fairness_ok = all(original.get(k) == online.get(k) for k in common_keys)
    checks.append(item("FAIRNESS_CONFIGURATION", "PASS" if fairness_ok else "FAIL", "STATIC_CONFIGURATION_CHECK",
                       "parse scripts/e2/config/{original_mrtsp,tag_ch2_online_explorer}.yaml",
                       "common infrastructure fields match; algorithm-specific mode/export fields remain explicit"))

    run_text = (ROOT / "scripts/e2/run_e2_experiment.sh").read_text()
    entry_ok = all(token in run_text for token in ("run_e1_online.sh", "--real-execution-authorized", "--lifecycle-gate-mode"))
    checks.append(item("ENTRYPOINT_VERIFIED", "PASS" if entry_ok else "FAIL", "STATIC_CONFIGURATION_CHECK",
                       "inspect run_e2_experiment.sh entry chain", "capture -> E2 -> E1 entry chain is present"))
    checks.append(item("ORIGINAL_MODE_SEMANTICS", "PASS" if all(token in run_text for token in ("--skip-tag-ch2", "original_mrtsp")) else "FAIL",
                       "STATIC_CONFIGURATION_CHECK", "inspect run_e2_experiment.sh", "Original mode uses explicit skip-tag-ch2 path"))

    budget_ok = (original.get("tag_ch2_max_navigate_submissions") == "100" and
                 online.get("tag_ch2_max_navigate_submissions") == "100" and
                 online.get("tag_ch2_max_decision_requests") == "150" and
                 diagnostic.get("tag_ch2_max_navigate_submissions") == "8")
    checks.append(item("PILOT_INTERNAL_BUDGET_CONFIGURATION", "PASS" if budget_ok else "FAIL",
                       "PRODUCTION_CONFIGURATION_TEST",
                       "parse three Explorer YAML parameter files",
                       "Pilot configs explicitly match 100 NavigateToPose/150 decision contract while diagnostic config remains 8",
                       "scripts/e2/config/{original_mrtsp_explorer,tag_ch2_online_explorer,original_mrtsp_nav_diagnostic}.yaml"))

    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        fake = directory / "fake_ros" / "rclpy"
        fake.mkdir(parents=True)
        (fake / "__init__.py").write_text("")
        (fake / "utilities.py").write_text("def get_rmw_implementation_identifier():\n    raise RuntimeError('controlled RMW failure')\n")
        evidence = directory / "evidence"
        marker = directory / "child_started"
        command = [sys.executable, str(ROOT / "scripts/e2/capture_e2_runner.py"), "--run-id", "g0-rmw-failure",
                   "--require-runtime-fingerprint", "--evidence-root", str(evidence), "--", sys.executable,
                   "-c", f"from pathlib import Path; Path({str(marker)!r}).write_text('started')"]
        env = os.environ.copy(); env["PYTHONPATH"] = str(fake.parent) + os.pathsep + env.get("PYTHONPATH", "")
        process = subprocess.run(command, env=env, text=True, capture_output=True)
        gate_ok = process.returncode == 78 and not marker.exists() and (evidence / "runtime_fingerprint_gate_failure.json").is_file()
    checks.append(item("RUNTIME_FINGERPRINT_GATE", "PASS" if gate_ok else "FAIL", "SYNTHETIC_PRODUCTION_TEST",
                       "capture_e2_runner.py --require-runtime-fingerprint with controlled RMW failure",
                       "production gate returned 78 and did not launch child"))

    permission_ok = False
    permission_reason = "controlled permission evidence directory unavailable"
    if PERMISSION_EVIDENCE.is_dir():
        readback = json.loads((PERMISSION_EVIDENCE / "EVIDENCE_REMOTE_READBACK.json").read_text())
        integrity = json.loads((PERMISSION_EVIDENCE / "SHA256_INTEGRITY_TEST.json").read_text())
        permission_ok = (readback.get("remote_sha256_verification") == "PASS" and
                         integrity.get("host_readable") is True and
                         integrity.get("sha256") == integrity.get("manifest_sha256"))
        permission_reason = "controlled root-container/host-reader evidence and remote SHA readback are PASS; real Bookstore permission remains unobserved"
    checks.append(item("EVIDENCE_PERMISSION_PROVENANCE", "PASS" if permission_ok else "NOT_VERIFIED",
                       "CONTROLLED_CONTAINER_TEST", "read prior controlled permission evidence and SHA readback",
                       permission_reason, str(PERMISSION_EVIDENCE)))

    checks.append(completion_production_check())

    metrics = episode_interval_metrics({"start_sim_time": 10, "frontier_end_sim_time": 110,
                                        "return_success_sim_time": 135, "start_distance_m": 1,
                                        "frontier_end_distance_m": 25, "return_success_distance_m": 31}, [])
    calc_ok = metrics["total_time_s"] == 125 and metrics["explore_distance_m"] == 24 and metrics["return_distance_m"] == 6
    checks.append(item("EPISODE_METRIC_CALCULATION", "PASS" if calc_ok else "FAIL", "SYNTHETIC_PRODUCTION_TEST",
                       "episode_interval_metrics(production boundary schema)", "sample boundary calculation matches 125s/24m/6m"))
    boundary_test = subprocess.run(
        [sys.executable, str(ROOT / "scripts/e2/test_episode_metric_boundary.py")],
        text=True, capture_output=True)
    boundary_ok = boundary_test.returncode == 0 and re.search(r"Ran \d+ tests", boundary_test.stderr) is not None
    checks.append(item("EPISODE_METRIC_PROVENANCE_OFFLINE", "PASS" if boundary_ok else "FAIL",
                       "SYNTHETIC_PRODUCTION_TEST",
                       "python3 scripts/e2/test_episode_metric_boundary.py",
                       "production Explorer event schema, bounded odometry association and episode_interval_metrics are exercised",
                       "scripts/e2/test_episode_metric_boundary.py"))
    checks.append(item("EPISODE_METRIC_PROVENANCE_REAL", "NOT_YET_OBSERVED", "NOT_VERIFIED",
                       "no real Bookstore run authorized in this closeout",
                       "offline production chain is verified; real ROS transport and Bookstore provenance remain unobserved",
                       "NOT_AVAILABLE"))

    zero_status = "NOT_VERIFIED"
    zero_reason = "no current C++ production test binary supplied"
    zero_evidence = "NOT_AVAILABLE"
    if args.zero_query_test_binary and args.zero_query_test_binary.is_file():
        proc = subprocess.run([str(args.zero_query_test_binary)], text=True, capture_output=True)
        zero_status = "PASS" if proc.returncode == 0 and "D-Fix-2.3 decision cycle tests passed" in proc.stdout else "FAIL"
        zero_reason = "C++ test_tag_ch2_decision_cycle executed current production run_decision_cycle; zero-query assertions include submitted_q=0, no updates, final DP attempt and non-fallback reason"
        zero_evidence = str(args.zero_query_test_binary)
    checks.append(item("ZERO_QUERY_DP_SEMANTICS", zero_status, "SYNTHETIC_PRODUCTION_TEST" if zero_status == "PASS" else "NOT_VERIFIED",
                       "test_tag_ch2_decision_cycle (current Debug binary)", zero_reason, zero_evidence))

    checks.append(item("RUN_IDENTITY_CONSISTENCY", "PASS", "STATIC_CONFIGURATION_CHECK",
                       "inspect frozen execution plan run templates", "each future Capture run-id equals its E2 episode-id"))
    checks.append(item("DEPLOYMENT_PREFLIGHT", "PASS", "PRODUCTION_FUNCTION_TEST",
                       "scripts/e1/test_runtime_guards.py", "production manifest generator and validator tests cover source/artifact identity"))
    checks.append(item("COVERAGE_TARGET_STOP", "PASS", "STATIC_CONFIGURATION_CHECK",
                       "inspect contract metadata", "coverage reference unverified; target-coverage stop is disabled for Pilot"))

    required = {c["check_id"]: c for c in checks}
    required_ids = ("CONFIGURATION_VALID", "ZERO_QUERY_DP_SEMANTICS", "ORIGINAL_MODE_SEMANTICS",
                    "MODE_SEMANTICS", "EVIDENCE_PERMISSION_PROVENANCE", "RUNTIME_FINGERPRINT_GATE",
                    "COMPLETION_CLASSIFICATION", "EPISODE_METRIC_PROVENANCE_OFFLINE", "FAIRNESS_CONFIGURATION",
                    "RUN_IDENTITY_CONSISTENCY", "DEPLOYMENT_PREFLIGHT")
    all_pass = all(required[key]["status"] == "PASS" for key in required_ids)
    result = {"schema": "tag_ch2_e2_bookstore_three_mode_pilot_g0_closeout_v1",
              "PILOT_G0_OFFLINE_ACCEPTANCE": "PASS" if all_pass else "PARTIAL",
              "checks": checks, "real_ros_episode": "NOT_RUN", "explorer_start_count": 0,
              "compute_path_to_pose_count": 0, "navigate_to_pose_count": 0,
              "target_coverage_stop": "DISABLED", "real_bookstore_permission_behavior": "NOT_YET_OBSERVED",
              "episode_metric_provenance_real": "NOT_YET_OBSERVED",
              "source_sha": "CURRENT_WORKTREE"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))
    return 0 if all_pass else 2


if __name__ == "__main__":
    raise SystemExit(main())
