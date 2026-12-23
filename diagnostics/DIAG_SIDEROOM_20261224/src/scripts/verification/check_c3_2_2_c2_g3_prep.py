#!/usr/bin/env python3
"""Verify G3 preparation evidence without starting ROS or an Action."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

IMAGE = "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59"
PROBE = "b18d5f54275b32b258b2fe7bbad9c5f1f24bbb4ecf1d3f2dfe7688ec54df2700"


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def load(path: Path):
    require(path.is_file() and not path.is_symlink(), f"missing or unsafe: {path}")
    with path.open() as stream:
        return json.load(stream)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--repository", type=Path, required=True)
    args = parser.parse_args()
    root = args.evidence.resolve()
    require(root.is_dir() and not root.is_symlink(), "unsafe evidence root")
    deployment = load(root / "deployment_identity.json")
    inspect = load(root / "container_inspect.json")[0]
    result = load(root / "run/preflight_result.json")
    source = load(root / "run/source_identity.json")
    require(deployment["docker_image_id"] == deployment["container_image_id"] == inspect["Image"] == IMAGE,
            "P4 Docker identity mismatch")
    require(deployment["network_mode"] == inspect["HostConfig"]["NetworkMode"] == "none" and
            deployment["container_exit_code"] == 0, "P4 container isolation/exit mismatch")
    require(deployment["probe_sha256"] == result["probe_sha256"] == PROBE, "P4 probe identity mismatch")
    require(deployment["algorithm_git_sha"] == source["algorithm"]["head"] and
            deployment["frontier_git_sha"] == source["frontier"]["head"] and
            source["g2_probe_source_sha"] == "e9364aa61663fdf27c3d31c8ae003c07daaae05c",
            "P4 source identity mismatch")
    require((root / "container_cleanup_status.txt").read_text().strip() == "PASS",
            "P10 Docker cleanup unconfirmed")
    require(result["status"] == "PASS" and result["mode"] == "PREPARE_ONLY", "P10 mode/status invalid")
    require(result["h0_preflight"] == "PASS" and result["cleanup"]["status"] == "PASS",
            "P10 H0 or cleanup failed")
    require(result["batch_created"] is False and result["coordinator_run_called"] is False and
            result["real_action_submitted"] is False and result["real_ros_verified"] is False and
            result["l3_granted"] is False, "P10 prohibited execution evidence")
    require(not list(root.glob("**/controlled_query_audit.json")) and
            not list(root.glob("**/batch_ledger.jsonl")) and
            not list(root.glob("**/attempt_manifest.json")), "P10 Action/batch evidence exists")
    context_value = result["context_directory"]
    require(context_value.startswith("/g3/"), "P10 unsafe context path")
    context = root / context_value[len("/g3/"):]
    sys.path.insert(0, str(args.repository / "scripts/c2"))
    import reference_context
    context_report = reference_context.validate_context(context, args.problem, controlled=True)
    require(context_report["status"] == "PASS", "P10 strict Context validation failed")
    logs = {"P1_P6": (root / "p1_p6.log").read_text(),
            "P5_RUNNER": (root / "p5_runner_regression.log").read_text(),
            "P7_P8": (root / "p7_p8.log").read_text(),
            "P9": (root / "p9.log").read_text()}
    for index in range(1, 7):
        require(f"PASS P{index}_" in logs["P1_P6"], f"P{index} log evidence missing")
    require("PASS T5_single_relation_limit" in logs["P7_P8"] and
            "PASS T6_two_relation_limit_and_failure_priority" in logs["P7_P8"],
            "P7/P8 evidence missing")
    require("PASS T3_probe_implementation_mismatch_pre_dispatch" in logs["P5_RUNNER"] and
            "PASS T1_outer_timeout_bounded_cleanup" in logs["P5_RUNNER"],
            "P5 runner regression evidence missing")
    require("PASS T8_valid_prepared_execution_proof" in logs["P9"] and
            "PASS G1-T7 four_file_publish_and_recovery_required" in logs["P9"],
            "P9 proof/attempt evidence missing")
    tests = {f"P{index}": "PASS" for index in range(1, 11)}
    output = {"task_id": "TAG_CH2-C3-2-2-C2-G3-PREP",
              "status": "G3_PREPARED_WAITING_ACTION_AUTHORIZATION",
              "tests": tests, "evidence_types": {"P1-P9": "SYNTHETIC_TEST",
                                                   "P10": "REAL_ZERO_ACTION_PREFLIGHT"},
              "docker_image_id": IMAGE, "probe_sha256": PROBE,
              "reference_context_id": result["reference_context_id"],
              "planner_implementation_identity": result["planner_implementation_identity"],
              "h0_preflight": "PASS", "cleanup": "PASS", "docker_cleanup": "PASS",
              "real_action_submitted": False, "real_ros_verified": False, "l3_granted": False,
              "evidence_directory": str(root),
              "entry_sha256": sha(args.repository / "scripts/c3/c3_g3_single_real_action.py"),
              "launcher_sha256": sha(args.repository / "scripts/c3/run_c3_2_2_c2_g3.sh"),
              "validator_sha256": sha(Path(__file__).resolve())}
    (root / "g3_prep_test_result.json").write_text(json.dumps(output, indent=2, sort_keys=True) + "\n")
    print(json.dumps(output, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
