#!/usr/bin/env python3
"""Read and validate the effective ROS parameters before Explorer START.

The production path uses ``read_from_ros``.  The small validation helpers are
also injectable so the isolated tests exercise the same gate decisions.
"""
from __future__ import annotations

import argparse
import os
import json
import pathlib
import time
from dataclasses import dataclass
from typing import Any, Iterable

import yaml


@dataclass(frozen=True)
class ExpectedParameter:
    name: str
    ros_type: str
    value: Any


MODE_CONTRACTS: dict[str, dict[str, Any]] = {
    "ORIGINAL_MRTSP": {
        "decision_mode": "original_mrtsp", "selection_strategy": "original_mrtsp",
        "query_budget": None, "max_candidates": 12, "planning_horizon": 8,
        "dp_budget": "MRTSP_CONFIG", "phase1_alpha": None,
        "tag_ch2_candidate_export_enabled": False,
        "tag_ch2_baseline_fallback_enabled": None,
        "tag_ch2_legacy_decision_path_enabled": False,
    },
    "HEURISTIC_DP_ONLINE": {
        "decision_mode": "tag_ch2_refinement", "selection_strategy": "heuristic_dp",
        "query_budget": 0, "max_candidates": 12, "planning_horizon": 8,
        "dp_budget": 32, "phase1_alpha": 0.4,
        "tag_ch2_candidate_export_enabled": True,
        "tag_ch2_baseline_fallback_enabled": True,
        "tag_ch2_legacy_decision_path_enabled": False,
    },
    "TWO_STAGE_OURS_ONLINE": {
        "decision_mode": "tag_ch2_refinement", "selection_strategy": "two_stage_ours",
        "query_budget": 3, "max_candidates": 12, "planning_horizon": 8,
        "dp_budget": 32, "phase1_alpha": 0.4,
        "tag_ch2_candidate_export_enabled": True,
        "tag_ch2_baseline_fallback_enabled": True,
        "tag_ch2_legacy_decision_path_enabled": False,
    },
    "FULL_PLANCOST_DP_V1": {
        "decision_mode": "tag_ch2_refinement", "selection_strategy": "FULL_PLANCOST_DP_V1",
        "query_budget": 16, "max_candidates": 4, "planning_horizon": 3,
        "explorer_dp_planning_horizon": 8,
        "dp_budget": 32, "phase1_alpha": 0.4,
        "tag_ch2_candidate_export_enabled": True,
        "tag_ch2_baseline_fallback_enabled": False,
        "tag_ch2_legacy_decision_path_enabled": False,
        "distance_weight": 1.0, "sensor_range_m": 0.0, "gain_exponent": 0.0,
        "candidate_gain_exponent": 0.0,
        "relative_cost_slack": 0.1, "orientation_weight": 0.2,
        "full_plancost_episode_query_budget": 450,
        "full_plancost_max_decision_requests": 150,
    },
    "FULL_PLANCOST_DA_V1": {
        "decision_mode": "tag_ch2_refinement", "selection_strategy": "FULL_PLANCOST_DA_V1",
        "query_budget": 16, "max_candidates": 4, "planning_horizon": 3,
        "explorer_dp_planning_horizon": 8,
        "dp_budget": 32, "phase1_alpha": 0.4,
        "tag_ch2_candidate_export_enabled": True,
        "tag_ch2_baseline_fallback_enabled": False,
        "tag_ch2_legacy_decision_path_enabled": False,
        "distance_weight": 1.0, "sensor_range_m": 0.0, "gain_exponent": 0.0,
        "candidate_gain_exponent": 0.0,
        "relative_cost_slack": 0.1, "orientation_weight": 0.2,
        "full_plancost_episode_query_budget": 450,
        "full_plancost_max_decision_requests": 150,
    },
    "FULL_PLANCOST_DIRECTION_V1": {
        "decision_mode": "tag_ch2_refinement", "selection_strategy": "FULL_PLANCOST_DIRECTION_V1",
        "query_budget": 16, "max_candidates": 4, "planning_horizon": 3,
        "explorer_dp_planning_horizon": 8,
        "dp_budget": 32, "phase1_alpha": 0.4,
        "tag_ch2_candidate_export_enabled": True,
        "tag_ch2_baseline_fallback_enabled": False,
        "tag_ch2_legacy_decision_path_enabled": False,
        "distance_weight": 1.0, "sensor_range_m": 0.0, "gain_exponent": 0.0,
        "candidate_gain_exponent": 0.0,
        "relative_cost_slack": 0.1, "orientation_weight": 0.2,
        "full_plancost_episode_query_budget": 450,
        "full_plancost_max_decision_requests": 150,
    },
    "FULL_PLANCOST_DA_DIRECTION_V1": {
        "decision_mode": "tag_ch2_refinement", "selection_strategy": "FULL_PLANCOST_DA_DIRECTION_V1",
        "query_budget": 16, "max_candidates": 4, "planning_horizon": 3,
        "explorer_dp_planning_horizon": 8,
        "dp_budget": 32, "phase1_alpha": 0.4,
        "tag_ch2_candidate_export_enabled": True,
        "tag_ch2_baseline_fallback_enabled": False,
        "tag_ch2_legacy_decision_path_enabled": False,
        "distance_weight": 1.0, "sensor_range_m": 0.0, "gain_exponent": 0.0,
        "candidate_gain_exponent": 0.0,
        "relative_cost_slack": 0.1, "orientation_weight": 0.2,
        "full_plancost_episode_query_budget": 450,
        "full_plancost_max_decision_requests": 150,
    },
}
FULL_PLANCOST_MODES = {
    "FULL_PLANCOST_DP_V1",
    "FULL_PLANCOST_DA_V1",
    "FULL_PLANCOST_DIRECTION_V1",
    "FULL_PLANCOST_DA_DIRECTION_V1",
}

