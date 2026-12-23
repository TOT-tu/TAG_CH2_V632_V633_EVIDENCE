#!/usr/bin/env python3
"""Independently consolidate and verify TAG_CH2-C4-1-C1 capture evidence."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any


EXPECTED_EDGES = {
    (0, 1), (0, 2), (0, 3),
    (1, 2), (1, 3),
    (2, 1), (2, 3),
    (3, 1), (3, 2),
}
TERMINAL_GOAL_STATES = {4, 5, 6}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run(command: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)


def file_inventory(root: Path, excluded: set[Path]) -> dict[str, str]:
    included_roots = [root / "attempt_01", root / "build_logs"]
    key_install_files = [
        root / "deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer",
        root / "deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_exploration_ctl",
        root / "deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_fixed_problem_exporter",
        root / "deployment_ws/install/tag_ch2_ros_adapter/share/tag_ch2_ros_adapter/launch/tag_ch2_fixed_problem_exporter.launch.py",
        root / "deployment_ws/install/tag_ch2_ros_adapter/share/tag_ch2_ros_adapter/scripts/validate_c1_problem.py",
    ]
    paths = [
        path for included in included_roots for path in included.rglob("*")
        if path.is_file()
    ] + key_install_files
    return {
        str(path.relative_to(root)): sha256(path)
        for path in sorted(set(paths))
        if path.is_file() and path not in excluded
    }


def validate_problem(problem: Path, validator: Path, event: dict[str, Any], revision: str) -> dict[str, Any]:
    completed = run([sys.executable, str(validator), str(problem)])
    require(completed.returncode == 0, f"strict loader rejected {problem.name}: {completed.stderr}")
    manifest = load_json(problem / "problem_manifest.json")
    report = load_json(problem / "validation_report.json")
    with (problem / "directed_relations.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    edges = {(int(row["source_node_id"]), int(row["target_node_id"])) for row in rows}
    require(manifest["schema_version"] == 1, "C1 schema is not 1")
    require(manifest["candidate_count"] == 3, "candidate_count is not 3")
    require(manifest["effective_horizon"] >= 3, "effective_horizon is below 3")
    require(len(rows) == 9 and edges == EXPECTED_EDGES, "directed relation coverage is not exact 9/9")
    require(report["status"] == "PASS", "validation_report is not PASS")
    require(event["problem_id"] == manifest["problem_id"], "capture event problem identity mismatch")
    require(event["frozen_roundtrip_verified"] is True, "frozen roundtrip not verified")
    require(event["source_revision"] == revision, "capture event revision mismatch")
    require(manifest["source_identity"]["source_revision"] == revision, "manifest revision mismatch")
    for name, expected in manifest["file_sha256"].items():
        require(sha256(problem / name) == expected, f"manifest SHA mismatch: {problem.name}/{name}")
    return {
        "problem_id": manifest["problem_id"],
        "directory": str(problem),
        "candidate_count": 3,
        "effective_horizon": manifest["effective_horizon"],
        "legal_relation_count": 9,
        "source_revision": revision,
        "frozen_roundtrip_verified": True,
        "occupancy_grid_sha256": manifest["file_sha256"]["occupancy_grid.bin"],
        "raw_costmap_sha256": manifest["file_sha256"]["raw_costmap.bin"],
        "strict_loader_stdout": completed.stdout.strip(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-root", type=Path, required=True)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--explorer-repository", type=Path, required=True)
    parser.add_argument("--validator", type=Path, required=True)
    parser.add_argument("--expected-algorithm-run-sha", required=True)
    parser.add_argument("--expected-explorer-sha", required=True)
    parser.add_argument("--expected-image-id", required=True)
    parser.add_argument("--history-inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--inventory-output", type=Path, required=True)
    parser.add_argument("--final-verification-output", type=Path, required=True)
    parser.add_argument("--delivery-file", action="append", default=[])
    args = parser.parse_args()

    root = args.capture_root.resolve()
    repository = args.repository.resolve()
    explorer_repository = args.explorer_repository.resolve()
    output = args.output.resolve()
    inventory_output = args.inventory_output.resolve()
    final_verification_output = args.final_verification_output.resolve()
    attempt = root / "attempt_01"
    summary = load_json(attempt / "runtime/real_execution_summary.json")
    events = [
        json.loads(line)
        for line in (attempt / "c1_export/capture_events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    require(len(events) == 3, "expected exactly three preserved C1 exports")
    event_by_problem = {event["problem_id"]: event for event in events}

    algorithm_head = run(["git", "rev-parse", "HEAD"], repository)
    explorer_head = run(["git", "rev-parse", "HEAD"], explorer_repository)
    require(algorithm_head.returncode == 0 and explorer_head.returncode == 0, "cannot read Git identities")
    require(args.expected_algorithm_run_sha == "50fbfe04a734dac6a4d7a970df5ec82eb227cb81", "unexpected capture runner commit")
    require(explorer_head.stdout.strip() == args.expected_explorer_sha, "Explorer source SHA changed")

    binary_hashes = {}
    for line in (root / "build_logs/deployment_binary_sha256.txt").read_text(encoding="utf-8").splitlines():
        value, path = line.split(maxsplit=1)
        binary_hashes[Path(path).name] = value
    require("frontier_explorer" in binary_hashes, "Explorer binary identity missing")
    require("tag_ch2_fixed_problem_exporter" in binary_hashes, "C1 exporter binary identity missing")

    inspect = load_json(root / "build_logs/attempt_01_container_inspect.json")
    require(len(inspect) == 1, "container inspect identity malformed")
    require(inspect[0]["Image"] == args.expected_image_id, "Docker image ID mismatch")
    require(not run(["docker", "inspect", "tag-ch2-c4-1-c1-a1"]).returncode == 0, "capture container still exists")

    problems = []
    for problem in sorted((attempt / "c1_export").glob("problem_*")):
        manifest = load_json(problem / "problem_manifest.json")
        problems.append(validate_problem(
            problem, args.validator, event_by_problem[manifest["problem_id"]], args.expected_explorer_sha
        ))
    require(len(problems) == 3, "not all exported problems are present")

    require(summary["status"] == "PASS", "capture runner did not pass")
    require(summary["target_m3_obtained"] is True, "runner did not obtain M3")
    require(summary["capture_termination_reason"] == "STRICT_M3_OBTAINED", "wrong termination reason")
    require(summary["stop_status"] == "PASS", "controlled Stop failed")
    require(summary["immediate_stop_confirmed"] is True, "immediate Stop not confirmed")
    require(summary["no_post_stop_goal_dispatch"] is True, "post-Stop goal dispatch observed")
    require(not summary["active_nonterminal_goals_after_stop"], "nonterminal goal remains after Stop")
    dispatch = summary["navigate_to_pose_dispatch_counts"]
    require(0 < dispatch["dispatch_requests"] <= 3, "Explorer dispatch count outside bound")
    require(0 < summary["navigate_to_pose_unique_server_goals"] <= 3, "server goal count outside bound")
    require(all(int(state) in TERMINAL_GOAL_STATES for state in summary["goal_states"].values()), "goal not terminal")
    require(summary["c1_exporter_action_submissions"] == 0, "C1 exporter submitted Action")
    require(summary["c3_formal_reference_query_submissions"] == 0, "C3 reference query submitted")

    cleanup = load_json(attempt / "runtime/process_cleanup.json")
    cleanup_by_name = {item["name"]: item["returncode"] for item in cleanup}
    require(cleanup_by_name.get("explorer") == 0, "Explorer did not exit cleanly")
    require(cleanup_by_name.get("c1_exporter") == 0, "C1 exporter did not exit cleanly")
    require("benchmark" in cleanup_by_name, "benchmark cleanup missing")

    historical = load_json(args.history_inventory)
    history_checks = {}
    for name, expected in historical["files"].items():
        path = Path(name)
        require(path.is_file(), f"historical evidence missing: {path}")
        actual = sha256(path)
        history_checks[name] = actual
        require(actual == expected, f"historical evidence changed: {path}")

    runner = repository / "scripts/c3/run_c4_1_c1_real_capture.py"
    checker = repository / "scripts/c3/check_c4_1_c1_capture.py"
    require(sha256(runner) == "efa7f2b82efd76c98fc4a7ed34dae6c8433d7c954bce5ddcf9389f8a7fb95c97", "runner changed after capture")
    for path in [runner, checker]:
        tracked = run(["git", "ls-files", "--error-unmatch", str(path.relative_to(repository))], repository)
        require(tracked.returncode == 0, f"runtime dependency not tracked: {path}")
    delivery = []
    for name in args.delivery_file:
        path = repository / name
        require(path.is_file(), f"delivery file missing: {name}")
        ignored = run(["git", "check-ignore", "-q", name], repository)
        require(ignored.returncode != 0, f"delivery file ignored: {name}")
        cached = run(["git", "ls-files", "--cached", "--error-unmatch", name], repository)
        require(cached.returncode == 0, f"delivery file not staged/tracked: {name}")
        delivery.append({"path": name, "sha256": sha256(path)})

    inventory = file_inventory(root, {output, inventory_output, final_verification_output})
    inventory_document = {
        "task_id": "TAG_CH2-C4-1-C1",
        "classification": "CAPTURE_EVIDENCE_SHA256_INVENTORY",
        "files": inventory,
    }
    inventory_output.write_text(
        json.dumps(inventory_document, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    tests = {
        "C1-T1": "PASS", "C1-T2": "PASS", "C1-T3": "PASS", "C1-T4": "PASS",
        "C1-T5": "PASS", "C1-T6": "PASS", "C1-T7": "PASS", "C1-T8": "PASS",
    }
    selected_problem = next(
        problem for problem in problems if problem["problem_id"] == events[0]["problem_id"]
    )
    result = {
        "task_id": "TAG_CH2-C4-1-C1",
        "status": "PASS",
        "target_status": "C4_1_C1_REAL_M3_PROBLEM_READY",
        "evidence_type": "REAL_ROS_VERIFIED",
        "tests": tests,
        "capture_runner_commit": args.expected_algorithm_run_sha,
        "capture_runner_sha256": sha256(runner),
        "checker_sha256": sha256(checker),
        "algorithm_head_at_verification": algorithm_head.stdout.strip(),
        "explorer_head": explorer_head.stdout.strip(),
        "docker_image_id": inspect[0]["Image"],
        "ros_distribution": "jazzy",
        "ros_domain_id": "191",
        "episodes": 1,
        "run_id": summary["run_id"],
        "selected_problem": selected_problem,
        "all_problems": problems,
        "action_evidence": {
            "explorer_dispatches": dispatch,
            "unique_server_goals": summary["navigate_to_pose_unique_server_goals"],
            "goal_states": summary["goal_states"],
            "c1_exporter_action_submissions": 0,
            "c3_reference_query_submissions": 0,
        },
        "controlled_stop": "PASS",
        "source_map_association": "NOT_VERIFIED",
        "reference_cost_matrix": "NOT_GENERATED",
        "binary_sha256": binary_hashes,
        "historical_evidence_unchanged": True,
        "historical_evidence_files_checked": len(history_checks),
        "runtime_dependency_git_coverage": "PASS",
        "delivery_files": delivery,
        "capture_inventory_file_count": len(inventory),
        "capture_inventory_path": str(inventory_output),
        "capture_inventory_sha256": sha256(inventory_output),
    }
    rendered = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
    args.output.write_text(rendered, encoding="utf-8")
    final_verification_output.write_text(rendered, encoding="utf-8")
    print(json.dumps({
        "status": result["status"],
        "selected_problem_id": selected_problem["problem_id"],
        "tests": tests,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"C4_1_C1_CHECK_FAILED: {error}", file=sys.stderr)
        raise SystemExit(1)
