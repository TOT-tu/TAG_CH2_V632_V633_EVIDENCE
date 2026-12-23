#!/usr/bin/env python3
"""Bounded real-bookstore capture of one strict C1 M=3 fixed problem.

This entry point owns the processes it starts, performs the ROS readiness and
identity gates before the single exploration Start, observes NavigateToPose
dispatches, and always requests an immediate Stop before process cleanup.  It
does not create any ComputePathToPose client or C3 reference-query process.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiment1"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "c4"))


EXPECTED_M3_EDGES = {
    (0, 1), (0, 2), (0, 3),
    (1, 2), (1, 3),
    (2, 1), (2, 3),
    (3, 1), (3, 2),
}
TERMINAL_GOAL_STATES = {4, 5, 6}
ACTIVE_LIFECYCLE_STATE = 3


class PrestartRecoveryComplete(Exception):
    """Internal bounded exit after the environment-only readiness gate."""


def simplified_candidate_count_eligible(candidate_count: int) -> bool:
    return 2 <= candidate_count <= 4


def capture_window_is_valid(freeze_elapsed: Any, export_elapsed: Any,
                            limit_s: float = 90.0) -> bool:
    return (isinstance(freeze_elapsed, (int, float)) and
            isinstance(export_elapsed, (int, float)) and
            0 <= freeze_elapsed <= export_elapsed <= limit_s)


def owned_process_alive(entry: tuple[str, subprocess.Popen[Any], Any]) -> bool:
    """Read liveness from the process in the runner's owned tuple."""
    return entry[1].poll() is None


def update_clock_state(state: dict[str, Any], clock_ns: int, steady_ns: int) -> None:
    """Update monotonic ROS-clock evidence from one real /clock callback."""
    previous = state.get("clock_previous_ns")
    state["clock_previous_ns"] = clock_ns
    if previous is None:
        state["clock_last_advance_steady_ns"] = None
    elif clock_ns > previous:
        state["clock_last_advance_steady_ns"] = steady_ns
    elif clock_ns < previous:
        state["clock_last_advance_steady_ns"] = None


def clock_is_fresh(last_advance_steady_ns: int | None,
                   now_steady_ns: int, valid_for_s: float = 2.0) -> bool:
    return (last_advance_steady_ns is not None and
            0 <= (now_steady_ns - last_advance_steady_ns) <= int(valid_for_s * 1e9))


def navigation_readiness_failures(observation: dict[str, Any]) -> list[str]:
    """Return every production pre-Start readiness condition that is not met."""
    failures: list[str] = []
    for field in ("slam_state", "planner_state", "controller_state", "bt_navigator_state"):
        if observation.get(field) != ACTIVE_LIFECYCLE_STATE:
            failures.append(field.upper() + "_NOT_ACTIVE")
    for field in (
        "occupancy_message_count", "raw_costmap_message_count",
        "global_costmap_message_count", "local_costmap_message_count",
    ):
        if int(observation.get(field, 0)) <= 0:
            failures.append(field.upper() + "_ZERO")
    if observation.get("navigate_to_pose_server_ready") is not True:
        failures.append("NAVIGATE_TO_POSE_SERVER_NOT_READY")
    if observation.get("clock_advancing") is not True:
        failures.append("CLOCK_NOT_ADVANCING")
    for field in (
        "map_to_odom_transform_status", "odom_to_base_footprint_transform_status",
        "map_to_base_footprint_transform_status",
    ):
        if observation.get(field) != "AVAILABLE":
            failures.append(field.upper() + "_UNAVAILABLE")
    if observation.get("benchmark_process_alive") is not True:
        failures.append("BENCHMARK_PROCESS_NOT_ALIVE")
    return failures


def clock_progresses(observations: list[dict[str, Any]], *, valid_for_s: float = 2.0) -> bool:
    """Require recent adjacent ROS-clock progress, not merely unequal endpoints."""
    if len(observations) < 2:
        return False
    recent = observations[-1]
    if recent.get("clock_first_ns") is None or recent.get("clock_last_ns") is None:
        return False
    if recent.get("clock_last_ns", 0) <= recent.get("clock_first_ns", 0):
        return False
    steady = [x for x in observations if x.get("relative_steady_time_ms") is not None]
    if not steady:
        return False
    cutoff = steady[-1]["relative_steady_time_ms"] - valid_for_s * 1000.0
    window = [x for x in observations if x.get("relative_steady_time_ms", -1) >= cutoff]
    return any(
        x.get("clock_last_ns") is not None and y.get("clock_last_ns") is not None
        and y["clock_last_ns"] > x["clock_last_ns"]
        for x, y in zip(window, window[1:])
    )


def laser_scan_sample_evidence(message: Any, received_ns: int) -> dict[str, Any]:
    """Summarize one LaserScan without retaining the unbounded range array.

    A scan is usable for the readiness gate only when it contains at least one
    finite sample inside the message's declared sensor interval.  The bounded
    counters make a failed real gate diagnosable without changing that
    fail-closed rule or persisting the full sensor stream.
    """
    import math

    ranges = list(getattr(message, "ranges", ()))
    range_min = float(getattr(message, "range_min", float("nan")))
    range_max = float(getattr(message, "range_max", float("nan")))
    finite_count = sum(1 for value in ranges if math.isfinite(float(value)))
    in_range_count = sum(
        1 for value in ranges
        if math.isfinite(float(value)) and range_min <= float(value) <= range_max
    )
    finite_values = [float(value) for value in ranges if math.isfinite(float(value))]
    stamp = getattr(getattr(message, "header", None), "stamp", None)
    stamp_sec = int(getattr(stamp, "sec", 0)) if stamp is not None else 0
    stamp_nanosec = int(getattr(stamp, "nanosec", 0)) if stamp is not None else 0
    return {
        "valid": bool(in_range_count > 0),
        "received_ns": int(received_ns),
        "frame_id": str(getattr(getattr(message, "header", None), "frame_id", "")),
        "stamp_sec": stamp_sec,
        "stamp_nanosec": stamp_nanosec,
        "range_count": len(ranges),
        "finite_count": finite_count,
        "in_range_count": in_range_count,
        "nonfinite_count": len(ranges) - finite_count,
        "range_min": range_min,
        "range_max": range_max,
        "finite_min": min(finite_values) if finite_values else None,
        "finite_max": max(finite_values) if finite_values else None,
    }


def parse_control_response(text: str) -> dict[str, Any]:
    """Parse the stable frontier_exploration_ctl response used by the real gate."""
    match = re.search(
        r"\[state=([a-z_]+),\s*accepted=(true|false),\s*scheduled=(true|false)\]",
        text,
        flags=re.IGNORECASE,
    )
    if match is None:
        return {"parsed": False, "state": None, "accepted": None, "scheduled": None}
    return {
        "parsed": True,
        "state": match.group(1).upper(),
        "accepted": match.group(2).lower() == "true",
        "scheduled": match.group(3).lower() == "true",
    }