COMMON_EXPLORER_CONTRACT = {
    "use_sim_time": True, "autostart": False, "control_service_enabled": True,
    "goal_preemption_enabled": True, "goal_skip_on_blocked_goal": True,
    "escape_enabled": True, "return_to_start_on_complete": True,
}


def _spec(name: str, value: Any) -> ExpectedParameter:
    if isinstance(value, bool):
        ros_type = "bool"
    elif isinstance(value, int) and not isinstance(value, bool):
        ros_type = "integer"
    elif isinstance(value, float):
        ros_type = "double"
    elif isinstance(value, str):
        ros_type = "string"
    else:
        raise TypeError(f"unsupported expected parameter type: {name}={value!r}")
    return ExpectedParameter(name, ros_type, value)


def _yaml_parameters(path: pathlib.Path) -> dict[str, Any]:
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return dict(document["frontier_explorer"]["ros__parameters"])


def _native_contract():
    contract = MODE_CONTRACTS["ORIGINAL_MRTSP"]
    return {
        "tag_ch2_selection_strategy": contract["selection_strategy"],
        "tag_ch2_decision_mode": contract["decision_mode"],
        "mrtsp_solver": "dp",
        "dp_solver_candidate_limit": contract["max_candidates"],
        "dp_planning_horizon": contract["planning_horizon"],
        "tag_ch2_candidate_export_enabled": False,
    }


