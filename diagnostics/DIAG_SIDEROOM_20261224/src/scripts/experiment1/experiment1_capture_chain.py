#!/usr/bin/env python3
"""Experiment 1 capture-chain contract and preflight primitives.

This module intentionally has no ROS imports and never starts a process.  The
real execution path is owned by ``experiment1_real_runner.py``; these helpers
only validate its immutable contract and captured data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "scripts/experiment1/config/experiment1_capture_v1.json"
BATCH_CONFIG_PATH = ROOT / "scripts/experiment1/config/experiment1_batch_c1_capture_v1.json"
ARCHIVE_DIRECTORIES = ("runtime_identity", "deployment_manifest", "capture_configuration",
                       "scene_evidence", "candidate_batches", "exported_problems",
                       "selection", "stop_cleanup")


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def file_sha256(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def configuration_id(config: dict[str, Any]) -> str:
    return sha256_bytes(canonical({k: v for k, v in config.items() if k != "configuration_id"}))


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if config.get("schema") == "tag_ch2_s1_full_exploration_staged_c1_v1":
        from s1_staged_capture import validate_s1_config
        validate_s1_config(config)
        return config
    if config.get("schema") != "tag_ch2_experiment1_capture_v1":
        raise ValueError("EXPERIMENT1_CONFIG_SCHEMA_INVALID")
    if config.get("configuration_id") != configuration_id(config):
        raise ValueError("EXPERIMENT1_CONFIGURATION_ID_INVALID")
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    planning = config.get("planning", {})
    selection = config.get("selection", {})
    limits = config.get("capture_limits", {})
    maximum = planning.get("max_candidates")
    horizon = planning.get("configured_planning_horizon")
    if type(maximum) is not int or not 1 <= maximum <= 12:
        raise ValueError("EXPERIMENT1_MAX_CANDIDATES_INVALID")
    if type(horizon) is not int or not 1 <= horizon <= 8:
        raise ValueError("EXPERIMENT1_HORIZON_INVALID")
    selected_limit = selection.get("max_selected_problems_per_episode")
    if type(selected_limit) is not int or not 1 <= selected_limit <= 2:
        raise ValueError("EXPERIMENT1_SELECTION_LIMIT_INVALID")
    for field in ("reference_results_allowed_for_selection", "risk_results_allowed_for_selection", "sensitivity_results_allowed_for_selection"):
        if selection.get(field) is not False:
            raise ValueError("SELECTION_RESULT_DEPENDENCY_FORBIDDEN")
    if limits.get("max_exported_problems") != 3 or limits.get("max_navigate_goals") != 3:
        raise ValueError("EXPERIMENT1_RUNTIME_LIMIT_EXPANDED")
    if set(config.get("scenes", {})) != {"bookstore", "corridor"}:
        raise ValueError("EXPERIMENT1_SCENE_SET_INVALID")
    if config.get("configuration_family") == "TAG_CH2_EXPERIMENT1_BATCH_C1_CAPTURE_V1":
        for scene_name, scene in config["scenes"].items():
            if not isinstance(scene.get("start_id"), str) or not scene["start_id"]:
                raise ValueError(f"EXPERIMENT1_{scene_name.upper()}_START_ID_INVALID")
            if scene_name == "corridor":
                pose = scene.get("start_pose")
                if (not isinstance(pose, dict) or
                        any(type(pose.get(field)) not in (int, float)
                            for field in ("x", "y", "z", "yaw"))):
                    raise ValueError("EXPERIMENT1_CORRIDOR_START_POSE_INVALID")
    if config.get("capture_state_generation_strategy") != "COMMON_EXPLORER_CANDIDATE_BATCH_CAPTURE":
        raise ValueError("EXPERIMENT1_CAPTURE_STRATEGY_INVALID")
    if config.get("capture_explorer_decision_mode") != "COMMON_EXPLORER_RUNTIME_NOT_OURS_EVALUATION":
        raise ValueError("EXPERIMENT1_CAPTURE_DECISION_MODE_INVALID")
    if config.get("offline_evaluation_method") != "OURS_RISK_SENSITIVITY_ON_FROZEN_C1":
        raise ValueError("EXPERIMENT1_OFFLINE_EVALUATION_METHOD_INVALID")
    parameter_contract = config.get("runtime_parameter_contract", {}).get("frontier_explorer")
    if not isinstance(parameter_contract, dict) or not parameter_contract:
        raise ValueError("EXPERIMENT1_RUNTIME_PARAMETER_CONTRACT_INVALID")
    entrypoints = config.get("production_entrypoints", {})
    required_entrypoints = {"c1_runner", "c1_loader", "c1_exporter_launch", "c1_exporter_source", "c2_context", "c3_reference_data"}
    if set(entrypoints) != required_entrypoints or not all(isinstance(v, str) and v for v in entrypoints.values()):
        raise ValueError("EXPERIMENT1_PRODUCTION_ENTRYPOINTS_INVALID")


def validate_runtime_parameter_contract(parameters: dict[str, Any],
                                        config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Recompute the Experiment1 parameter gate from live ROS readback."""
    config = config or load_config()
    actual = parameters.get("/frontier_explorer", {}).get("ros__parameters", parameters)
    expected = config["runtime_parameter_contract"]["frontier_explorer"]
    fields = {
        name: {"expected": value, "actual": actual.get(name),
               "type_match": type(actual.get(name)) is type(value),
               "match": type(actual.get(name)) is type(value) and actual.get(name) == value}
        for name, value in expected.items()
    }
    return {
        "schema": "tag_ch2_experiment1_runtime_parameter_validation_v1",
        "status": "PASS" if all(item["match"] for item in fields.values()) else "FAIL",
        "fields": fields,
        "evidence_scope": "LIVE_ROS_PARAMETER_SERVICE_READBACK",
    }