def explorer_running_confirmed(response: dict[str, Any]) -> bool:
    return bool(
        response.get("parsed")
        and response.get("accepted") is True
        and response.get("scheduled") is False
        and response.get("state") == "RUNNING"
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def atomic_json(path: Path, value: Any) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def parse_dispatch_log(text: str) -> dict[str, int]:
    return {
        "dispatch_requests": len(re.findall(r"Sending (?:frontier|return-to-start) goal", text)),
        "accepted_callbacks": text.count("Frontier goal accepted"),
        "rejected_callbacks": text.count("Frontier goal was rejected"),
        "cancel_requests": len(re.findall(r"[Cc]ancel(?:ing|lation| request)", text)),
    }


def distinct_eligible_problem_records(records: list[dict[str, Any]],
                                      required_count: int = 2) -> list[dict[str, Any]]:
    """Return the first strict records from distinct Candidate Batches."""
    selected: list[dict[str, Any]] = []
    batches: set[str] = set()
    for record in records:
        if record.get("is_strict_target") is not True:
            continue
        batch = record.get("candidate_batch_id")
        if not isinstance(batch, str) or not batch or batch in batches:
            continue
        batches.add(batch)
        selected.append(record)
        if len(selected) >= required_count:
            break
    return selected


def experiment1_capture_stop_reason(*, eligible_count: int, elapsed_s: float,
                                    exported_count: int, navigate_count: int,
                                    capture_limit_s: float = 90.0,
                                    export_limit: int = 3,
                                    navigate_limit: int = 3) -> str | None:
    """Apply the frozen bounded C1 stop protocol in precedence order."""
    if eligible_count >= 2:
        return "TWO_DISTINCT_ELIGIBLE_PROBLEMS"
    if elapsed_s >= capture_limit_s:
        return "CAPTURE_DEADLINE_REACHED"
    if exported_count >= export_limit:
        return "C1_EXPORT_LIMIT_REACHED"
    if navigate_count >= navigate_limit:
        return "NAVIGATE_GOAL_LIMIT_REACHED"
    return None


def benchmark_launch_command(benchmark_launch_script: Path, scene: str = "bookstore",
                             start_pose: dict[str, Any] | None = None) -> list[str]:
    """Build the scene command; S1 passes its frozen pose explicitly."""
    if scene not in {"bookstore", "corridor"}:
        raise ValueError("UNKNOWN_SCENE")
    command = ["bash", str(benchmark_launch_script), scene]
    if start_pose is not None:
        if any(type(start_pose.get(field)) not in (int, float)
               for field in ("x", "y", "z", "yaw")):
            raise ValueError("S1_START_POSE_INVALID")
        command.extend([str(start_pose[field]) for field in ("x", "y", "z", "yaw")])
    return command


def relation_edges(csv_path: Path) -> set[tuple[int, int]]:
    import csv

    with csv_path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    return {
        (int(row["source_node_id"]), int(row["target_node_id"]))
        for row in rows
    }


def expected_edges(candidate_count: int) -> set[tuple[int, int]]:
    return ({(0, j) for j in range(1, candidate_count + 1)} |
            {(i, j) for i in range(1, candidate_count + 1)
             for j in range(1, candidate_count + 1) if i != j})


def final_capture_status(*, target_problem_obtained: bool, started: bool,
                         stop_passed: bool, active_nonterminal: bool,
                         limits_passed: bool, error: str | None = None) -> str:
    """Single production status decision used by the real runner and tests."""
    if error:
        return "SAFETY_GATE_BLOCKED" if started else "PRE_START_GATE_BLOCKED"
    if started and (not stop_passed or active_nonterminal or not limits_passed):
        return "SAFETY_GATE_BLOCKED"
    if target_problem_obtained:
        return "CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM"
    return "NO_ELIGIBLE_CAPTURE"


def inspect_problem(problem: Path, target_candidate_count: int = 3,
                    configured_planning_horizon: int = 3,
                    engineering_verification: bool = False,
                    simplified_pilot: bool = False,
                    min_candidate_count: int = 2,
                    max_candidate_count: int = 4) -> dict[str, Any]:
    manifest = json.loads((problem / "problem_manifest.json").read_text(encoding="utf-8"))
    report = json.loads((problem / "validation_report.json").read_text(encoding="utf-8"))
    events = []
    events_path = problem.parent / "capture_events.jsonl"
    if events_path.is_file():
        events = [
            json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    event = next(
        (item for item in reversed(events) if item.get("problem_id") == manifest["problem_id"]),
        {},
    )
    edges = relation_edges(problem / "directed_relations.csv")
    candidate_count = manifest["candidate_count"]
    effective_horizon = manifest["effective_horizon"]
    strict_c1 = (
        manifest["schema_version"] == 1
        and len(edges) == candidate_count * candidate_count
        and edges == expected_edges(candidate_count)
        and report.get("status") == "PASS"
        and event.get("frozen_roundtrip_verified") is True
    )
    target_match = ((min_candidate_count <= candidate_count <= max_candidate_count)
                    if simplified_pilot else candidate_count == target_candidate_count)
    horizon_match = effective_horizon == min(configured_planning_horizon, candidate_count)
    freeze_elapsed = event.get("freeze_elapsed_since_capture_start")
    export_elapsed = event.get("export_completed_elapsed_since_capture_start")
    if simplified_pilot:
        window_match = capture_window_is_valid(freeze_elapsed, export_elapsed)
    else:
        window_match = True
    return {
        "directory": str(problem),
        "problem_id": manifest["problem_id"],
        "schema_version": manifest["schema_version"],
        "candidate_count": candidate_count,
        "effective_horizon": effective_horizon,
        "legal_relation_count": len(edges),
        "validation_status": report.get("status"),
        "source_revision": manifest["source_identity"]["source_revision"],
        "frozen_roundtrip_verified": event.get("frozen_roundtrip_verified"),
        "strict_c1_valid": strict_c1,
        "target_m_match": target_match,
        "effective_horizon_match": horizon_match,
        "capture_configuration_match": horizon_match,
        "metadata_verified": False,
        "freeze_elapsed_since_capture_start": freeze_elapsed,
        "export_completed_elapsed_since_capture_start": export_elapsed,
        "capture_window_match": window_match,
        "is_strict_target": strict_c1 and (target_match or engineering_verification) and horizon_match and window_match,
    }


def self_test() -> int:
    sample = "\n".join([
        "Sending frontier goal (mrtsp)",
        "Frontier goal accepted",
        "Sending frontier goal after blocked-goal skip",
        "Frontier goal was rejected",
    ])
    counts = parse_dispatch_log(sample)
    assert counts["dispatch_requests"] == 2
    assert counts["accepted_callbacks"] == 1
    assert counts["rejected_callbacks"] == 1
    assert len(EXPECTED_M3_EDGES) == 9
    assert not any(destination == 0 or source == destination for source, destination in EXPECTED_M3_EDGES)
    ready = {
        "slam_state": 3, "planner_state": 3, "controller_state": 3,
        "bt_navigator_state": 3, "occupancy_message_count": 1,
        "raw_costmap_message_count": 1, "global_costmap_message_count": 1,
        "local_costmap_message_count": 1, "navigate_to_pose_server_ready": True,
        "clock_advancing": True, "map_to_odom_transform_status": "AVAILABLE",
        "odom_to_base_footprint_transform_status": "AVAILABLE",
        "map_to_base_footprint_transform_status": "AVAILABLE",
        "benchmark_process_alive": True,
    }
    assert navigation_readiness_failures(ready) == []
    assert explorer_running_confirmed(parse_control_response(
        "Exploration started [state=running, accepted=true, scheduled=false]"))
    print("C4_1_C1_RUNNER_SELF_TEST: PASS")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--attempt-root", type=Path)
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--expected-explorer-revision", default="37db975e0ec26cba504a194b0d5dad2a22d6d012")
    parser.add_argument("--explorer-executable", type=Path)
    parser.add_argument("--control-executable", type=Path)
    parser.add_argument("--explorer-params-file", type=Path)
    parser.add_argument("--validator", type=Path)
    parser.add_argument("--benchmark-launch-script", type=Path, default=Path("/opt/benchmark_ws/launch.sh"))
    parser.add_argument("--capture-duration-s", type=float, default=90.0)
    parser.add_argument("--max-navigate-goals", type=int, default=3)
    parser.add_argument("--max-exported-problems", type=int, default=3)
    parser.add_argument("--max-candidates", type=int, default=12)
    parser.add_argument("--readiness-timeout-s", type=float, default=110.0)
    parser.add_argument("--stop-settle-s", type=float, default=3.0)
    parser.add_argument("--target-candidate-count", type=int, default=3)
    parser.add_argument("--configured-planning-horizon", type=int, default=3)
    parser.add_argument("--pilot-slot-id")
    parser.add_argument("--episode-id")
    parser.add_argument("--scene", choices=("bookstore", "corridor"), default="bookstore")
    parser.add_argument("--selection-protocol-id")
    parser.add_argument("--capture-configuration-id")
    parser.add_argument("--capture-configuration", type=Path)
    parser.add_argument("--engineering-verification", action="store_true")
    parser.add_argument("--simplified-pilot", action="store_true")
    parser.add_argument("--min-selected-candidates", type=int, default=2)
    parser.add_argument("--max-selected-candidates", type=int, default=4)
    parser.add_argument("--deployment-preflight-only", action="store_true")
    parser.add_argument("--experiment1-mode", action="store_true",
                        help="Use the independent Experiment 1 contract; preserves legacy C4 defaults.")
    parser.add_argument("--experiment1-runtime-identity", type=Path,
                        help="PASS identity manifest produced by the Experiment 1 runner preflight")
    parser.add_argument("--s1-staged-mode", action="store_true",
                        help="Run the S1 full-exploration staged C1 contract; preserves legacy modes.")
    parser.add_argument("--prestart-recovery-only", action="store_true",
                        help="S1 environment readiness only; never starts Explorer, exporter, or actions.")
    return parser


def validate_args(args: argparse.Namespace) -> None:
    required = [
        "run_id", "explorer_executable", "control_executable",
        "explorer_params_file", "validator", "capture_configuration",
    ]
    if not args.deployment_preflight_only:
        required.insert(0, "attempt_root")
    missing = [name for name in required if getattr(args, name) is None]
    if missing:
        raise ValueError("missing required arguments: " + ", ".join(missing))
    if args.run_id <= 0:
        raise ValueError("run-id must be positive")
    if args.s1_staged_mode:
        if not args.experiment1_mode:
            raise ValueError("s1-staged-mode requires experiment1-mode")
        if not 0 < args.capture_duration_s <= 900.0:
            raise ValueError("S1 capture-duration-s must be in (0, 900]")
        if not 0 < args.max_navigate_goals <= 30:
            raise ValueError("S1 max-navigate-goals must be in [1, 30]")
        if not 0 < args.max_exported_problems <= 24:
            raise ValueError("S1 max-exported-problems must be in [1, 24]")
        if args.prestart_recovery_only and args.scene != "bookstore":
            raise ValueError("prestart-recovery-only is restricted to Bookstore S1 recovery")
    elif args.prestart_recovery_only:
        raise ValueError("prestart-recovery-only requires s1-staged-mode")
    else:
        if not 0 < args.capture_duration_s <= 90.0:
            raise ValueError("capture-duration-s must be in (0, 90]")
        if not 0 < args.max_navigate_goals <= 3:
            raise ValueError("max-navigate-goals must be in [1, 3]")
        if not 0 < args.max_exported_problems <= 3:
            raise ValueError("max-exported-problems must be in [1, 3]")
    if not args.deployment_preflight_only and args.attempt_root.exists():
        raise FileExistsError(f"attempt root already exists: {args.attempt_root}")
    if not 1 <= args.target_candidate_count <= args.max_candidates:
        raise ValueError("target-candidate-count must be in [1, max_candidates]")
    horizon_limit = 8 if args.experiment1_mode else 4
    if not 1 <= args.configured_planning_horizon <= horizon_limit:
        raise ValueError(f"configured-planning-horizon must be in [1, {horizon_limit}]")
    if args.experiment1_mode:
        if args.experiment1_runtime_identity is None:
            raise ValueError("experiment1-runtime-identity is required in experiment1 mode")
        if not args.experiment1_runtime_identity.is_file():
            raise FileNotFoundError(f"experiment1-runtime-identity: {args.experiment1_runtime_identity}")
    if args.simplified_pilot and not (2 <= args.min_selected_candidates <= args.max_selected_candidates <= 4):
        raise ValueError("simplified pilot candidate range must satisfy 2 <= min <= max <= 4")
    if args.simplified_pilot and args.engineering_verification and not args.experiment1_mode:
        raise ValueError("simplified-pilot and engineering-verification are mutually exclusive")
    for path_name in [
        "explorer_executable", "control_executable", "explorer_params_file",
        "validator", "benchmark_launch_script",
    ]:
        path = getattr(args, path_name)
        if not path.is_file():
            raise FileNotFoundError(f"{path_name}: {path}")


def deployment_preflight(args: argparse.Namespace) -> int:
    """Run the exact deployment identity checks used by a real capture.

    This path deliberately starts no ROS node, benchmark, Explorer or
    exporter.  It records command results and all file identities before the
    real run can reach process creation.
    """
    import subprocess as _subprocess
    from c4_3_configuration import embedded_source_revision, validate_deployment
    from c4_3_pilot_capture import config_id

    config = json.loads(args.capture_configuration.read_text(encoding="utf-8"))
    if args.experiment1_mode:
        from experiment1_capture_chain import load_config as load_experiment1_config
        config = load_experiment1_config(args.capture_configuration)
        if config.get("configuration_id") != args.capture_configuration_id:
            raise RuntimeError("EXPERIMENT1_CONFIGURATION_ARGUMENT_MISMATCH")
        identity = json.loads(args.experiment1_runtime_identity.read_text(encoding="utf-8"))
        if identity.get("status") != "PASS" or identity.get("configuration_id") != config.get("configuration_id"):
            raise RuntimeError("EXPERIMENT1_RUNTIME_IDENTITY_NOT_PASS")
        print(json.dumps(identity, indent=2, sort_keys=True))
        return 0
    if config_id(config) != config.get("capture_configuration_id"):
        raise RuntimeError("CAPTURE_CONFIGURATION_ID_INVALID")
    binary = args.explorer_executable.resolve()
    node_library = binary.parent.parent / "libfrontier_exploration_ros2_node.so"
    revision = embedded_source_revision(binary, args.expected_explorer_revision)
    revision_source = str(binary)
    if revision is None and node_library.is_file():
        revision = embedded_source_revision(node_library, args.expected_explorer_revision)
        revision_source = str(node_library)
    checkout_root = args.explorer_params_file.parent.parent
    git = _subprocess.run(
        ["git", "-C", str(checkout_root), "rev-parse", "--verify", "HEAD"],
        capture_output=True, text=True, check=False)
    image_id = os.environ.get("TAG_CH2_IMAGE_ID")
    result = validate_deployment(
        config,
        image_id=image_id,
        benchmark_root=Path("/opt/benchmark_ws"),
        explorer_params=args.explorer_params_file,
        explorer_sha=os.environ.get("TAG_CH2_EXPLORER_BINARY_SHA"),
        control_sha=os.environ.get("TAG_CH2_CONTROL_BINARY_SHA"),
        exporter_sha=os.environ.get("TAG_CH2_EXPORTER_BINARY_SHA"),
        expected_source_revision=args.expected_explorer_revision,
        embedded_source_revision=revision,
        source_checkout_revision=git.stdout.strip() or None,
    )

    def file_identity(path: Path) -> dict[str, Any]:
        resolved = path.resolve()
        return {"path": str(path), "resolved_path": str(resolved),
                "exists": path.exists(), "is_symlink": path.is_symlink(),
                "sha256": sha256_file(resolved) if resolved.is_file() else None}

    evidence = {
        "schema": "tag_ch2_production_deployment_preflight_v1",
        "status": "PASS" if result["overall_configuration_match"] else "FAIL",
        "git_command": ["git", "-C", str(checkout_root), "rev-parse", "--verify", "HEAD"],
        "git_returncode": git.returncode,
        "git_stdout": git.stdout,
        "git_stderr": git.stderr,
        "actual_source_root": str(checkout_root),
        "actual_parameters_path": str(args.explorer_params_file),
        "actual_executable_path": str(binary),
        "actual_node_library_path": str(node_library),
        "embedded_revision_source": revision_source,
        "observed_embedded_source_revision": revision,
        "observed_source_checkout_revision": git.stdout.strip() or None,
        "files": {
            "explorer_executable": file_identity(binary),
            "explorer_node_library": file_identity(node_library),
            "explorer_parameters": file_identity(args.explorer_params_file),
        },
        "deployment_validation": result,
        "process_start_count": 0,
    }
    print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0 if result["overall_configuration_match"] else 3


def run_capture(args: argparse.Namespace) -> int:
    validate_args(args)

    # ROS imports are intentionally delayed so --self-test is host-runnable.
    import rclpy
    from c4_3_configuration import (validate_deployment, validate_explorer_parameters,
                                    validate_problem_configuration, embedded_source_revision)
    from rclpy.action import ActionClient
    from rclpy.action.graph import get_action_client_names_and_types_by_node
    from rclpy.time import Time
    from rclpy.node import Node
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    from action_msgs.msg import GoalStatusArray
    from lifecycle_msgs.srv import ChangeState, GetState
    from rcl_interfaces.srv import GetParameters, ListParameters
    from rclpy.parameter import Parameter, parameter_value_to_python
    from nav2_msgs.msg import Costmap
    from nav2_msgs.action import NavigateToPose
    from nav_msgs.msg import OccupancyGrid
    from sensor_msgs.msg import LaserScan
    from rosgraph_msgs.msg import Clock
    from std_msgs.msg import String
    from tf2_ros import Buffer, TransformListener
    from frontier_exploration_ros2.msg import TagCh2FrontierBatch

    attempt = args.attempt_root.resolve()
    runtime = attempt / "runtime"
    output = attempt / "c1_export"
    validation = attempt / "validation"
    # The pilot orchestrator bind-mounts this evidence tree back to the host;
    # keep directories traversable after the container exits so the host-side
    # verifier can read the immutable run evidence without a privileged copy.
    for directory in (attempt, runtime, output, validation):
        directory.mkdir(mode=0o777, parents=directory != attempt, exist_ok=False)
        directory.chmod(0o777)

    frozen_config = None
    deployment_validation = None
    if args.capture_configuration:
        frozen_config = json.loads(args.capture_configuration.read_text(encoding="utf-8"))
        if args.experiment1_mode:
            from experiment1_capture_chain import load_config as load_experiment1_config
            frozen_config = load_experiment1_config(args.capture_configuration)
            if frozen_config.get("configuration_id") != args.capture_configuration_id:
                raise RuntimeError("EXPERIMENT1_CONFIGURATION_ARGUMENT_MISMATCH")
            deployment_validation = json.loads(args.experiment1_runtime_identity.read_text(encoding="utf-8"))
            if deployment_validation.get("status") != "PASS":
                raise RuntimeError("EXPERIMENT1_RUNTIME_IDENTITY_NOT_PASS")
        else:
            from c4_3_pilot_capture import config_id
            if config_id(frozen_config) != frozen_config.get("capture_configuration_id"):
                raise RuntimeError("CAPTURE_CONFIGURATION_ID_INVALID")
            if frozen_config.get("capture_configuration_id") != args.capture_configuration_id:
                raise RuntimeError("CAPTURE_CONFIGURATION_ARGUMENT_MISMATCH")
            embedded_binary = args.explorer_executable
            embedded_revision = embedded_source_revision(embedded_binary, args.expected_explorer_revision)
            if embedded_revision is None:
                node_library = embedded_binary.parent.parent / "libfrontier_exploration_ros2_node.so"
                if node_library.is_file():
                    embedded_revision = embedded_source_revision(node_library, args.expected_explorer_revision)
            deployment_validation = validate_deployment(
                frozen_config,
                image_id=os.environ.get("TAG_CH2_IMAGE_ID"),
                benchmark_root=Path("/opt/benchmark_ws"),
                explorer_params=args.explorer_params_file,
                explorer_sha=os.environ.get("TAG_CH2_EXPLORER_BINARY_SHA"),
                control_sha=os.environ.get("TAG_CH2_CONTROL_BINARY_SHA"),
                exporter_sha=os.environ.get("TAG_CH2_EXPORTER_BINARY_SHA"),
                expected_source_revision=args.expected_explorer_revision,
                embedded_source_revision=embedded_revision,
                source_checkout_revision=subprocess.run(
                    ["git", "-C", str(args.explorer_params_file.parent.parent), "rev-parse", "--verify", "HEAD"],
                    capture_output=True, text=True, check=False).stdout.strip() or None,
            )
        if not deployment_validation["overall_configuration_match"]:
            raise RuntimeError("EXPLORER_EMBEDDED_SOURCE_REVISION_MISMATCH" if not deployment_validation["checks"].get("embedded_source_revision_verified", True) else "DEPLOYMENT_CONFIGURATION_MISMATCH")

    configuration = {
        "run_id": args.run_id,
        "capture_duration_s": args.capture_duration_s,
        "requested_scene": args.scene,
        "runtime_scene": args.scene,
        "configuration_family": frozen_config.get("configuration_family") if frozen_config else None,
        "max_navigate_goals": args.max_navigate_goals,
        "max_exported_problems": args.max_exported_problems,
        "planning_horizon": args.configured_planning_horizon,
        "target_candidate_count": args.target_candidate_count,
        "simplified_pilot": args.simplified_pilot,
        "min_selected_candidates": args.min_selected_candidates,
        "max_selected_candidates": args.max_selected_candidates,
        "capture_sampling_mode": (
            "FULL_EXPLORATION_STAGED_C1" if args.s1_staged_mode else
            ("DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS" if (args.simplified_pilot or args.experiment1_mode) else "LEGACY_TARGET_M")),
        "experiment1_mode": args.experiment1_mode,
        "s1_staged_mode": args.s1_staged_mode,
        "capture_state_generation_strategy": "COMMON_EXPLORER_CANDIDATE_BATCH_CAPTURE" if args.experiment1_mode else "LEGACY_C4_CAPTURE",
        "offline_evaluation_method": "OURS_RISK_SENSITIVITY_ON_FROZEN_C1" if args.experiment1_mode else "NOT_APPLICABLE",
        "pilot_slot_id": args.pilot_slot_id,
        "episode_id": args.episode_id,
        "selection_protocol_id": args.selection_protocol_id,
        "capture_configuration_id": args.capture_configuration_id,
        "start_id": (frozen_config or {}).get("scenes", {}).get(args.scene, {}).get("start_id"),
        "start_pose": (frozen_config or {}).get("scenes", {}).get(args.scene, {}).get("start_pose"),
        "world_path": (frozen_config or {}).get("scenes", {}).get(args.scene, {}).get("world_path"),
        "world_sha256": (frozen_config or {}).get("scenes", {}).get(args.scene, {}).get("world_sha256"),
        "benchmark_launch_sha256": (frozen_config or {}).get("scenes", {}).get(args.scene, {}).get("benchmark_launch_sha256"),
        "start_selection_reason": (frozen_config or {}).get("scenes", {}).get(args.scene, {}).get("start_selection_reason"),
        "max_candidates": 12,
        "required_source_revision": args.expected_explorer_revision,
        "occupancy_topic": "/map",
        "raw_cost_topic": "/global_costmap/costmap_raw",
        "candidate_topic": "/explore/tag_ch2/frontier_batch",
        "source_map_association": "NOT_VERIFIED",
        "c1_exporter_action_submissions": 0,
        "c3_formal_reference_query_submissions": 0,
        "deployment_configuration_validation": deployment_validation,
    }
    seen_source_status = "PASS" if deployment_validation and deployment_validation["checks"].get("embedded_source_revision_verified", False) else "NOT_CHECKED"
    atomic_json(runtime / "capture_configuration.json", configuration)

    owned: list[tuple[str, subprocess.Popen[str], Any]] = []
    transitions: list[dict[str, Any]] = []
    action_observations: list[dict[str, Any]] = []
    goal_states: dict[str, int] = {}
    status_history: list[dict[str, Any]] = []
    seen: dict[str, Any] = {
        "map": 0, "cost": 0, "global_costmap": 0, "local_costmap": 0,
        "clock": 0, "clock_first_ns": None, "clock_last_ns": None,
        "clock_previous_ns": None, "clock_last_advance_steady_ns": None,
        "batches": [], "decision_events": [], "episode_boundary_events": [],
        "readiness_observations": [], "capture_timeline": [],
        "source_identity_status": seen_source_status, "source_identity_failures": [],
    }
    readiness_probe_last = 0.0
    started = False
    exporter: subprocess.Popen[str] | None = None
    explorer: subprocess.Popen[str] | None = None
    stop_requested_at_ns: int | None = None
    outcome: dict[str, Any] = {
        "status": "INCOMPLETE",
        "run_id": args.run_id,
        "start_requested": False,
        "target_problem_obtained": False,
        "stop_status": "NOT_REQUESTED",
    }

    def save(name: str, value: Any) -> None:
        atomic_json(runtime / name, value)

    def start(name: str, command: list[str]) -> subprocess.Popen[str]:
        stream = (runtime / f"{name}.log").open("w", encoding="utf-8")
        child_environment = os.environ.copy()
        if name == "benchmark":
            owner_id = f"{args.episode_id or 'episode'}:{args.run_id}"
            child_environment.update({
                "TAG_CH2_OWNER_ID": owner_id,
                "TAG_CH2_ATTEMPT_ROOT": str(attempt),
                "TAG_CH2_OWNERSHIP_FILE": str(runtime / "benchmark_launcher_ownership.json"),
                "TAG_CH2_CONFLICT_FILE": str(runtime / "benchmark_launcher_conflict.json"),
            })
        process = subprocess.Popen(
            command,
            stdout=stream,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            env=child_environment,
        )
        owned.append((name, process, stream))
        return process

    def command(name: str, command_line: list[str], timeout: float = 25.0, require_success: bool = True) -> str:
        completed = subprocess.run(command_line, capture_output=True, text=True, timeout=timeout, check=False)
        text = completed.stdout + completed.stderr
        (runtime / name).write_text(text, encoding="utf-8")
        if require_success and completed.returncode != 0:
            raise RuntimeError(f"{name} failed with {completed.returncode}")
        return text

    rclpy.init()
    node = Node("c4_1_c1_external_capture_audit")
    node.set_parameters([Parameter("use_sim_time", Parameter.Type.BOOL, True)])
    tf_buffer = Buffer()
    tf_listener = TransformListener(tf_buffer, node, spin_thread=False)
    navigate_client = ActionClient(node, NavigateToPose, "/navigate_to_pose")

    def spin(seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=min(0.1, deadline - time.monotonic()))

    def wait(predicate: Callable[[], bool], seconds: float, label: str) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if predicate():
                return
            spin(0.2)
        raise RuntimeError(f"bounded readiness timeout: {label}")

    def map_callback(_: OccupancyGrid) -> None:
        seen["map"] += 1

    def cost_callback(_: Costmap) -> None:
        seen["cost"] += 1

    def global_costmap_callback(_: OccupancyGrid) -> None:
        seen["global_costmap"] += 1

    def local_costmap_callback(_: OccupancyGrid) -> None:
        seen["local_costmap"] += 1

    def clock_callback(message: Clock) -> None:
        value = int(message.clock.sec) * 1_000_000_000 + int(message.clock.nanosec)
        seen["clock"] += 1
        if seen["clock_first_ns"] is None:
            seen["clock_first_ns"] = value
        seen["clock_last_ns"] = value
        update_clock_state(seen, value, time.monotonic_ns())

    def topic_publishers(topic: str) -> list[dict[str, Any]]:
        rows = []
        for info in node.get_publishers_info_by_topic(topic):
            qos = info.qos_profile
            rows.append({
                "node_name": info.node_name, "node_namespace": info.node_namespace,
                "topic_type": info.topic_type,
                "publisher_gid": bytes(info.endpoint_gid).hex(),
                "qos": {
                    "reliability": int(qos.reliability), "durability": int(qos.durability),
                    "depth": int(qos.depth), "history": int(qos.history),
                },
            })
        return rows

    def transform_status(target: str, source: str) -> dict[str, Any]:
        try:
            transform = tf_buffer.lookup_transform(target, source, Time())
            stamp_ns = (int(transform.header.stamp.sec) * 1_000_000_000 +
                        int(transform.header.stamp.nanosec))
            now_ns = int(node.get_clock().now().nanoseconds)
            return {
                "status": "AVAILABLE", "target": target, "source": source,
                "stamp_ns": stamp_ns, "ros_now_ns": now_ns,
                "age_ns": max(0, now_ns - stamp_ns),
            }
        except Exception as error:
            return {
                "status": "UNAVAILABLE", "target": target, "source": source,
                "exception_type": type(error).__name__, "error": str(error),
            }

    def readiness_probe() -> dict[str, Any] | None:
        """Capture bounded readiness facts without invoking ROS CLI in the wait loop."""
        nonlocal readiness_probe_last
        now = time.monotonic()
        if now - readiness_probe_last < 1.0:
            return None
        readiness_probe_last = now
        def state(name: str) -> Any:
            try:
                return lifecycle_state(name)
            except Exception:
                return "UNKNOWN"
        map_odom = transform_status("map", "odom")
        odom_base = transform_status("odom", "base_footprint")
        map_base = transform_status("map", "base_footprint")
        observation = {
            "relative_steady_time_ms": int((now - run_start_monotonic) * 1000),
            "planner_state": state("/planner_server"),
            "controller_state": state("/controller_server"),
            "bt_navigator_state": state("/bt_navigator"),
            "slam_state": state("/slam_toolbox"),
            "occupancy_message_count": seen["map"],
            "raw_costmap_message_count": seen["cost"],
            "global_costmap_message_count": seen["global_costmap"],
            "local_costmap_message_count": seen["local_costmap"],
            "clock_message_count": seen["clock"],
            "clock_first_ns": seen["clock_first_ns"],
            "clock_last_ns": seen["clock_last_ns"],
            "clock_advancing": clock_is_fresh(
                seen["clock_last_advance_steady_ns"], time.monotonic_ns()),
            "navigate_to_pose_server_ready": navigate_client.server_is_ready(),
            "map_to_odom_transform_status": map_odom["status"],
            "odom_to_base_footprint_transform_status": odom_base["status"],
            "map_to_base_footprint_transform_status": map_base["status"],
            "transforms": [map_odom, odom_base, map_base],
            "publishers": {
                topic: topic_publishers(topic) for topic in (
                    "/map", "/global_costmap/costmap_raw", "/global_costmap/costmap",
                    "/local_costmap/costmap", "/clock")
            },
            "benchmark_process_alive": bool(
                owned and owned[0][0] == "benchmark" and owned_process_alive(owned[0])),
            "owned_process_liveness": {name: proc.poll() is None for name, proc, _ in owned},
        }
        observation["clock_advancing"] = clock_progresses(
            seen["readiness_observations"] + [observation])
        observation["readiness_failures"] = navigation_readiness_failures(observation)
        if args.s1_staged_mode and frozen_config.get("configuration_version") in {"V2", "V3", "S0_BASELINE_READINESS"}:
            observation["lifecycle_gate_mode"] = "persistent"
            observation["laser_scan"] = dict(scan_evidence)
            if not scan_evidence["valid"] or time.monotonic_ns() - scan_evidence["received_ns"] > 2_000_000_000:
                observation["readiness_failures"].append("LASER_SCAN_NOT_FRESH_VALID")
        seen["readiness_observations"].append(observation)
        return observation

    seen_decision_batch_keys: set[str] = set()

    def batch_callback(message: TagCh2FrontierBatch) -> None:
        batch_key = f"{message.session_id}\x1f{int(message.batch_id)}"
        observed = {
            "session_id": message.session_id,
            "batch_id": str(message.batch_id),
            "source_revision": message.source_revision,
            "candidate_count": len(message.candidates),
            "received_steady_ns": str(time.monotonic_ns()),
        }
        seen["batches"].append(observed)
        if batch_key not in seen_decision_batch_keys:
            seen_decision_batch_keys.add(batch_key)
            candidates = []
            for candidate in message.candidates:
                candidates.append({
                    "source_index": int(candidate.source_index),
                    "frontier_size": int(candidate.size),
                    "centroid": {"x": float(candidate.centroid.x), "y": float(candidate.centroid.y)},
                    "center": {"x": float(candidate.center_point.x), "y": float(candidate.center_point.y)},
                    "goal": ({"x": float(candidate.goal_point.x), "y": float(candidate.goal_point.y)}
                             if bool(candidate.has_goal_point) else None),
                })
            seen["decision_events"].append({
                "scene_id": args.scene,
                "episode_id": args.episode_id,
                "run_id": str(args.run_id),
                "decision_event_index": len(seen["decision_events"]) + 1,
                "candidate_batch_id": str(message.batch_id),
                "candidate_session_id": message.session_id,
                "capture_monotonic_time_ns": str(time.monotonic_ns()),
                "candidate_count": len(message.candidates),
                "candidate_positions": candidates,
                "robot_pose": {
                    "x": float(message.robot_pose.position.x),
                    "y": float(message.robot_pose.position.y),
                    "z": float(message.robot_pose.position.z),
                    "yaw_quaternion_z": float(message.robot_pose.orientation.z),
                    "yaw_quaternion_w": float(message.robot_pose.orientation.w),
                    "frame_id": message.header.frame_id,
                    "pose_source": message.robot_pose_source,
                },
                "map_snapshot_identity": {
                    "map_generation": int(message.map_generation),
                    "decision_map_generation": int(message.decision_map_generation),
                    "costmap_generation": int(message.costmap_generation),
                    "local_costmap_generation": int(message.local_costmap_generation),
                    "status": "EVENT_SOURCE_METADATA_ONLY",
                },
                "occupancy_identity": "FROZEN_IN_C1_EXPORT_IF_RETAINED",
                "raw_costmap_identity": "FROZEN_IN_C1_EXPORT_IF_RETAINED",
                "map_epoch": "NOT_EXPOSED_BY_CANDIDATE_MESSAGE",
                "explorer_source_revision": message.source_revision,
                "navigation_goal_status": dict(goal_states),
                "candidate_event_outcome": int(message.outcome),
                "event_type": int(message.event_type),
                "event_dedup_key": batch_key,
            })
        if message.source_revision != args.expected_explorer_revision:
            seen["source_identity_status"] = "FAIL"
            seen["source_identity_failures"].append({
                **observed, "failure_reason": "CANDIDATE_SOURCE_REVISION_MISMATCH",
                "expected_source_revision": args.expected_explorer_revision,
            })

    def status_callback(message: GoalStatusArray) -> None:
        snapshot = []
        for entry in message.status_list:
            goal_id = bytes(entry.goal_info.goal_id.uuid).hex()
            goal_states[goal_id] = int(entry.status)
            snapshot.append({"goal_id": goal_id, "status": int(entry.status)})
        status_history.append({"steady_ns": str(time.monotonic_ns()), "goals": snapshot})

    def episode_boundary_callback(message: String) -> None:
        try:
            payload = json.loads(message.data)
        except json.JSONDecodeError:
            payload = {"raw": message.data, "parse_status": "FAIL"}
        payload["received_steady_ns"] = str(time.monotonic_ns())
        seen["episode_boundary_events"].append(payload)

    transient = QoSProfile(
        depth=1,
        durability=DurabilityPolicy.TRANSIENT_LOCAL,
        reliability=ReliabilityPolicy.RELIABLE,
    )
    scan_evidence = {
        "valid": False,
        "received_ns": 0,
        "message_count": 0,
    }
    def scan_callback(message):
        sample = laser_scan_sample_evidence(message, time.monotonic_ns())
        scan_evidence.update(sample)
        scan_evidence["message_count"] = int(scan_evidence.get("message_count", 0)) + 1
    from rclpy.qos import qos_profile_sensor_data
    node.create_subscription(LaserScan, "/scan", scan_callback, qos_profile_sensor_data)
    node.create_subscription(OccupancyGrid, "/map", map_callback, transient)
    node.create_subscription(Costmap, "/global_costmap/costmap_raw", cost_callback, 10)
    node.create_subscription(OccupancyGrid, "/global_costmap/costmap", global_costmap_callback, 10)
    node.create_subscription(OccupancyGrid, "/local_costmap/costmap", local_costmap_callback, 10)
    node.create_subscription(Clock, "/clock", clock_callback, 10)
    node.create_subscription(TagCh2FrontierBatch, "/explore/tag_ch2/frontier_batch", batch_callback, 10)
    node.create_subscription(GoalStatusArray, "/navigate_to_pose/_action/status", status_callback, 10)
    node.create_subscription(String, "/explore/episode_boundary_event", episode_boundary_callback, 10)

    def service(kind: Any, name: str, request: Any, timeout: float = 3.0) -> Any:
        client = node.create_client(kind, name)
        try:
            if not client.wait_for_service(timeout_sec=timeout):
                return None
            future = client.call_async(request)
            rclpy.spin_until_future_complete(node, future, timeout_sec=timeout)
            return future.result() if future.done() else None
        finally:
            node.destroy_client(client)

    lifecycle_clients = {}
    def lifecycle_state(name: str) -> int | None:
        client = lifecycle_clients.get(name)
        if client is None:
            client = node.create_client(GetState, name + "/get_state")
            lifecycle_clients[name] = client
        if not client.wait_for_service(timeout_sec=3.0):
            return None
        future = client.call_async(GetState.Request())
        rclpy.spin_until_future_complete(node, future, timeout_sec=3.0)
        response = future.result() if future.done() else None
        return response.current_state.id if response else None

    def explorer_parameters() -> dict[str, Any] | None:
        """Read effective Explorer parameters through this already-discovered node."""
        list_request = ListParameters.Request()
        list_request.depth = 0
        listed = service(
            ListParameters,
            "/frontier_explorer/list_parameters",
            list_request,
            timeout=5.0,
        )
        if listed is None or not listed.result.names:
            return None
        request = GetParameters.Request()
        request.names = list(listed.result.names)
        values = service(
            GetParameters,
            "/frontier_explorer/get_parameters",
            request,
            timeout=5.0,
        )
        if values is None or len(values.values) != len(request.names):
            return None
        return {
            name: parameter_value_to_python(value)
            for name, value in zip(request.names, values.values)
        }

    def ensure_slam_active() -> bool:
        current = lifecycle_state("/slam_toolbox")
        if current == 2:
            request = ChangeState.Request()
            request.transition.id = 3
            response = service(ChangeState, "/slam_toolbox/change_state", request, 8.0)
            transitions.append({
                "node": "/slam_toolbox",
                "before": current,
                "transition": 3,
                "service_success": response.success if response else None,
                "steady_ns": str(time.monotonic_ns()),
            })
            save("lifecycle_transitions.json", transitions)
        return lifecycle_state("/slam_toolbox") == 3 and seen["map"] > 0

    def explorer_processes() -> list[dict[str, Any]]:
        rows = []
        for process_path in Path("/proc").iterdir():
            if not process_path.name.isdigit():
                continue
            try:
                executable = (process_path / "exe").resolve()
                if executable.name == "frontier_explorer":
                    rows.append({
                        "pid": int(process_path.name),
                        "executable": str(executable),
                        "command": (process_path / "cmdline").read_bytes().replace(b"\0", b" ").decode(),
                    })
            except (OSError, UnicodeDecodeError):
                continue
        return rows

    def subscriptions_ready() -> bool:
        topics = ["/map", "/global_costmap/costmap_raw", "/explore/tag_ch2/frontier_batch"]
        return all(
            any(info.node_name == "tag_ch2_fixed_problem_exporter" for info in node.get_subscriptions_info_by_topic(topic))
            for topic in topics
        )

    def unique_explorer() -> bool:
        assert explorer is not None
        processes = explorer_processes()
        nodes = node.get_node_names_and_namespaces()
        return (
            ("frontier_explorer", "/") in nodes
            and len(processes) == 1
            and processes[0]["pid"] == explorer.pid
            and node.count_services("/control_exploration") == 1
        )

    def action_snapshot() -> dict[str, Any]:
        exporter_clients = []
        explorer_clients = []
        names = node.get_node_names_and_namespaces()
        if ("tag_ch2_fixed_problem_exporter", "/") in names:
            exporter_clients = get_action_client_names_and_types_by_node(
                node, "tag_ch2_fixed_problem_exporter", "/"
            )
        if ("frontier_explorer", "/") in names:
            explorer_clients = get_action_client_names_and_types_by_node(node, "frontier_explorer", "/")
        return {
            "steady_ns": str(time.monotonic_ns()),
            "exporter_action_clients": exporter_clients,
            "explorer_action_clients": explorer_clients,
            "goal_states": dict(goal_states),
        }

    seen_event_lines: set[int] = set()
    deferred_validations: dict[int, tuple[Path, dict[str, Any], Path]] = {}

    def record_validation(line_number: int, event: dict[str, Any], problem: Path,
                          completed: subprocess.CompletedProcess[str], validation_log: Path) -> dict[str, Any]:
        validation_log.write_text((completed.stdout or "") + (completed.stderr or ""), encoding="utf-8")
        if completed.returncode != 0:
            return {"directory": str(problem), "strict_reload": "FAIL",
                    "capture_event_line": line_number,
                    "capture_event_sha256": hashlib.sha256(
                        json.dumps(event, sort_keys=True, separators=(",", ":")).encode()
                    ).hexdigest(), "failure_reason": "STRICT_C1_RELOAD_FAILED",
                    "validation_log": str(validation_log)}
        record = inspect_problem(problem, args.target_candidate_count,
                                 args.configured_planning_horizon,
                                 args.engineering_verification,
                                 args.simplified_pilot or args.experiment1_mode,
                                 2 if args.experiment1_mode else args.min_selected_candidates,
                                 12 if args.experiment1_mode else args.max_selected_candidates)
        if frozen_config is not None and not args.experiment1_mode:
            problem_validation = validate_problem_configuration(
                problem, frozen_config, args.target_candidate_count)
            record["effective_configuration_validation"] = problem_validation
            record["capture_configuration_match"] = problem_validation["overall_configuration_match"]
            record["configuration_status"] = (
                "PASS" if problem_validation["overall_configuration_match"]
                else "CONFIGURATION_MISMATCH")
            if not problem_validation["overall_configuration_match"]:
                record["is_strict_target"] = False
        record["strict_reload"] = "PASS"
        record["validation_log"] = str(validation_log)
        record["capture_event_line"] = line_number
        record["capture_event_sha256"] = hashlib.sha256(
            json.dumps(event, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return record

    def inspect_new_problems(known: set[Path]) -> tuple[set[Path], list[dict[str, Any]]]:
        records = []
        current = set(output.glob("problem_*"))
        events_path = output / "capture_events.jsonl"
        ordered: list[tuple[int, dict[str, Any]]] = []
        if events_path.is_file():
            for line_number, line in enumerate(events_path.read_text(encoding="utf-8").splitlines(), 1):
                if line_number in seen_event_lines or not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    records.append({"capture_event_line": line_number,
                                    "capture_event_status": "MALFORMED_EVENT"})
                    seen_event_lines.add(line_number)
                    continue
                if event.get("export_status") == "C1_FIXED_PROBLEM_CAPTURED":
                    ordered.append((line_number, event))
        for line_number, event in ordered:
            problem = Path(event.get("directory", ""))
            if not problem.is_absolute():
                problem = output / problem
            if problem not in current or problem in known:
                continue
            seen_event_lines.add(line_number)
            validation_log = validation / f"strict_reload_{problem.name}.log"
            if args.simplified_pilot or args.s1_staged_mode:
                # Simplified pilot deliberately performs no strict validation
                # in the live capture loop.  Events are frozen in publication
                # order and validated only after Stop/cleanup.
                deferred_validations[line_number] = (problem, event, validation_log)
                known.add(problem)
            else:
                completed = subprocess.run(
                    [sys.executable, str(args.validator), str(problem)],
                    capture_output=True, text=True, timeout=60, check=False)
                records.append(record_validation(line_number, event, problem, completed, validation_log))
                known.add(problem)
        return known, records

    def run_deferred_validations() -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for line_number, (problem, event, validation_log) in sorted(deferred_validations.items()):
            completed = subprocess.run(
                [sys.executable, str(args.validator), str(problem)],
                capture_output=True, text=True, timeout=60, check=False)
            records.append(record_validation(line_number, event, problem, completed, validation_log))
        deferred_validations.clear()
        return records

    def save_deferred_validation_manifest() -> None:
        if not (args.simplified_pilot or args.s1_staged_mode):
            return
        save("deferred_validation_manifest.json", [
            {"capture_event_line": line_number, "problem_directory": str(problem),
             "validation_log": str(validation_log), "event": event}
            for line_number, (problem, event, validation_log)
            in sorted(deferred_validations.items())
        ])

    cleanup: list[dict[str, Any]] = []
    discovered_problems: list[dict[str, Any]] = []
    known_problems: set[Path] = set()
    try:
        if explorer_processes():
            raise RuntimeError("preexisting Explorer process in capture container")
        initial_nodes = node.get_node_names_and_namespaces()
        save("initial_ros_graph.json", {"nodes": initial_nodes, "domain_id": os.environ.get("ROS_DOMAIN_ID")})
        unexpected = [entry for entry in initial_nodes if entry != (node.get_name(), node.get_namespace())]
        if unexpected:
            raise RuntimeError(f"ROS domain is not isolated: {unexpected}")

        start_pose = ((frozen_config or {}).get("scenes", {}).get(args.scene, {}).get("start_pose")
                      if args.s1_staged_mode and not (
                          args.prestart_recovery_only and
                          (frozen_config or {}).get("scenes", {}).get(args.scene, {}).get("start_id") == "BOOKSTORE_S0"
                      ) else None)
        start("benchmark", benchmark_launch_command(
            args.benchmark_launch_script, args.scene, start_pose=start_pose))
        run_start_monotonic = time.monotonic()
        readiness_deadline = run_start_monotonic + args.readiness_timeout_s
        wait(lambda: (readiness_probe(), ensure_slam_active())[1], args.readiness_timeout_s,
             "SLAM ACTIVE and real OccupancyGrid")
        remaining = max(0.0, readiness_deadline - time.monotonic())
        wait(
            lambda: bool((observation := readiness_probe()) and not observation["readiness_failures"]),
            min(60.0, remaining),
            "complete navigation, messages, advancing clock, TF, and NavigateToPose server",
        )
        # A transient all-green sample immediately before simulator shutdown is
        # not sufficient.  Require the same gates after a bounded stability
        # interval before creating or starting Explorer.
        first_readiness_time = time.monotonic()
        stable_deadline = first_readiness_time + 10.0
        if stable_deadline > readiness_deadline:
            raise RuntimeError("NAVIGATION_READINESS_STABILITY_WINDOW_UNAVAILABLE")
        final_readiness = None
        while time.monotonic() < stable_deadline:
            spin(0.2)
            observation = readiness_probe()
            if observation is not None:
                final_readiness = observation
                if observation["readiness_failures"]:
                    raise RuntimeError("NAVIGATION_READINESS_LOST_DURING_STABILITY:" +
                                       json.dumps(observation["readiness_failures"], sort_keys=True))
        observation = readiness_probe()
        if observation is not None:
            final_readiness = observation
        final_readiness = final_readiness or seen["readiness_observations"][-1]
        if final_readiness["readiness_failures"]:
            raise RuntimeError(
                "NAVIGATION_READINESS_NOT_STABLE:" +
                json.dumps(final_readiness["readiness_failures"], sort_keys=True))
        save("environment_ready.json", {
            "status": "PASS" if not final_readiness["readiness_failures"] else "FAIL",
            "final_observation": final_readiness,
        })
        save("navigation_readiness_observations.json", seen["readiness_observations"])

        if args.prestart_recovery_only and not outcome.get("error"):
            outcome.update({
                "status": "BOOKSTORE_BASELINE_READINESS_PASS",
                "prestart_recovery_only": True,
                "start_requested": False,
                "explorer_start_count": 0,
                "navigate_to_pose_submissions": 0,
                "c2c3_queries": 0,
            })
            raise PrestartRecoveryComplete()

        explorer_command = [
            str(args.explorer_executable),
            "--ros-args", "--params-file", str(args.explorer_params_file),
            "-p", "use_sim_time:=true",
            "-p", "autostart:=false",
            "-p", "control_service_enabled:=true",
            "-p", "tag_ch2_candidate_export_enabled:=true",
            "-p", "episode_boundary_observation_enabled:=true",
            "-p", f"episode_boundary_episode_id:={args.episode_id}",
            "-p", "episode_boundary_event_topic:=/explore/episode_boundary_event",
        ]
        if args.s1_staged_mode:
            # The S1 contract freezes M=12.  The historical YAML still carries
            # dp_solver_candidate_limit=15, so the production entrypoint must
            # bind the S1 values before the live parameter gate and Start.
            # S1 is a common-Explorer capture, not an online Ours decision
            # episode: the exporter records candidate batches while the
            # Explorer's native MRTSP dispatch keeps the robot moving.
            from s1_return_contract import explorer_overrides
            explorer_command.extend(explorer_overrides(frozen_config or {}))
        explorer = start("explorer", explorer_command)
        wait(unique_explorer, 20.0, "owned unique Explorer process, node, and control service")
        spin(0.5)
        if not unique_explorer():
            raise RuntimeError("Explorer identity became unstable")
        save("explorer_identity.json", {
            "processes": explorer_processes(),
            "nodes": node.get_node_names_and_namespaces(),
            "control_service_count": node.count_services("/control_exploration"),
            "executable_sha256": sha256_file(args.explorer_executable),
        })
        parameter_holder: dict[str, dict[str, Any]] = {}
        def read_explorer_parameters() -> bool:
            parameters = explorer_parameters()
            if parameters is None:
                return False
            parameter_holder["value"] = parameters
            return True
        wait(read_explorer_parameters, 10.0, "Explorer parameter services")
        effective_parameters = parameter_holder["value"]
        if args.s1_staged_mode and frozen_config.get("configuration_version") in {"V2", "V3"}:
            from s1_return_contract import return_readback
            readback = return_readback(effective_parameters, frozen_config)
            readback["readback_completed_monotonic_ns"] = str(time.monotonic_ns())
            save("PRESTART_RETURN_CONFIGURATION_READBACK.json", readback)
            if readback["status"] != "PASS":
                raise RuntimeError("RETURN_CONFIGURATION_GATE_FAIL")
        import yaml
        parameter_dump = yaml.safe_dump(
            {"/frontier_explorer": {"ros__parameters": effective_parameters}},
            sort_keys=True,
        )
        (runtime / "explorer_parameters.yaml").write_text(parameter_dump, encoding="utf-8")
        if frozen_config is not None and args.experiment1_mode:
            from experiment1_capture_chain import validate_runtime_parameter_contract
            identity = json.loads(args.experiment1_runtime_identity.read_text(encoding="utf-8"))
            explorer_validation = validate_runtime_parameter_contract(effective_parameters, frozen_config)
            configuration["explorer_parameters_validation"] = explorer_validation
            experiment1_overall = bool(
                deployment_validation and
                deployment_validation.get("overall_configuration_match") is True and
                explorer_validation.get("status") == "PASS")
            save("effective_capture_configuration_validation.json", {
                "schema": "tag_ch2_experiment1_effective_configuration_validation_v1",
                "deployment": deployment_validation,
                "explorer": explorer_validation,
                "c1_export": {
                    "status": "PARAMETERS_BOUND_FROM_EXPERIMENT1_CONFIGURATION",
                    "planning_horizon": args.configured_planning_horizon,
                    "max_candidates": args.max_candidates,
                    "capture_sampling_mode": configuration["capture_sampling_mode"],
                },
                "overall_configuration_match": experiment1_overall,
            })
            if not experiment1_overall:
                raise RuntimeError("EXPERIMENT1_EFFECTIVE_CONFIGURATION_NOT_VERIFIED")
        elif frozen_config is not None:
            effective = yaml.safe_load(parameter_dump) or {}
            explorer_validation = validate_explorer_parameters(effective, frozen_config)
            configuration["explorer_parameters_validation"] = explorer_validation
            if not explorer_validation["explorer_parameters_match"]:
                raise RuntimeError("EFFECTIVE_EXPLORER_CONFIGURATION_MISMATCH")
            save("effective_capture_configuration_validation.json", {
                "schema": "tag_ch2_c4_effective_configuration_validation_v1",
                "deployment": deployment_validation,
                "explorer": explorer_validation,
                "slam_nav2": {"status": "SOURCE_BOUND_TO_FIXED_IMAGE_FILES",
                              "files": frozen_config["slam_nav2_source"]["files"]},
                "c1_export": {"status": "PARAMETERS_BOUND_FROM_V2",
                              "expected": frozen_config["c1_export"]},
                "overall_configuration_match": bool(
                    deployment_validation and deployment_validation["overall_configuration_match"] and
                    explorer_validation["explorer_parameters_match"]),
            })
        for required in [
            "autostart: false", "control_service_enabled: true",
            "tag_ch2_candidate_export_enabled: true",
        ]:
            if required not in parameter_dump:
                raise RuntimeError(f"effective Explorer parameter missing: {required}")
        command("cold_idle_check.log", [str(args.control_executable), "stop"])

        exporter = start("c1_exporter", [
            "ros2", "launch", "tag_ch2_ros_adapter", "tag_ch2_fixed_problem_exporter.launch.py",
            f"required_source_revision:={args.expected_explorer_revision}",
            f"output_directory:={output}",
            f"run_id:={args.run_id}",
            f"max_exported_problems:={args.max_exported_problems}",
            f"capture_duration_s:={args.capture_duration_s}",
            f"capture_sampling_mode:={('FULL_EXPLORATION_STAGED_C1' if args.s1_staged_mode else ('DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS' if (args.simplified_pilot or args.experiment1_mode) else 'LEGACY_SNAPSHOT_BASED'))}",
            f"planning_horizon:={args.configured_planning_horizon}", f"max_candidates:={args.max_candidates}", "use_sim_time:=true",
            "occupancy_topic:=/map", "raw_cost_topic:=/global_costmap/costmap_raw",
            "candidate_topic:=/explore/tag_ch2/frontier_batch",
            "planner_action_name:=/compute_path_to_pose", "planner_id:=GridBased",
            "planner_use_start:=true", "planner_configuration_source:=controlled_node_parameters",
            "planner_configuration_version:=1", "endpoint_policy:=REQUEST_ENDPOINT_ADJUSTED",
            "distance_weight:=1.0", "sensor_range_m:=0.0", "gain_exponent:=0.0",
            "start_tolerance_m:=0.0", "goal_tolerance_m:=0.0", "cost_epsilon:=1e-9",
            "corridor_half_width_m:=0.5", "occupied_threshold:=65",
            "risk_weight_occupied:=0.4", "risk_weight_unknown:=0.2",
            "risk_weight_navigation_cost:=0.4", "max_candidate_map_time_delta_s:=2.0",
            "max_occupancy_age_s:=5.0", "max_cost_age_s:=5.0",
            "max_map_time_delta_s:=2.0", "future_tolerance_s:=0.25",
        ])
        wait(subscriptions_ready, 15.0, "C1 exporter subscriptions")
        if exporter.poll() is not None:
            raise RuntimeError("C1 exporter exited before capture Trigger")
        pre_start_actions = action_snapshot()
        if pre_start_actions["exporter_action_clients"]:
            raise RuntimeError("C1 exporter unexpectedly owns Action clients")
        if len(pre_start_actions["explorer_action_clients"]) != 1:
            raise RuntimeError("Explorer NavigateToPose Action client identity is not unique")
        save("pre_start_gate.json", {
            "actions": pre_start_actions,
            "subscriptions_ready": True,
            "topics": ["/map", "/global_costmap/costmap_raw", "/explore/tag_ch2/frontier_batch"],
            "source_revision": args.expected_explorer_revision,
            "seen": seen,
        })

        capture_start_text = command("capture_window_start.log", [
            "ros2", "service", "call",
            "/tag_ch2_fixed_problem_exporter/start_capture",
            "std_srvs/srv/Trigger", "{}",
        ])
        if not ("success=True" in capture_start_text or "success: true" in capture_start_text.lower()):
            raise RuntimeError("EXPORTER_CAPTURE_START_NOT_CONFIRMED")
        outcome["capture_window_start_monotonic_ns"] = time.monotonic_ns()

        # A request may have reached the service even if the control utility
        # exits or returns malformed text; mark cleanup as required first.
        outcome["start_requested"] = True
        outcome["episode_id"] = args.episode_id
        outcome["explorer_start_requested_monotonic_ns"] = str(time.monotonic_ns())
        started = True
        control_start_text = command("control_start.log", [str(args.control_executable), "start"])
        control_start_response = parse_control_response(control_start_text)
        outcome["explorer_start_response"] = control_start_response
        if not explorer_running_confirmed(control_start_response):
            raise RuntimeError("EXPLORER_START_NOT_RUNNING:" + json.dumps(control_start_response, sort_keys=True))
        spin(0.5)
        explorer_input_observation = {
            "topics": {},
            "observation_boundary": (
                "ROS graph endpoint and external message observations; Explorer internal callback "
                "counts remain UNKNOWN without Explorer source instrumentation"),
        }
        for topic in ("/map", "/global_costmap/costmap", "/local_costmap/costmap"):
            explorer_input_observation["topics"][topic] = {
                "publishers": topic_publishers(topic),
                "explorer_subscriptions": [
                    {
                        "node_name": info.node_name, "node_namespace": info.node_namespace,
                        "topic_type": info.topic_type,
                        "subscriber_gid": bytes(info.endpoint_gid).hex(),
                        "qos": {
                            "reliability": int(info.qos_profile.reliability),
                            "durability": int(info.qos_profile.durability),
                            "depth": int(info.qos_profile.depth),
                            "history": int(info.qos_profile.history),
                        },
                    }
                    for info in node.get_subscriptions_info_by_topic(topic)
                    if info.node_name == "frontier_explorer"
                ],
            }
        explorer_input_observation["external_message_counts_at_observation"] = {
            "map": seen["map"], "global_costmap": seen["global_costmap"],
            "local_costmap": seen["local_costmap"],
        }
        save("explorer_input_observations.json", explorer_input_observation)
        # The exporter Trigger is the sole authoritative capture-window anchor.
        # Explorer start and readiness observations must not extend this deadline.
        capture_deadline = (outcome["capture_window_start_monotonic_ns"] / 1_000_000_000.0) + args.capture_duration_s
        termination_reason = "CAPTURE_DEADLINE_REACHED"
        while time.monotonic() < capture_deadline:
            spin(0.15)
            if not owned_process_alive(owned[0]):
                raise RuntimeError("BENCHMARK_EXITED_DURING_CAPTURE")
            if explorer is not None and explorer.poll() is not None:
                raise RuntimeError("EXPLORER_EXITED_DURING_CAPTURE")
            if seen["source_identity_failures"]:
                raise RuntimeError("CANDIDATE_SOURCE_REVISION_MISMATCH")
            snapshot = action_snapshot()
            action_observations.append(snapshot)
            elapsed_capture_s = args.capture_duration_s - max(0.0, capture_deadline - time.monotonic())
            if (not seen["capture_timeline"] or
                    elapsed_capture_s - seen["capture_timeline"][-1]["elapsed_capture_s"] >= 10.0):
                seen["capture_timeline"].append({
                    "elapsed_capture_s": round(elapsed_capture_s, 3),
                    "map_messages": seen["map"], "raw_costmap_messages": seen["cost"],
                    "global_costmap_messages": seen["global_costmap"],
                    "local_costmap_messages": seen["local_costmap"],
                    "candidate_batches": len(seen["batches"]),
                    "navigate_goal_ids": len(goal_states),
                    "explorer_alive": explorer.poll() is None if explorer else False,
                    "benchmark_alive": owned_process_alive(owned[0]),
                })
            if snapshot["exporter_action_clients"]:
                raise RuntimeError("C1 exporter created Action client during capture")

            known_problems, records = inspect_new_problems(known_problems)
            discovered_problems.extend(records)
            eligible_records = distinct_eligible_problem_records(discovered_problems)
            if args.experiment1_mode and not args.s1_staged_mode and len(eligible_records) >= 2:
                termination_reason = "TWO_DISTINCT_ELIGIBLE_PROBLEMS"
                outcome["target_problem_obtained"] = True
                outcome["eligible_problem_count_at_stop"] = len(eligible_records)
                outcome["eligible_problem_ids_at_stop"] = [item["problem_id"] for item in eligible_records]
                outcome["eligible_candidate_batch_ids_at_stop"] = [item["candidate_batch_id"] for item in eligible_records]
                break
            if (not args.simplified_pilot and not args.experiment1_mode and
                    any(record.get("is_strict_target") for record in discovered_problems)):
                matched = next(r for r in discovered_problems if r.get("is_strict_target"))
                termination_reason = (
                    "STRICT_ENGINEERING_PROBLEM_OBTAINED"
                    if args.engineering_verification else "STRICT_TARGET_M_OBTAINED")
                outcome["observed_candidate_count_obtained"] = matched["candidate_count"]
                if not args.engineering_verification:
                    outcome["target_candidate_count_obtained"] = args.target_candidate_count
                outcome["target_problem_obtained"] = True
                outcome["matched_problem_id"] = matched["problem_id"]
                break

            explorer_log = (runtime / "explorer.log").read_text(encoding="utf-8", errors="replace")
            dispatch = parse_dispatch_log(explorer_log)
            observed_goals = len(goal_states)
            if args.s1_staged_mode:
                boundary_events = seen.get("episode_boundary_events", [])
                frontier_exhausted = any(
                    item.get("event") == "FRONTIER_EXHAUSTED" and
                    item.get("episode_id") == args.episode_id
                    for item in boundary_events)
                return_success = any(
                    item.get("event") == "RETURN_SUCCEEDED" and
                    item.get("episode_id") == args.episode_id and
                    item.get("terminal_status") == 4
                    for item in boundary_events)
                outcome["frontier_exhaustion_observed"] = frontier_exhausted
                outcome["return_to_start_observed"] = any(
                    item.get("event") == "RETURN_SUCCEEDED" and
                    item.get("episode_id") == args.episode_id
                    for item in boundary_events)
                outcome["return_to_start_status"] = "SUCCEEDED" if return_success else "NOT_VERIFIED"
                if frontier_exhausted and return_success:
                    termination_reason = "FRONTIER_EXHAUSTED"
                    break
                if observed_goals >= args.max_navigate_goals:
                    termination_reason = "MAX_NAVIGATE_GOALS_REACHED"
                    break
            else:
                stop_reason = experiment1_capture_stop_reason(
                    eligible_count=len(eligible_records),
                    elapsed_s=elapsed_capture_s,
                    exported_count=len(known_problems),
                    navigate_count=max(dispatch["dispatch_requests"], observed_goals),
                    capture_limit_s=args.capture_duration_s,
                    export_limit=args.max_exported_problems,
                    navigate_limit=args.max_navigate_goals,
                )
                if stop_reason is not None:
                    termination_reason = stop_reason
                    break
            if exporter is not None and exporter.poll() is not None:
                summary_path = runtime / "../c1_export/capture_summary.json"
                try:
                    summary = json.loads(summary_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    summary = {}
                terminal = summary.get("terminal_reason")
                if args.s1_staged_mode:
                    # Exporter exit is never a natural full-exploration signal.
                    # The runner records it and continues until frontier
                    # exhaustion or the independent safety wall.
                    outcome["exporter_terminal_reason"] = terminal or "UNKNOWN"
                    outcome["exporter_exit_during_full_exploration"] = True
                    exporter = None
                    continue
                if terminal in {"CAPTURE_DEADLINE_REACHED", "EXPORT_LIMIT_REACHED"}:
                    termination_reason = terminal
                else:
                    termination_reason = "C1_EXPORTER_EXITED"
                    outcome["exporter_terminal_reason"] = terminal or "UNKNOWN"
                    outcome["error"] = "EXPORTER_UNEXPECTED_EXIT"
                break
        outcome["capture_termination_reason"] = termination_reason
    except PrestartRecoveryComplete:
        # The environment-only contract intentionally exits before any
        # Explorer/Exporter creation.  The common finally block still cleans
        # the single owned benchmark launcher.
        pass
    except Exception as error:  # Keep full evidence and still execute Stop/cleanup.
        outcome["error"] = str(error)
        outcome["status"] = "SAFETY_GATE_BLOCKED" if started else "PRE_START_GATE_BLOCKED"
        outcome["readiness_observations"] = seen.get("readiness_observations", [])
        save("readiness_failure_diagnosis.json", {
            "schema": "tag_ch2_readiness_failure_diagnosis_v1",
            "status": outcome["status"], "error": str(error),
            "observations": seen.get("readiness_observations", []),
            "evidence_boundary": "UNKNOWN_FIELDS_NOT_INFERRED"})
        save("navigation_readiness_observations.json", seen.get("readiness_observations", []))
    finally:
        if started:
            try:
                stop_requested_at_ns = time.monotonic_ns()
                stop_text = command("control_stop.log", [str(args.control_executable), "stop"])
                stop_confirmed = "state=idle" in stop_text
                for index in range(8):
                    if stop_confirmed:
                        break
                    spin(0.4)
                    text = command(
                        f"control_stop_confirm_{index:02d}.log",
                        [str(args.control_executable), "stop"],
                    )
                    stop_confirmed = "state=idle" in text
                spin(args.stop_settle_s)
                post_stop_goal_count = len(goal_states)
                spin(1.0)
                no_post_stop_dispatch = len(goal_states) == post_stop_goal_count
                outcome["stop_status"] = "PASS" if stop_confirmed and no_post_stop_dispatch else "FAIL"
                outcome["immediate_stop_confirmed"] = stop_confirmed
                outcome["no_post_stop_goal_dispatch"] = no_post_stop_dispatch
            except Exception as error:
                outcome["stop_status"] = "FAIL"
                outcome["stop_error"] = str(error)

        try:
            known_problems, records = inspect_new_problems(known_problems)
            discovered_problems.extend(records)
            save_deferred_validation_manifest()
            if args.s1_staged_mode:
                discovered_problems.extend(run_deferred_validations())
        except Exception as error:
            outcome["post_stop_validation_error"] = str(error)

        if args.s1_staged_mode:
            # The C++ exporter is the sole production sampling authority.  The
            # external observer is retained only for comparison and must not
            # silently resample the stream with a second implementation.
            production_index = output / "decision_event_index.jsonl"
            production_pool = output / "snapshot_pool_manifest.json"
            if production_index.is_file():
                production_events = [
                    json.loads(line) for line in production_index.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                save("decision_event_index.json", production_events)
                authority = {
                    "status": "PASS",
                    "source": str(production_index),
                    "event_count": len(production_events),
                    "external_observer_event_count": len(seen.get("decision_events", [])),
                    "event_identity_sequence_match": [
                        (row.get("candidate_session_id"), str(row.get("candidate_batch_id")))
                        for row in production_events
                    ] == [
                        (row.get("candidate_session_id"), str(row.get("candidate_batch_id")))
                        for row in seen.get("decision_events", [])
                    ],
                }
            else:
                save("decision_event_index.json", [])
                authority = {
                    "status": "NOT_VERIFIED",
                    "source": "PRODUCTION_INDEX_MISSING",
                    "event_count": 0,
                    "external_observer_event_count": len(seen.get("decision_events", [])),
                    "event_identity_sequence_match": False,
                }
            if production_pool.is_file():
                save("snapshot_pool_manifest.json", json.loads(production_pool.read_text(encoding="utf-8")))
            else:
                save("snapshot_pool_manifest.json", {
                    "status": "NOT_VERIFIED",
                    "source": "PRODUCTION_POOL_MANIFEST_MISSING",
                })
            save("sampling_authority.json", authority)
            outcome["sampling_authority_status"] = authority["status"]

        exporter_log = runtime / "explorer.log"
        dispatch_counts = parse_dispatch_log(
            exporter_log.read_text(encoding="utf-8", errors="replace") if exporter_log.exists() else ""
        )
        active_nonterminal = {
            goal_id: status for goal_id, status in goal_states.items() if status not in TERMINAL_GOAL_STATES
        }
        outcome.update({
            "problems": discovered_problems,
            "problem_directories": [record["directory"] for record in discovered_problems],
            "navigate_to_pose_dispatch_counts": dispatch_counts,
            "navigate_to_pose_unique_server_goals": len(goal_states),
            "goal_states": goal_states,
            "active_nonterminal_goals_after_stop": active_nonterminal,
            "stop_requested_at_steady_ns": str(stop_requested_at_ns) if stop_requested_at_ns else None,
            "c1_exporter_action_submissions": 0,
            "c3_formal_reference_query_submissions": 0,
            "capture_observations": seen,
            "capture_duration_limit_s": args.capture_duration_s,
            "max_navigate_goals": args.max_navigate_goals,
            "successful_export_count": len([
                line for line in (output / "capture_events.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip() and json.loads(line).get("export_status") == "C1_FIXED_PROBLEM_CAPTURED"
            ]) if (output / "capture_events.jsonl").is_file() else 0,
        })
        if args.s1_staged_mode:
            capture_reason = outcome.get("capture_termination_reason")
            outcome["full_exploration_status"] = (
                "FRONTIER_EXHAUSTED" if capture_reason == "FRONTIER_EXHAUSTED"
                else "FULL_EXPLORATION_INCOMPLETE")
            outcome["candidate_event_count"] = len(seen.get("decision_events", []))
            outcome["unique_candidate_batch_count"] = len(seen.get("decision_events", []))
            outcome["snapshot_attempt_count"] = len(discovered_problems)
            outcome["snapshot_success_count"] = outcome["successful_export_count"]
            outcome["snapshot_rejection_count"] = max(
                0, len(seen.get("decision_events", [])) - outcome["successful_export_count"])
        if outcome.get("capture_window_start_monotonic_ns") is not None:
            # The valid sampling window ends when the immediate Stop request is
            # issued.  Strict validation and cleanup happen afterwards and must
            # not inflate the scientific capture duration.
            outcome["capture_window_end_monotonic_ns"] = (
                stop_requested_at_ns if stop_requested_at_ns is not None else time.monotonic_ns())
            outcome["capture_window_duration_s"] = (
                outcome["capture_window_end_monotonic_ns"] -
                outcome["capture_window_start_monotonic_ns"]
            ) / 1_000_000_000.0
        final_match = next((r for r in discovered_problems if r.get("is_strict_target")), None)
        if final_match is not None:
            outcome["target_problem_obtained"] = True
            outcome["observed_candidate_count_obtained"] = final_match["candidate_count"]
            if not args.engineering_verification:
                outcome["target_candidate_count_obtained"] = args.target_candidate_count
            outcome["matched_problem_id"] = final_match["problem_id"]
        if args.prestart_recovery_only:
            # Preserve the production prestart verdict through the common
            # finally block.  This mode intentionally has no Explorer,
            # exporter, Action, or Stop path to classify.
            if not outcome.get("error"):
                outcome["status"] = "BOOKSTORE_BASELINE_READINESS_PASS"
        elif args.s1_staged_mode:
            outcome["status"] = (
                "S1_FULL_EXPLORATION_CAPTURE_READY_FOR_OFFLINE_SELECTION"
                if outcome.get("full_exploration_status") == "FRONTIER_EXHAUSTED"
                and outcome.get("stop_status") == "PASS"
                and not active_nonterminal
                else "S1_FULL_EXPLORATION_INCOMPLETE")
        else:
            outcome["status"] = final_capture_status(
                target_problem_obtained=bool(outcome.get("target_problem_obtained")),
                started=started,
                stop_passed=(not started or outcome.get("stop_status") == "PASS"),
                active_nonterminal=bool(active_nonterminal),
                limits_passed=(dispatch_counts["dispatch_requests"] <= args.max_navigate_goals
                               and len(goal_states) <= args.max_navigate_goals),
                error=outcome.get("error"),
            )

        save("action_client_observations.json", action_observations)
        save("navigate_goal_status_history.json", status_history)
        save("capture_observations.json", seen)
        save("capture_timeline.json", seen.get("capture_timeline", []))
        save("candidate_and_goal_summary.json", {
            "candidate_batches": seen.get("batches", []),
            "candidate_batch_received_count": len(seen.get("batches", [])),
            "navigate_to_pose_dispatch_counts": dispatch_counts,
            "navigate_to_pose_unique_server_goals": len(goal_states),
            "goal_states": goal_states,
        })
        save("real_execution_summary.json", outcome)

        for name, process, stream in reversed(owned):
            for process_signal, timeout in [
                (signal.SIGINT, 12.0), (signal.SIGTERM, 5.0), (signal.SIGKILL, 2.0)
            ]:
                try:
                    os.killpg(process.pid, process_signal)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=timeout)
                    break
                except subprocess.TimeoutExpired:
                    continue
            cleanup.append({"name": name, "pid": process.pid, "returncode": process.poll()})
            stream.close()
        save("process_cleanup.json", cleanup)
        if args.s1_staged_mode and frozen_config.get("configuration_version") in {"V2", "V3"}:
            from s1_return_contract import terminal_contract
            from experiment1_real_runner import _credible_process_cleanup
            verdict = terminal_contract(outcome, _credible_process_cleanup(cleanup),
                                        (runtime / "explorer.log").read_text() if (runtime / "explorer.log").exists() else "")
            save("full_exploration_terminality.json", verdict)
            outcome["full_exploration_status"] = verdict["status"]
            outcome["status"] = verdict["status"]
            save("real_execution_summary.json", outcome)
        node.destroy_node()
        rclpy.shutdown()

    return 0 if outcome["status"] in {
        "CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM", "NO_ELIGIBLE_CAPTURE",
        "BOOKSTORE_BASELINE_READINESS_PASS", "FULL_EXPLORATION_RETURN_COMPLETED"
    } else 2


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    try:
        if args.deployment_preflight_only:
            validate_args(args)
            return deployment_preflight(args)
        return run_capture(args)
    except Exception as error:
        print(f"C4_1_C1_CAPTURE_FATAL: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