def expected_parameters(
    mode: str,
    explorer_yaml: pathlib.Path,
    e2_configuration: pathlib.Path,
    source_revision: str,
    run_id: str,
    output_directory: str,
    raw_costmap_pair_observability_enabled: bool = False,
    lightweight_raw_cost_currency_enabled: bool = False,
    ours_endgame_policy_mode: str = "off",
    candidate_gain_exponent: float = 0.0,
) -> dict[str, list[ExpectedParameter]]:
    """Build expected values from the production YAML, E2 contract and launch overrides."""
    import math
    if mode not in MODE_CONTRACTS:
        raise ValueError(f"unsupported algorithm mode: {mode}")
    if isinstance(candidate_gain_exponent, bool) or not isinstance(candidate_gain_exponent, (int, float)):
        raise ValueError("CANDIDATE_GAIN_EXPONENT_TYPE_INVALID")
    cge_val = float(candidate_gain_exponent)
    if not math.isfinite(cge_val) or cge_val < 0.0 or cge_val > 2.0:
        raise ValueError("CANDIDATE_GAIN_EXPONENT_INVALID")
    if abs(cge_val) > 1e-12 and mode != "FULL_PLANCOST_DA_DIRECTION_V1":
        raise ValueError("CANDIDATE_GAIN_EXPONENT_FULL_PLANCOST_ONLY")
    explorer = _yaml_parameters(explorer_yaml)
    contract = MODE_CONTRACTS[mode]
    config = json.loads(e2_configuration.read_text(encoding="utf-8"))
    algorithm = config["algorithms"][mode]
    for key in ("mode", "max_candidates", "planning_horizon", "query_budget"):
        expected = contract["decision_mode"] if key == "mode" else contract[key]
        if algorithm.get(key) != expected:
            raise ValueError(f"E2_ALGORITHM_CONTRACT_MISMATCH:{mode}:{key}")
    required_yaml = dict(COMMON_EXPLORER_CONTRACT)
    required_yaml.update({
        "tag_ch2_decision_mode": contract["decision_mode"],
        "tag_ch2_candidate_export_enabled": contract["tag_ch2_candidate_export_enabled"],
        "tag_ch2_legacy_decision_path_enabled": contract["tag_ch2_legacy_decision_path_enabled"],
        "dp_planning_horizon": contract.get("explorer_dp_planning_horizon", contract["planning_horizon"]),
    })
    required_yaml["tag_ch2_selection_strategy"] = contract["selection_strategy"]
    if mode == "ORIGINAL_MRTSP":
        required_yaml.update(_native_contract())
        for name in _native_contract():
            if name not in explorer:
                raise ValueError(f"EXPLORER_YAML_MODE_CONTRACT_MISSING:{mode}:{name}")
    else:
        required_yaml["tag_ch2_baseline_fallback_enabled"] = contract["tag_ch2_baseline_fallback_enabled"]
        required_yaml["tag_ch2_input_refresh_max_consecutive_failures"] = 6
        required_yaml["tag_ch2_input_refresh_max_wall_time_s"] = 8.0
    for name, expected in required_yaml.items():
        if name in explorer and (type(explorer[name]) is not type(expected) or explorer[name] != expected):
            raise ValueError(f"EXPLORER_YAML_MODE_CONTRACT_MISMATCH:{mode}:{name}")
    if mode != "ORIGINAL_MRTSP" and contract["tag_ch2_baseline_fallback_enabled"] is False:
        val = explorer.get("tag_ch2_baseline_fallback_enabled")
        if type(val) is not bool or val is not False:
            raise ValueError(
                f"EXPLORER_YAML_MODE_CONTRACT_MISMATCH:{mode}:tag_ch2_baseline_fallback_enabled"
            )
    for name, expected in COMMON_EXPLORER_CONTRACT.items():
        if name not in explorer:
            explorer[name] = expected
    if mode != "ORIGINAL_MRTSP" and "tag_ch2_selection_strategy" not in explorer:
        explorer["tag_ch2_selection_strategy"] = contract["selection_strategy"]
    if "tag_ch2_legacy_decision_path_enabled" not in explorer:
        explorer["tag_ch2_legacy_decision_path_enabled"] = False
    if ours_endgame_policy_mode not in {"off", "shadow", "active"}:
        raise ValueError("ENDGAME_MODE_INVALID")
    if ours_endgame_policy_mode != "off" and mode != "TWO_STAGE_OURS_ONLINE":
        raise ValueError("OURS_ENDGAME_OURS_ONLY")
    explorer.update({
        "ours_endgame_policy_mode": ours_endgame_policy_mode,
        "ours_endgame_evidence_directory": output_directory,
        "use_sim_time": True,
        "autostart": False,
        "episode_boundary_observation_enabled": True,
        "episode_boundary_episode_id": run_id,
        "episode_boundary_event_topic": "/explore/episode_boundary_event",
    })
    result = {"/frontier_explorer": [_spec(k, explorer[k]) for k in sorted(explorer)]}
    if mode == "ORIGINAL_MRTSP":
        return result

    algorithm_values: dict[str, Any] = {
        "use_sim_time": True,
        "run_id": 1,
        "required_source_revision": source_revision,
        "output_directory": output_directory,
        "raw_costmap_pair_observability_enabled": raw_costmap_pair_observability_enabled,
        "lightweight_raw_cost_currency_enabled": lightweight_raw_cost_currency_enabled,
        "planner_action_name": "/compute_path_to_pose",
        "planner_id": "GridBased",
        "planner_use_start": True,
        "max_candidates": algorithm["max_candidates"],
        "planning_horizon": algorithm["planning_horizon"],
        "query_budget": contract["query_budget"],
        "episode_query_budget": 450,
        "dp_budget": contract["dp_budget"],
        "max_refreezes": 0,
        "phase1_alpha": contract["phase1_alpha"],
        "distance_weight": contract.get("distance_weight", 1.0),
        "sensor_range_m": contract.get("sensor_range_m", 1.5),
        "gain_exponent": contract.get("gain_exponent", 1.0),
        "cost_epsilon": 1.0e-9,
        "corridor_half_width_m": 0.5,
        "occupied_threshold": 65,
        "risk_weight_occupied": 0.4,
        "risk_weight_unknown": 0.2,
        "risk_weight_navigation_cost": 0.4,
        "decision_cycle_duration_s": 24.0,
        "cost_max_age_s": 24.0,
        "risk_max_age_s": 24.0,
        "prepare_timeout_s": 5.0,
        "server_wait_timeout_s": 5.0,
        "query_deadline_s": 10.0,
        "cleanup_timeout_s": 5.0,
        "oracle_query_wait_timeout_s": 16.0,
        "oracle_cleanup_wait_timeout_s": 6.0,
    }
    if mode in FULL_PLANCOST_MODES:
        algorithm_values.update({
            "tag_ch2_selection_strategy": contract["selection_strategy"],
            "candidate_gain_exponent": cge_val,
            "relative_cost_slack": contract["relative_cost_slack"],
            "orientation_weight": contract["orientation_weight"],
            "full_plancost_episode_query_budget": contract["full_plancost_episode_query_budget"],
            "full_plancost_max_decision_requests": contract["full_plancost_max_decision_requests"],
        })
    if os.environ.get("TAG_CH2_V641_REFERENCE"):
        if mode != "FULL_PLANCOST_DA_DIRECTION_V1":
            raise ValueError("V641_METHOD")
        algorithm_values.update(planning_horizon=4, path_tangent=True, reverse_guard=True)
    result["/tag_ch2_online_decision_node"] = [
        _spec(k, algorithm_values[k]) for k in sorted(algorithm_values)
    ]
    return result


