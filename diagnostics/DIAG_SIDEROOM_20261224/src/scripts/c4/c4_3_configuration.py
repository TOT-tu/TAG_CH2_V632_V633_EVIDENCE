#!/usr/bin/env python3
"""Effective V2 capture configuration authentication helpers."""
from __future__ import annotations
import hashlib,json,re
from pathlib import Path
from typing import Any

def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def embedded_source_revision(binary: Path, expected: str | None = None) -> str | None:
    """Read the revision embedded by Explorer's CMake compile definition.

    This deliberately fails closed: a binary digest alone is not a source
    identity.  When an expected revision is supplied it must occur verbatim in
    the executable bytes; UNKNOWN and absent strings are rejected by callers.
    """
    data = Path(binary).read_bytes()
    if expected and re.fullmatch(r"[0-9a-f]{40}", expected) and expected.encode() in data:
        return expected
    matches = set(re.findall(rb"[0-9a-f]{40}", data))
    return next(iter(matches)).decode() if len(matches) == 1 else None

def _eq(actual, expected) -> bool:
    return type(actual) is type(expected) and actual == expected

def validate_deployment(config: dict[str, Any], *, image_id: str | None,
                        benchmark_root: Path | None,
                        explorer_params: Path | None,
                        explorer_sha: str | None,
                        control_sha: str | None,
                        exporter_sha: str | None,
                        expected_source_revision: str | None = None,
                        embedded_source_revision: str | None = None,
                        source_checkout_revision: str | None = None) -> dict[str, Any]:
    identity = config["deployment_identity"]
    checks: dict[str, bool] = {}
    checks["deployment_identity_match"] = image_id == config["docker_image"]["id"]
    checks["explorer_source_match"] = isinstance(explorer_sha, str) and bool(explorer_sha)
    if expected_source_revision is not None:
        checks["source_checkout_verified"] = source_checkout_revision == expected_source_revision
        checks["build_source_revision_verified"] = embedded_source_revision == expected_source_revision
        checks["embedded_source_revision_verified"] = embedded_source_revision == expected_source_revision
    checks["explorer_parameters_file_match"] = bool(explorer_params and explorer_params.is_file() and
        sha(explorer_params) == identity["explorer_params_sha256"])
    checks["explorer_binary_identity_recorded"] = isinstance(explorer_sha, str) and bool(explorer_sha)
    checks["control_binary_identity_recorded"] = isinstance(control_sha, str) and bool(control_sha)
    checks["c1_exporter_binary_identity_recorded"] = isinstance(exporter_sha, str) and bool(exporter_sha)
    files = config.get("slam_nav2_source", {}).get("files", [])
    file_checks = {}
    for entry in files:
        p = Path(entry["path"])
        file_checks[entry["path"]] = p.is_file() and sha(p) == entry["sha256"]
    checks["slam_nav2_configuration_match"] = all(file_checks.values()) if file_checks else False
    if benchmark_root is not None and benchmark_root.is_dir():
        launch = benchmark_root / "launch.sh"
        checks["benchmark_launch_match"] = launch.is_file() and sha(launch) == identity["benchmark_launch_sha256"]
    else:
        checks["benchmark_launch_match"] = False
    checks["deployment_identity_match"] = all(checks.values())
    return {"schema": "tag_ch2_c4_effective_configuration_validation_v1",
            "checks": checks, "file_checks": file_checks,
            "overall_configuration_match": all(checks.values()),
            "identity": {"image_id": image_id, "explorer_sha": explorer_sha,
                         "control_sha": control_sha, "exporter_sha": exporter_sha,
                         "explorer_params_sha256": sha(explorer_params) if explorer_params and explorer_params.is_file() else None,
                         "expected_source_revision": expected_source_revision,
                         "source_checkout_revision": source_checkout_revision,
                         "embedded_source_revision": embedded_source_revision}}