def effective_horizon(candidate_count: int, configured_horizon: int = 8) -> int:
    if type(candidate_count) is not int or not 1 <= candidate_count <= 12:
        raise ValueError("CANDIDATE_COUNT_OUT_OF_RANGE")
    if type(configured_horizon) is not int or not 1 <= configured_horizon <= 8:
        raise ValueError("CONFIGURED_HORIZON_OUT_OF_RANGE")
    return min(candidate_count, configured_horizon)


def expected_edges(candidate_count: int) -> set[tuple[int, int]]:
    if type(candidate_count) is not int or not 1 <= candidate_count <= 12:
        raise ValueError("CANDIDATE_COUNT_OUT_OF_RANGE")
    return ({(0, target) for target in range(1, candidate_count + 1)} |
            {(source, target) for source in range(1, candidate_count + 1)
             for target in range(1, candidate_count + 1) if source != target})


def _identity_present(record: dict[str, Any], field: str) -> bool:
    value = record.get(field)
    return isinstance(value, str) and bool(value) and value not in {"NOT_VERIFIED", "UNKNOWN"}


def validate_problem_record(record: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate an exported Problem's identity without evaluating results."""
    config = config or load_config()
    m = record.get("candidate_count")
    if type(m) is not int or not 1 <= m <= config["planning"]["max_candidates"]:
        raise ValueError("C1_CANDIDATE_COUNT_INVALID")
    for field in ("problem_id", "episode_id", "scene_id", "candidate_batch_id", "map_identity", "costmap_identity", "planner_identity"):
        if not _identity_present(record, field):
            raise ValueError(f"{field.upper()}_MISSING")
    if record.get("c1_validation_status") != "PASS":
        raise ValueError("C1_VALIDATION_NOT_PASS")
    relations = record.get("relations")
    if not isinstance(relations, list):
        raise ValueError("RELATIONS_MISSING")
    observed = {(item.get("source_node_id"), item.get("target_node_id")) for item in relations}
    if len(relations) != m * m or observed != expected_edges(m):
        raise ValueError("C1_RELATION_COVERAGE_INVALID")
    candidates = record.get("candidates")
    if not isinstance(candidates, list) or len(candidates) != m:
        raise ValueError("CANDIDATE_SET_INVALID")
    if record.get("source_format") == "C1_STRICT_LOADED":
        for index, candidate in enumerate(candidates, 1):
            if candidate.get("candidate_id") != index or candidate.get("sorted_position") != index - 1:
                raise ValueError("CANDIDATE_ID_ORDER_INVALID")
            if type(candidate.get("frontier_size")) is not int or candidate["frontier_size"] < 0:
                raise ValueError("FRONTIER_SIZE_INVALID")
    else:
        for candidate in candidates:
            if not _identity_present(candidate, "candidate_id") or "information_gain" not in candidate:
                raise ValueError("CANDIDATE_ID_OR_INFORMATION_GAIN_MISSING")
    expected_h = effective_horizon(m, config["planning"]["configured_planning_horizon"])
    if record.get("configured_planning_horizon") != 8 or record.get("effective_horizon") != expected_h:
        raise ValueError("HORIZON_IDENTITY_INVALID")
    return {"status": "PASS", "problem_id": record["problem_id"], "candidate_count": m,
            "configured_planning_horizon": 8, "effective_horizon": expected_h,
            "legal_relation_count": m * m, "source_identity_status": "PASS"}


def _eligible(record: dict[str, Any], config: dict[str, Any]) -> tuple[bool, str]:
    try:
        validate_problem_record(record, config)
    except ValueError as error:
        text = str(error)
        if "HORIZON" in text:
            return False, "CONFIGURATION_MISMATCH"
        if "CANDIDATE" in text or "FRONTIER" in text:
            return False, "CANDIDATE_SCHEMA_MISMATCH"
        return False, "SOURCE_MISMATCH" if any(token in text for token in ("IDENTITY", "SOURCE", "MAP", "COSTMAP")) else "INVALID"
    if type(record.get("capture_sequence")) is not int or record["capture_sequence"] < 1:
        return False, "MISSING_CAPTURE_SEQUENCE"
    return True, ""


def select_problems(records: Iterable[dict[str, Any]], config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Select at most two distinct-batch Problems in capture order.

    All exported records are returned with status and reason.  No reference,
    risk, sensitivity, planner-result, or first-goal field is read.
    """
    config = config or load_config()
    def order_key(pair: tuple[int, dict[str, Any]]) -> tuple[int, int]:
        sequence = pair[1].get("capture_sequence")
        return (sequence if type(sequence) is int and sequence >= 1 else 10**9, pair[0])

    ordered = sorted(enumerate(list(records)), key=order_key)
    output = []
    selected_batches: set[str] = set()
    selected_ids: set[str] = set()
    seen_ids: set[str] = set()
    selected_count = 0
    for original_index, record in ordered:
        result = dict(record)
        pid = record.get("problem_id")
        if pid in seen_ids:
            status, reason = "DUPLICATE", "DUPLICATE_PROBLEM_ID"
        else:
            seen_ids.add(pid)
            eligible, reason = _eligible(record, config)
            if not eligible:
                status = "SOURCE_MISMATCH" if reason == "SOURCE_MISMATCH" else "INVALID"
            elif record["candidate_count"] < config["selection"]["min_candidate_count"]:
                # M=1 remains a structurally valid C1 record.  It is not a
                # selectable decision state under the frozen cohort policy.
                status, reason = "NOT_SELECTED", "BELOW_MIN_CANDIDATE_COUNT"
            elif selected_count >= config["selection"]["max_selected_problems_per_episode"]:
                status, reason = "NOT_SELECTED", "SELECTION_LIMIT_REACHED"
            elif selected_count == 1 and record.get("candidate_batch_id") in selected_batches:
                status, reason = "NOT_SELECTED", "SAME_CANDIDATE_BATCH"
            else:
                selected_count += 1
                selected_ids.add(pid)
                selected_batches.add(record["candidate_batch_id"])
                status, reason = "SELECTED", "FIRST_ELIGIBLE" if selected_count == 1 else "SECOND_DISTINCT_BATCH"
                result["selected_rank"] = selected_count
        for field in ("reference_result", "reference_cost", "risk_score", "sensitivity", "critical_perturbation", "first_goal_flip", "planner_result"):
            result.pop(field, None)
        result.update(selection_status=status, selection_reason=reason, selection_input_index=original_index)
        output.append(result)
    return output


def scene_preflight(scene: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or load_config()
    if scene not in config["scenes"]:
        raise ValueError("UNKNOWN_SCENE")
    entry = config["scenes"][scene]
    world = Path(entry["world_path"])
    launch = Path(entry["benchmark_launch_path"])
    checks = {
        "world_exists": world.is_file(),
        "world_sha256_match": world.is_file() and file_sha256(world) == entry["world_sha256"],
        "benchmark_launch_exists": launch.is_file(),
        "benchmark_launch_sha256_match": launch.is_file() and file_sha256(launch) == entry["benchmark_launch_sha256"],
        "start_identity_present": isinstance(entry.get("start_id"), str) and bool(entry.get("start_id")),
    }
    if config.get("configuration_family") in {
        "TAG_CH2_EXPERIMENT1_BATCH_C1_CAPTURE_V1",
        "TAG_CH2_S1_FULL_EXPLORATION_STAGED_C1_V1",
    }:
        checks["start_pose_declared"] = (
            isinstance(entry.get("start_pose"), dict)
            if config.get("configuration_family") == "TAG_CH2_S1_FULL_EXPLORATION_STAGED_C1_V1"
            else (scene != "corridor" or isinstance(entry.get("start_pose"), dict)))
    return {"schema": "tag_ch2_experiment1_scene_preflight_v1", "scene": scene,
            "checks": checks, "world_path": str(world),
            "start_status": entry.get("start_status", "DECLARED_IN_S1_CONFIGURATION"),
            "status": "PASS" if all(checks.values()) else "PARTIAL"}


def validate_runtime_scene_identity(scene: str, config: dict[str, Any],
                                    runtime: dict[str, Any]) -> dict[str, Any]:
    """Recompute the requested/runtime scene binding from the saved run record."""
    if scene not in config.get("scenes", {}):
        raise ValueError("UNKNOWN_SCENE")
    entry = config["scenes"][scene]
    checks = {
        "requested_scene": runtime.get("requested_scene") == scene,
        "runtime_scene": runtime.get("runtime_scene") == scene,
        "start_id": runtime.get("start_id") == entry.get("start_id"),
        "world_sha256": runtime.get("world_sha256") == entry.get("world_sha256"),
        "benchmark_launch_sha256": runtime.get("benchmark_launch_sha256") == entry.get("benchmark_launch_sha256"),
        "capture_configuration_id": runtime.get("capture_configuration_id") == config.get("configuration_id"),
    }
    if config.get("configuration_family") in {
        "TAG_CH2_EXPERIMENT1_BATCH_C1_CAPTURE_V1",
        "TAG_CH2_S1_FULL_EXPLORATION_STAGED_C1_V1",
    }:
        checks["configuration_family"] = runtime.get("configuration_family") == config["configuration_family"]
    if config.get("configuration_family") == "TAG_CH2_S1_FULL_EXPLORATION_STAGED_C1_V1":
        checks["start_pose"] = runtime.get("start_pose") == entry.get("start_pose")
    return {
        "schema": "tag_ch2_experiment1_runtime_scene_identity_v1",
        "scene": scene,
        "checks": checks,
        "status": "PASS" if all(checks.values()) else "FAIL",
        "evidence_scope": "SAVED_PRODUCTION_RUNTIME_CONFIGURATION",
    }


def validate_reference_context_binding(problem: dict[str, Any], context: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or load_config()
    validate_problem_record(problem, config)
    checks = {"problem_id": context.get("problem_id") == problem["problem_id"],
              "scene_id": context.get("scene_id") == problem.get("scene_id"),
              "episode_id": context.get("episode_id") == problem["episode_id"],
              "candidate_count": context.get("candidate_count") == problem["candidate_count"],
              "configured_planning_horizon": context.get("configured_planning_horizon") == 8,
              "effective_horizon": context.get("effective_horizon") == problem["effective_horizon"],
              "map_identity": context.get("map_identity") == problem["map_identity"],
              "costmap_identity": context.get("costmap_identity") == problem["costmap_identity"],
              "planner_identity": context.get("planner_identity") == problem["planner_identity"],
              "relation_count": context.get("relation_count") == problem["candidate_count"] ** 2}
    if not all(checks.values()):
        raise ValueError("REFERENCE_CONTEXT_SOURCE_BINDING_INVALID")
    return {"status": "PASS", "checks": checks, "compute_path_submissions": 0,
            "reference_results_consumed_by_selection": False}


def offline_preflight(scene: str, output: Path | None = None,
                      config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or load_config()
    result = {"schema": "tag_ch2_experiment1_capture_offline_preflight_v1", "status": "PASS",
              "configuration_id": config["configuration_id"], "scene": scene,
              "scene_preflight": scene_preflight(scene, config), "real_execution": False,
              "gazebo_starts": 0, "explorer_starts": 0, "navigate_to_pose_submissions": 0,
              "compute_path_submissions": 0, "formal_episodes": 0, "new_formal_problems": 0}
    if result["scene_preflight"]["status"] != "PASS":
        result["status"] = "PARTIAL"
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def initialize_archive(run_root: Path, scene: str, run_id: str,
                       config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Create only the offline archive contract; it does not start a run."""
    config = config or load_config()
    run_root = Path(run_root)
    if run_root.exists():
        raise ValueError("ARCHIVE_ROOT_ALREADY_EXISTS")
    for name in ARCHIVE_DIRECTORIES:
        (run_root / name).mkdir(parents=True, exist_ok=False)
    result = {"schema": "tag_ch2_experiment1_capture_result_v1", "run_id": run_id,
              "scene_id": scene, "configuration_id": config["configuration_id"],
              "status": "NOT_RUN_OFFLINE_CONTRACT_ONLY", "selection_status": "NOT_RUN",
              "source_qualification": "NOT_VERIFIED", "thesis_sample_admission": "NOT_GRANTED",
              "gazebo_starts": 0, "explorer_starts": 0, "navigate_to_pose_submissions": 0,
              "compute_path_submissions": 0, "formal_episodes": 0, "new_formal_problems": 0,
              "required_archive_directories": list(ARCHIVE_DIRECTORIES)}
    (run_root / "capture_result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--scene", choices=("bookstore", "corridor"))
    parser.add_argument("--offline-preflight", action="store_true")
    parser.add_argument("--real-execution-authorized", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.real_execution_authorized:
        raise SystemExit("REAL_EXECUTION_NOT_ENABLED_IN_THIS_TASK")
    if not args.offline_preflight or args.scene is None:
        raise SystemExit("OFFLINE_PREFLIGHT_REQUIRES_SCENE")
    load_config(args.config)
    print(json.dumps(offline_preflight(args.scene, args.output), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