def compare_parameters(
    expected: Iterable[ExpectedParameter],
    actual: dict[str, tuple[str, Any]],
    float_tolerance: float = 1.0e-9,
) -> list[dict[str, Any]]:
    results = []
    for item in expected:
        actual_type, actual_value = actual.get(item.name, ("NOT_SET", None))
        matches = actual_type == item.ros_type
        if matches and item.ros_type == "double":
            matches = abs(float(actual_value) - float(item.value)) <= float_tolerance
        elif matches:
            matches = actual_value == item.value
        results.append({
            "name": item.name,
            "expected_type": item.ros_type,
            "actual_type": actual_type,
            "expected_value": item.value,
            "actual_value": actual_value,
            "status": "PASS" if matches else "FAIL",
            "reason": "MATCH" if matches else (
                "MISSING" if actual_type == "NOT_SET" else "TYPE_OR_VALUE_MISMATCH"
            ),
        })
    return results


def validate_parameter_response(requested_names: list[str], returned_values: list[Any]) -> None:
    if not requested_names or len(requested_names) != len(set(requested_names)):
        raise ValueError("PARAMETER_REQUEST_INVALID")
    if len(returned_values) != len(requested_names):
        raise ValueError(f"PARAMETER_RESPONSE_INCOMPLETE:requested={len(requested_names)}:returned={len(returned_values)}")


def _parameter_value(value: Any) -> tuple[str, Any]:
    type_id = int(value.type)
    if type_id == 1:
        return "bool", value.bool_value
    if type_id == 2:
        return "integer", value.integer_value
    if type_id == 3:
        return "double", value.double_value
    if type_id == 4:
        return "string", value.string_value
    return "NOT_SET", None