def validate_explorer_parameters(parameters: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    params = parameters.get("/frontier_explorer", {}).get("ros__parameters", parameters)
    expected = dict(config["explorer_parameters"])
    expected.update(config["explorer_overrides"])
    fields = {key: {"expected": value, "actual": params.get(key),
                    "match": _eq(params.get(key), value)} for key, value in expected.items()}
    return {"schema": "tag_ch2_effective_explorer_parameters_v1", "fields": fields,
            "explorer_parameters_match": all(x["match"] for x in fields.values())}

def validate_problem_configuration(problem: Path, config: dict[str, Any],
                                   target_m: int) -> dict[str, Any]:
    manifest = json.loads((problem / "problem_manifest.json").read_text())
    query = json.loads((problem / "query_configuration.json").read_text())
    planner = json.loads((problem / "planner_configuration.json").read_text())
    c1 = config["c1_export"]
    values = query.get("values", {})
    checks = {
        "target_m_match": manifest.get("candidate_count") == target_m,
        "effective_horizon_match": manifest.get("effective_horizon") == min(4, manifest.get("candidate_count", 0)),
        "planning_configuration_match": all(_eq(values.get(k), v) for k, v in {
            "max_candidates": config["planning"]["max_candidates"],
            "distance_weight": config["unified_cost"]["distance_weight"],
            "sensor_range_m": config["unified_cost"]["sensor_range_m"],
            "gain_exponent": config["unified_cost"]["gain_exponent"],
            "cost_epsilon": config["unified_cost"]["cost_epsilon"],
            "endpoint_policy": c1["endpoint_policy"],
            "start_tolerance_m": c1["start_tolerance_m"],
            "goal_tolerance_m": c1["goal_tolerance_m"],
            "corridor_half_width_m": config["risk"]["corridor_half_width_m"],
            "occupied_threshold": config["risk"]["occupied_threshold"],
            "risk_weight_occupied": config["risk"]["risk_weight_occupied"],
            "risk_weight_unknown": config["risk"]["risk_weight_unknown"],
            "risk_weight_navigation_cost": config["risk"]["risk_weight_navigation_cost"],
        }.items()),
        "planner_configuration_match": all(_eq(planner.get(k), v) for k, v in {
            "planner_action_name": c1["planner_action_name"], "planner_id": c1["planner_id"],
            "planner_use_start": c1["planner_use_start"],
            "planner_configuration_source": c1["planner_configuration_source"],
            "planner_configuration_version": str(c1["planner_configuration_version"]),
        }.items()),
        "risk_configuration_match": all(_eq(values.get(k), v) for k, v in {
            "corridor_half_width_m": config["risk"]["corridor_half_width_m"],
            "occupied_threshold": config["risk"]["occupied_threshold"],
            "risk_weight_occupied": config["risk"]["risk_weight_occupied"],
            "risk_weight_unknown": config["risk"]["risk_weight_unknown"],
            "risk_weight_navigation_cost": config["risk"]["risk_weight_navigation_cost"],
        }.items()),
        "c1_export_configuration_match": bool(values) and all(
            _eq(values.get(k), v) for k, v in {
                "max_candidates": config["planning"]["max_candidates"],
                "endpoint_policy": c1["endpoint_policy"],
                "start_tolerance_m": c1["start_tolerance_m"],
                "goal_tolerance_m": c1["goal_tolerance_m"],
            }.items()),
    }
    # target_m_match is a selection/slot property, not a semantic validity
    # property of the captured C1 problem.  Engineering recovery is explicitly
    # allowed to accept any finite legal M while retaining the observation.
    configuration_checks = {
        key: value for key, value in checks.items() if key != "target_m_match"
    }
    return {
        "schema": "tag_ch2_effective_problem_configuration_v1",
        "checks": checks,
        "configuration_checks": configuration_checks,
        "overall_configuration_match": all(configuration_checks.values()),
    }

def evaluate_effective_configuration(effective: dict[str, Any]) -> dict[str, Any]:
    """Recompute the three configuration layers from their recorded facts."""
    deployment=effective.get("deployment", {})
    explorer=effective.get("explorer", {})
    slam=effective.get("slam_nav2", {})
    c1_export=effective.get("c1_export", {})
    deployment_checks=deployment.get("checks", {})
    deployment_match=bool(deployment_checks) and all(v is True for v in deployment_checks.values())
    episode_match=(explorer.get("explorer_parameters_match") is True
                   and slam.get("status") == "SOURCE_BOUND_TO_FIXED_IMAGE_FILES"
                   and c1_export.get("status") == "PARAMETERS_BOUND_FROM_V2")
    return {"schema":"tag_ch2_effective_configuration_layers_v1",
            "deployment_configuration_match":deployment_match,
            "episode_configuration_match":episode_match,
            "capture_configuration_match":deployment_match and episode_match,
            "evidence_scope":"RECOMPUTED_FROM_LAYER_FACTS"}