def read_from_ros(node_name: str, expected: dict[str, list[ExpectedParameter]], timeout_s: float) -> tuple[str, dict[str, Any]]:
    import rclpy
    from rclpy.parameter_client import AsyncParameterClient

    node = rclpy.create_node("tag_ch2_prestart_parameter_gate")
    started = time.monotonic_ns()
    try:
        names = {name for group in expected.values() for item in group for name in [item.name]}
        required_nodes = set(expected)
        payload: dict[str, Any] = {
            "parameter_results": {},
            "node_identities": sorted(required_nodes),
        }
        for target, group in expected.items():
            names = [item.name for item in group]
            validate_parameter_response(names, names)
            client = AsyncParameterClient(node, target)
            if not client.wait_for_services(timeout_sec=timeout_s):
                raise TimeoutError(f"NODE_IDENTITY_OR_PARAMETER_SERVICE_TIMEOUT:{target}")
            future = client.get_parameters([item.name for item in group])
            rclpy.spin_until_future_complete(node, future, timeout_sec=timeout_s)
            if not future.done() or future.exception() is not None:
                raise TimeoutError(f"PARAMETER_READ_TIMEOUT:{target}")
            values = future.result().values
            validate_parameter_response(names, values)
            actual = {item.name: _parameter_value(value) for item, value in zip(group, values)}
            results = compare_parameters(group, actual)
            if len(results) != len(group) or {entry["name"] for entry in results} != set(names):
                raise ValueError(f"PARAMETER_RESPONSE_INCOMPLETE:{target}")
            payload["parameter_results"][target] = results
        flat = [entry for values in payload["parameter_results"].values() for entry in values]
        payload["all_required_parameter_results_present"] = bool(flat) and len(flat) == sum(len(group) for group in expected.values())
        payload["all_expected_names_present"] = payload["all_required_parameter_results_present"]
        payload["all_required_parameters_verified"] = bool(flat) and payload["all_required_parameter_results_present"] and all(entry["status"] == "PASS" for entry in flat)
        payload["status"] = "PASS" if payload["all_required_parameters_verified"] else "FAIL"
        payload["readback_started_monotonic_ns"] = started
        payload["readback_completed_monotonic_ns"] = time.monotonic_ns()
        return ("PASS" if payload["status"] == "PASS" else "FAIL", payload)
    finally:
        node.destroy_node()


def validate_readback_and_write_audit(readback_path: pathlib.Path, audit_path: pathlib.Path,
                                      run_id: str, algorithm_id: str, source_revision: str,
                                      gate_exit_code: int, readiness_only: bool = False) -> int:
    import hashlib
    digest = None
    payload: dict[str, Any] = {}
    errors: list[str] = []
    try:
        raw = readback_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("READBACK_NOT_OBJECT")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"READBACK_INVALID:{type(exc).__name__}:{exc}")
    if gate_exit_code != 0:
        errors.append(f"GATE_EXIT_CODE:{gate_exit_code}")
    for key, expected in (("schema", "tag_ch2_prestart_parameter_readback_v1"),
                          ("run_id", run_id), ("algorithm_id", algorithm_id),
                          ("explorer_source_sha", source_revision), ("status", "PASS")):
        if payload.get(key) != expected:
            errors.append(f"READBACK_FIELD_MISMATCH:{key}")
    if payload.get("all_required_parameters_verified") is not True:
        errors.append("READBACK_NOT_VERIFIED")
    if payload.get("all_required_parameter_results_present") is not True or payload.get("all_expected_names_present") is not True:
        errors.append("READBACK_RESULTS_INCOMPLETE")
    parameter_results = payload.get("parameter_results")
    expected_nodes = {"/frontier_explorer"}
    if algorithm_id != "ORIGINAL_MRTSP":
        expected_nodes.add("/tag_ch2_online_decision_node")
    if not isinstance(parameter_results, dict) or set(parameter_results) != expected_nodes:
        errors.append("READBACK_NODE_SET_INVALID")
    flat_results: list[dict[str, Any]] = []
    names: list[str] = []
    if isinstance(parameter_results, dict):
        for node_name, results in parameter_results.items():
            if not isinstance(results, list) or not results:
                errors.append(f"READBACK_PARAMETER_RESULTS_INVALID:{node_name}")
                continue
            for result in results:
                if not isinstance(result, dict):
                    errors.append(f"READBACK_PARAMETER_ENTRY_INVALID:{node_name}")
                    continue
                required_fields = {
                    "name", "expected_type", "actual_type", "expected_value",
                    "actual_value", "status", "reason",
                }
                if not required_fields.issubset(result):
                    errors.append(f"READBACK_PARAMETER_FIELDS_INCOMPLETE:{node_name}")
                    continue
                flat_results.append(result)
                names.append(f"{node_name}:{result['name']}")
                if result["status"] != "PASS" or result["reason"] != "MATCH":
                    errors.append(f"READBACK_PARAMETER_NOT_PASS:{node_name}:{result['name']}")
                if result["actual_type"] != result["expected_type"]:
                    errors.append(f"READBACK_PARAMETER_TYPE_MISMATCH:{node_name}:{result['name']}")
                elif result["expected_type"] == "double":
                    try:
                        if abs(float(result["actual_value"]) - float(result["expected_value"])) > 1.0e-9:
                            errors.append(f"READBACK_PARAMETER_VALUE_MISMATCH:{node_name}:{result['name']}")
                    except (TypeError, ValueError):
                        errors.append(f"READBACK_PARAMETER_VALUE_INVALID:{node_name}:{result['name']}")
                elif result["actual_value"] != result["expected_value"]:
                    errors.append(f"READBACK_PARAMETER_VALUE_MISMATCH:{node_name}:{result['name']}")
    if algorithm_id == "ORIGINAL_MRTSP":
        actual = {item["name"]: (item["actual_type"], item["actual_value"]) for item in flat_results}
        for name, value in _native_contract().items():
            if actual.get(name) != (_spec(name, value).ros_type, value):
                errors.append(f"ORIGINAL_MRTSP_READBACK_MISMATCH:{name}")
    if len(names) != len(set(names)):
        errors.append("READBACK_PARAMETER_NAMES_DUPLICATED")
    if payload.get("parameter_spec_count") != len(flat_results):
        errors.append("READBACK_PARAMETER_SPEC_COUNT_MISMATCH")
    if payload.get("parameter_spec_count", 0) <= 0:
        errors.append("READBACK_PARAMETER_SPEC_COUNT_INVALID")
    if not flat_results:
        errors.append("READBACK_PARAMETER_RESULTS_EMPTY")
    completed = payload.get("readback_completed_monotonic_ns")
    authorized = time.monotonic_ns() if not errors and not readiness_only else None
    attempted = time.monotonic_ns() if authorized is not None else None
    authorized_ok = bool(authorized is not None and attempted is not None and isinstance(completed, int) and completed < authorized <= attempted)
    if readiness_only:
        if not isinstance(completed, int) or not 0 < completed < time.monotonic_ns():
            errors.append("READBACK_TIME_INVALID")
    elif not authorized_ok:
        errors.append("START_TIME_ORDER_INVALID")
    audit = {
        "schema": "tag_ch2_prestart_start_gate_audit_v2",
        "run_id": run_id, "algorithm_id": algorithm_id, "explorer_source_sha": source_revision,
        "readback_result_path": str(readback_path), "readback_result_sha256": digest,
        "readback_completed_monotonic_ns": completed,
        "start_authorized_monotonic_ns": authorized,
        "start_attempted_monotonic_ns": attempted,
        "readback_preceded_authorization": bool(isinstance(completed, int) and authorized is not None and completed < authorized),
        "authorization_preceded_start": bool(authorized is not None and attempted is not None and authorized <= attempted),
        "readback_preceded_start": authorized_ok,
        "parameter_gate_exit_code": gate_exit_code,
        "gate_status": "PASS" if not errors else "FAIL",
        "start_authorized": authorized_ok and not errors,
        "validation_errors": errors,
    }
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if not errors else 1


def validate_start_gate_audit(audit_path: pathlib.Path, readback_path: pathlib.Path,
                              run_id: str, algorithm_id: str, source_revision: str, readiness_only: bool = False) -> int:
    import hashlib
    errors: list[str] = []
    try:
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        readback_digest = hashlib.sha256(readback_path.read_bytes()).hexdigest()
    except Exception as exc:  # noqa: BLE001
        return 1
    if not isinstance(audit, dict):
        return 1
    for key, expected in (("schema", "tag_ch2_prestart_start_gate_audit_v2"),
                          ("run_id", run_id), ("algorithm_id", algorithm_id),
                          ("explorer_source_sha", source_revision),
                          ("readback_result_sha256", readback_digest),
                          ("gate_status", "PASS"), ("start_authorized", not readiness_only)):
        if audit.get(key) != expected:
            errors.append(f"AUDIT_FIELD_MISMATCH:{key}")
    completed = audit.get("readback_completed_monotonic_ns")
    authorized = audit.get("start_authorized_monotonic_ns")
    attempted = audit.get("start_attempted_monotonic_ns")
    if readiness_only:
        return 0 if (not errors and authorized is None and attempted is None
                     and audit.get("start_authorized") is False
                     and audit.get("readback_preceded_start") is False
                     and isinstance(completed, int) and 0 < completed < time.monotonic_ns()) else 1
    if not (isinstance(completed, int) and isinstance(authorized, int) and isinstance(attempted, int)
            and completed < authorized <= attempted):
        errors.append("AUDIT_TIME_ORDER_INVALID")
    if audit.get("readback_preceded_start") is not True:
        errors.append("AUDIT_READBACK_PRECEDENCE_INVALID")
    return 0 if not errors else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--readiness-only", action="store_true")
    parser.add_argument("--mode", required=True, choices=list(MODE_CONTRACTS))
    parser.add_argument("--explorer-yaml", type=pathlib.Path)
    parser.add_argument("--e2-configuration", type=pathlib.Path)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output-directory")
    parser.add_argument("--output", type=pathlib.Path)
    parser.add_argument("--timeout-s", type=float, default=15.0)
    parser.add_argument("--validate-readback", action="store_true")
    parser.add_argument("--validate-audit", action="store_true")
    parser.add_argument("--readback", type=pathlib.Path)
    parser.add_argument("--audit", type=pathlib.Path)
    parser.add_argument("--gate-exit-code", type=int, default=0)
    parser.add_argument("--raw-costmap-pair-observability", action="store_true")
    parser.add_argument("--lightweight-raw-cost-currency", action="store_true")
    parser.add_argument("--ours-endgame-policy-mode", default="off")
    parser.add_argument("--candidate-gain-exponent", type=float, default=0.0)
    args = parser.parse_args()
    if args.validate_readback:
        if args.readback is None or args.audit is None:
            raise SystemExit("VALIDATION_OUTPUTS_REQUIRED")
        return validate_readback_and_write_audit(args.readback, args.audit, args.run_id, args.mode,
                                                 args.source_revision, args.gate_exit_code, args.readiness_only)
    if args.validate_audit:
        if args.readback is None or args.audit is None:
            raise SystemExit("VALIDATION_OUTPUTS_REQUIRED")
        return validate_start_gate_audit(args.audit, args.readback, args.run_id, args.mode,
                                         args.source_revision, args.readiness_only)
    required = {
        "--explorer-yaml": args.explorer_yaml,
        "--e2-configuration": args.e2_configuration,
        "--output-directory": args.output_directory,
        "--output": args.output,
    }
    missing = [name for name, value in required.items() if value is None]
    if missing:
        raise SystemExit("NORMAL_READBACK_ARGUMENTS_REQUIRED:" + ",".join(missing))
    expected = None
    try:
        expected = expected_parameters(args.mode, args.explorer_yaml, args.e2_configuration,
                                       args.source_revision, args.run_id, args.output_directory,
                                       args.raw_costmap_pair_observability,
                                       args.lightweight_raw_cost_currency, args.ours_endgame_policy_mode,
                                       args.candidate_gain_exponent)
        import rclpy
        rclpy.init()
        try:
            status, payload = read_from_ros("/frontier_explorer", expected, args.timeout_s)
        finally:
            rclpy.shutdown()
    except Exception as exc:  # noqa: BLE001 - persist the actual gate failure
        payload = {
            "status": "FAIL",
            "all_required_parameters_verified": False,
            "error": f"{type(exc).__name__}:{exc}",
            "readback_started_monotonic_ns": time.monotonic_ns(),
            "readback_completed_monotonic_ns": time.monotonic_ns(),
            "node_identities": sorted(expected or {}),
        }
        status = "FAIL"
    payload.update({
        "schema": "tag_ch2_prestart_parameter_readback_v1",
        "run_id": args.run_id,
        "algorithm_id": args.mode,
        "explorer_source_sha": args.source_revision,
        "parameter_spec_count": sum(len(group) for group in (expected or {}).values()),
    })
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(status)
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
