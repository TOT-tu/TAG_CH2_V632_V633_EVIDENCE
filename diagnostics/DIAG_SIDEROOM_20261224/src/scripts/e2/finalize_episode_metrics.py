#!/usr/bin/env python3
"""Finalize raw Episode metrics without replacing runner or analyzer status."""
from __future__ import annotations
import argparse
import json
import os
import re
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/e1"))
from analyze_e1_runtime import analyze
from oracle_evidence import verify as verify_oracle
from scripts.e2.collect_episode_metrics import validate_completion_crosscheck
from scripts.e2.multistart_contract import identity_contract_error, resolve_scene_start, verify_episode_identity


def _exit_code(path: Path):
    if not path.is_file():
        return None, "RUNNER_EXIT_STATUS_MISSING"
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return None, "RUNNER_EXIT_STATUS_INVALID"
    for key in ("runner_exit_code", "exit_code", "returncode"):
        if key in value:
            try:
                return int(value[key]), None
            except (TypeError, ValueError):
                return None, "RUNNER_EXIT_STATUS_INVALID"
    return None, "RUNNER_EXIT_STATUS_MISSING"


def parse_runner_cleanup_status(path: Path, *, algorithm_id: str | None = None, skip_tag_ch2: bool = False) -> dict:
    """Parse the runner's key/value cleanup summary, never substring PASS."""
    if not path.is_file():
        return {"status": "NOT_VERIFIED", "missing_or_invalid_fields": ["cleanup_file"]}
    values = {}
    unconfirmed = []
    terminated = 0
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        if line == "PROCESS_TERMINATED":
            terminated += 1
        if "UNCONFIRMED" in line or "NOT_VERIFIED" in line:
            unconfirmed.append(line)
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    required = {"application_stop": "CONFIRMED", "explorer_stop_exit": "0",
                "start_request_state": "SENT_CONFIRMED"}
    missing = [key for key, expected in required.items() if values.get(key) != expected]
    roles = ["explorer_process", "explorer_launch", "benchmark_process", "metrics_collector", "control_session"]
    if not skip_tag_ch2:
        roles += ["tag_ch2_process", "tag_ch2_launch"]
    role_status = {role: values.get("cleanup_" + role) for role in roles}
    missing_roles = [role for role, status in role_status.items() if status is None or status == "CLEANUP_IDENTITY_MISSING"]
    unconfirmed_roles = [role for role, status in role_status.items() if status not in ("CONFIRMED",)] if not skip_tag_ch2 else []
    missing.extend("cleanup_role:" + role for role in missing_roles)
    missing.extend("cleanup_unconfirmed:" + role for role in unconfirmed_roles if role not in missing_roles)
    oracle = values.get("oracle_cleanup")
    if skip_tag_ch2:
        if oracle not in (None, "NOT_APPLICABLE"):
            missing.append("oracle_cleanup")
    elif oracle != "CONFIRMED":
        missing.append("oracle_cleanup")
    if unconfirmed:
        missing.append("unconfirmed_cleanup")
    not_applicable = ["tag_ch2_process", "tag_ch2_launch"] if skip_tag_ch2 else []
    confirmed_roles = [role for role, status in role_status.items() if status == "CONFIRMED"]
    return {"status": "PASS" if not missing else "FAIL", "algorithm_id": algorithm_id,
            "expected_cleanup_roles": roles, "confirmed_cleanup_roles": confirmed_roles,
            "not_applicable_roles": not_applicable, "unconfirmed_cleanup_roles": unconfirmed_roles,
            "missing_cleanup_roles": missing_roles, "fields": values,
            "terminated_process_records": terminated,
            "missing_or_invalid_fields": sorted(set(missing)), "unconfirmed": unconfirmed}


def validate_raw_boundary_events(path: Path, episode_id: str) -> tuple[list[dict], list[str]]:
    if not path.is_file():
        return [], ["RAW_BOUNDARY_EVENTS_MISSING"]
    events, reasons = [], []
    try:
        for line_no, line in enumerate(path.read_text().splitlines(), 1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError("not_object")
            events.append(value)
    except (OSError, ValueError, json.JSONDecodeError):
        return [], ["RAW_BOUNDARY_EVENTS_INVALID"]
    end_event = "OURS_SATISFICING_STOP" if any(e.get("event") == "OURS_SATISFICING_STOP" for e in events) else "FRONTIER_EXHAUSTED"
    allowed = ("EXPLORATION_STARTED", end_event, "RETURN_SUCCEEDED")
    if len(events) != 3:
        reasons.append("RAW_BOUNDARY_EVENTS_INCOMPLETE")
    if any(event.get("schema") != "tag_ch2_episode_boundary_event_v1" for event in events):
        reasons.append("RAW_BOUNDARY_EVENT_SCHEMA_INVALID")
    if any(event.get("episode_id") != episode_id for event in events):
        reasons.append("RAW_BOUNDARY_EVENT_EPISODE_MISMATCH")
    if [event.get("event") for event in events] != list(allowed):
        reasons.append("RAW_BOUNDARY_EVENT_ORDER_INVALID")
    if any(not isinstance(event.get("event_seq"), int) or event["event_seq"] <= 0 or
           not isinstance(event.get("sim_time_ns"), int) or event["sim_time_ns"] <= 0
           for event in events):
        reasons.append("RAW_BOUNDARY_EVENT_TIME_OR_SEQUENCE_INVALID")
    if any(events[i]["sim_time_ns"] > events[i + 1]["sim_time_ns"] for i in range(len(events) - 1)):
        reasons.append("RAW_BOUNDARY_EVENT_TIME_ORDER_INVALID")
    ret = next((event for event in events if event.get("event") == "RETURN_SUCCEEDED"), None)
    if ret is None or not (isinstance(ret.get("goal_uuid"), str) and re.fullmatch(r"[0-9a-fA-F]{32}", ret["goal_uuid"])):
        reasons.append("RAW_RETURN_UUID_INVALID")
    if ret is None or not isinstance(ret.get("dispatch_id"), int) or ret["dispatch_id"] <= 0:
        reasons.append("RAW_RETURN_DISPATCH_INVALID")
    if ret is None or ret.get("terminal_status") != 4:
        reasons.append("RAW_RETURN_TERMINAL_INVALID")
    return events, sorted(set(reasons))


def validate_boundary_associations(path: Path, episode_id: str, events: list[dict], metrics: dict) -> list[str]:
    if not path.is_file():
        return ["BOUNDARY_ASSOCIATIONS_MISSING"]
    try:
        associations = json.loads(path.read_text())
    except (OSError, ValueError):
        return ["BOUNDARY_ASSOCIATIONS_INVALID"]
    if not isinstance(associations, list) or len(associations) != len(events):
        return ["BOUNDARY_ASSOCIATIONS_INCOMPLETE"]
    reasons = []
    expected_ids = [f"{episode_id}:{event.get('event_seq')}" for event in events]
    if [item.get("event_id") for item in associations] != expected_ids:
        reasons.append("BOUNDARY_ASSOCIATION_EVENT_ID_MISMATCH")
    if any(item.get("association_status") != "PASS" for item in associations):
        reasons.append("BOUNDARY_ASSOCIATION_NOT_PASS")
    required = ("event_id", "event", "source_sim_time_ns", "left_odom_stamp_ns",
                "right_odom_stamp_ns", "left_cumulative_distance_m", "right_cumulative_distance_m",
                "associated_distance_m", "interpolation_ratio", "association_status")
    distances = []
    for item in associations:
        if any(key not in item for key in required):
            reasons.append("BOUNDARY_ASSOCIATION_NUMERIC_FIELDS_MISSING")
            continue
        try:
            values = [float(item[key]) for key in ("left_cumulative_distance_m", "right_cumulative_distance_m", "associated_distance_m", "interpolation_ratio")]
            stamps = [int(item[key]) for key in ("source_sim_time_ns", "left_odom_stamp_ns", "right_odom_stamp_ns")]
            if any(not __import__('math').isfinite(value) for value in values) or any(value < 0 for value in values[:3]):
                raise ValueError("non_finite_or_negative")
            if not 0.0 <= values[3] <= 1.0 or stamps[1] > stamps[2]:
                raise ValueError("range_or_stamp")
            expected = values[0] + values[3] * (values[1] - values[0])
            if abs(expected - values[2]) > 1e-6:
                reasons.append("BOUNDARY_ASSOCIATION_INTERPOLATION_MISMATCH")
            distances.append(values[2])
        except (TypeError, ValueError, OverflowError):
            reasons.append("BOUNDARY_ASSOCIATION_NUMERIC_INVALID")
    if len(distances) == 3 and not (distances[0] <= distances[1] <= distances[2]):
        reasons.append("BOUNDARY_ASSOCIATION_DISTANCE_NOT_MONOTONIC")
    if len(distances) == 3 and metrics.get("distance_measurement_status") == "PASS":
        expected_metrics = (distances[1] - distances[0], distances[2] - distances[1], distances[2] - distances[0])
        actual_metrics = (metrics.get("explore_distance_m"), metrics.get("return_distance_m"), metrics.get("total_distance_m"))
        try:
            if any(not isinstance(value, (int, float)) or not __import__('math').isfinite(float(value)) for value in actual_metrics):
                raise ValueError("derived_distance_invalid")
            if any(abs(float(actual) - expected) > 1e-6 for actual, expected in zip(actual_metrics, expected_metrics)):
                reasons.append("BOUNDARY_DERIVED_DISTANCE_MISMATCH")
        except (TypeError, ValueError, OverflowError):
            reasons.append("BOUNDARY_DERIVED_DISTANCE_INVALID")
    derived = metrics.get("associations")
    if isinstance(derived, list) and len(derived) == len(associations):
        for raw, item in zip(associations, derived):
            if raw.get("event_id") != item.get("event_id") or raw.get("association_status") != item.get("association_status"):
                reasons.append("BOUNDARY_ASSOCIATION_DERIVED_MISMATCH")
                break
    return sorted(set(reasons))


def validate_episode_identity_for_metrics(root: Path, request: dict) -> dict:
    scene = request.get("scene_id", "bookstore")
    start_name = request.get("start_name", "S0")
    new_identity_required = (scene != "bookstore" or start_name not in ("S0", "S1") or
                             bool(request.get("identity_sha256") or request.get("plan_key")))
    path = root / "identity_manifest.json"
    if not path.is_file():
        return {
            "status": "FAIL" if new_identity_required else "NOT_PRESENT_LEGACY",
            "reason": "IDENTITY_MANIFEST_MISSING" if new_identity_required else None,
        }
    try:
        identity = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "FAIL", "reason": "IDENTITY_MANIFEST_INVALID"}
    if not verify_episode_identity(identity):
        return {"status": "FAIL", "reason": "IDENTITY_DIGEST_INVALID"}
    error = identity_contract_error(identity)
    if error:
        return {"status": "FAIL", "reason": error}
    world_root = Path(os.environ.get(
        "TAG_CH2_BENCHMARK_WORLDS",
        "/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds"))
    try:
        resolved = resolve_scene_start(ROOT, scene, identity.get("start_alias", ""),
                                       world_root=world_root)
    except (OSError, ValueError) as exc:
        return {"status": "FAIL", "reason": "SCENE_START_RESOLUTION_FAILED",
                "detail": str(exc)}
    for key in ("scene_id", "start_alias", "start_name", "start_pose_world",
                "start_pose_sha256", "start_config_sha256",
                "roi_definition_sha256", "world_sha256"):
        if identity.get(key) != resolved.get(key):
            return {"status": "FAIL", "reason": "SCENE_START_RESOURCE_MISMATCH",
                    "mismatched_field": key}
    comparisons = {
        "scene_id": scene,
        "start_name": start_name,
        "start_alias": request.get("start_alias"),
        "episode_id": request.get("episode_id"),
        "algorithm_id": request.get("algorithm_id"),
        "repetition": request.get("repetition"),
        "seed": request.get("seed_recorded"),
        "plan_key": request.get("plan_key"),
        "world_sha256": request.get("scene_sha256"),
        "identity_sha256": request.get("identity_sha256"),
    }
    mismatches = [key for key, expected in comparisons.items()
                  if expected is None or identity.get(key) != expected]
    required = ("start_pose_world", "start_pose_sha256", "start_config_sha256",
                "roi_definition_sha256", "world_sha256", "seed_applied_to_simulator")
    missing = [key for key in required if key not in identity]
    if missing:
        return {"status": "FAIL", "reason": "IDENTITY_FIELDS_MISSING", "missing": missing}
    if mismatches:
        return {"status": "FAIL", "reason": "IDENTITY_BINDING_MISMATCH",
                "mismatched_fields": mismatches}
    return {
        "status": "PASS",
        "identity_sha256": identity["identity_sha256"],
        "scene_id": identity["scene_id"],
        "start_alias": identity["start_alias"],
        "start_name": identity["start_name"],
        "start_pose_world": identity["start_pose_world"],
        "start_config_sha256": identity["start_config_sha256"],
        "roi_definition_sha256": identity["roi_definition_sha256"],
        "world_sha256": identity["world_sha256"],
        "plan_key": identity["plan_key"],
        "seed_applied_to_simulator": identity["seed_applied_to_simulator"],
    }


def finalize_episode(root: Path, output: Path) -> dict:
    request_path = root / "episode_request.json"
    metrics_path = root / "metrics" / "episode_interval_metrics.json"
    events_path = root / "metrics" / "episode_boundary_events.jsonl"
    collector_status_path = root / "metrics" / "collector_status.json"
    runner_path = root / "runner_invocation_status.json"
    cleanup_path = root / "process_cleanup_summary.txt"
    reasons = []
    if not all(path.is_file() for path in (request_path, metrics_path, events_path, collector_status_path)):
        reasons.append("COLLECTOR_EVIDENCE_MISSING")
    request = json.loads(request_path.read_text()) if request_path.is_file() else {}
    metrics = json.loads(metrics_path.read_text()) if metrics_path.is_file() else {}
    collector = json.loads(collector_status_path.read_text()) if collector_status_path.is_file() else {}
    episode_id = request.get("episode_id")
    if request.get("status") in ("PREFLIGHT_ONLY", "READINESS_ONLY"):
        reasons.append("NON_EXECUTION_REQUEST")
    identity_validation = validate_episode_identity_for_metrics(root, request)
    if identity_validation["status"] == "FAIL":
        reasons.append(identity_validation.get("reason", "IDENTITY_VALIDATION_FAILED"))
    if episode_id != metrics.get("episode_id"):
        reasons.append("EPISODE_IDENTITY_MISMATCH")
    raw_events, raw_event_reasons = validate_raw_boundary_events(events_path, episode_id)
    reasons.extend(raw_event_reasons)
    association_reasons = validate_boundary_associations(root / "metrics" / "episode_boundary_associations.json", episode_id, raw_events, metrics)
    reasons.extend(association_reasons)
    analysis = analyze(root, expected_run_id=episode_id) if (root / "frontier_explorer.log").is_file() or (root / "explorer.log").is_file() else {}
    completion = analysis.get("episode_completion", {})
    evidence_quality = analysis.get("evidence_quality", {})
    if evidence_quality.get("state") == "EVIDENCE_DEGRADED":
        reasons.append("EVIDENCE_DEGRADED")
    crosscheck = validate_completion_crosscheck(metrics, analysis)
    if crosscheck["status"] != "PASS":
        reasons.append("RETURN_IDENTITY_MISMATCH")
    runner_exit, runner_exit_reason = _exit_code(runner_path)
    if runner_exit_reason:
        reasons.append(runner_exit_reason)
    if runner_exit != 0:
        reasons.append("RUNNER_NONZERO_EXIT")
    collector_ok = collector.get("status") == "PASS" and collector.get("shutdown_observed") is True
    if not collector_ok:
        reasons.append("COLLECTOR_FINALIZATION_NOT_CONFIRMED")
    skip_tag_ch2 = request.get("algorithm_id") == "ORIGINAL_MRTSP"
    cleanup_validation = parse_runner_cleanup_status(cleanup_path, algorithm_id=request.get("algorithm_id"), skip_tag_ch2=skip_tag_ch2)
    cleanup_ok = cleanup_validation["status"] == "PASS"
    if str(request.get("algorithm_id")).startswith("FULL_PLANCOST_"):
        fields = cleanup_validation.get("fields", {})
        reason = verify_oracle(root, episode_id, fields.get("start_request_state"),
                               fields.get("oracle_before", "UNKNOWN"))
        if reason == "OK" and (fields.get("oracle_reason") != "OK" or fields.get("oracle_cleanup") != "CONFIRMED"):
            reason = "SUMMARY_MISMATCH"
        cleanup_validation["oracle_recheck"] = reason
        if reason != "OK":
            reasons.append("ORACLE_" + reason)
            cleanup_ok = False
    if not cleanup_ok:
        reasons.append("CLEANUP_NOT_CONFIRMED")
    if raw_events and not raw_event_reasons:
        ret = raw_events[-1]
        if ret.get("goal_uuid", "").lower() != str(metrics.get("return_goal_uuid", "")).lower():
            reasons.append("RAW_DERIVED_UUID_MISMATCH")
        if ret.get("dispatch_id") != metrics.get("return_dispatch_id"):
            reasons.append("RAW_DERIVED_DISPATCH_MISMATCH")
        if metrics.get("source_event_ids") and metrics["source_event_ids"] != [f"{episode_id}:{e.get('event_seq')}" for e in raw_events]:
            reasons.append("RAW_DERIVED_EVENT_ID_MISMATCH")
        if metrics.get("total_time_s") != "NOT_MEASURED":
            expected_total = (raw_events[-1]["sim_time_ns"] - raw_events[0]["sim_time_ns"]) / 1e9
            if abs(float(metrics.get("total_time_s", -1)) - expected_total) > 1e-6:
                reasons.append("RAW_DERIVED_TIME_MISMATCH")
    time_status = metrics.get("time_measurement_status", "NOT_MEASURED")
    distance_status = metrics.get("distance_measurement_status", "NOT_MEASURED")
    admitted = not reasons and completion.get("episode_complete") is True and completion.get("return_success") is True and completion.get("termination_confidence") == "CONFIRMED" and time_status == "PASS" and distance_status == "PASS"
    result = {
        "schema": "tag_ch2_episode_metric_admission_v1", "episode_id": episode_id,
        "runner_exit_code": runner_exit, "collector_status": collector.get("status", "NOT_MEASURED"),
        "raw_time_measurement_status": time_status, "raw_distance_measurement_status": distance_status,
        "analyzer_episode_complete": completion.get("episode_complete") is True,
        "analyzer_return_success": completion.get("return_success") is True,
        "analyzer_return_goal_uuid": completion.get("return_goal_uuid"),
        "analyzer_return_dispatch_id": completion.get("return_goal_dispatch_id"),
        "collector_return_goal_uuid": metrics.get("return_goal_uuid"),
        "collector_return_dispatch_id": metrics.get("return_dispatch_id"),
        "return_identity_crosscheck": crosscheck, "completion_validation": completion,
        "start_identity_validation": identity_validation,
        "evidence_quality": evidence_quality,
        "cleanup_validation": {"collector_closed": collector_ok, "process_cleanup_pass": cleanup_ok,
                                "parsed": cleanup_validation},
        "raw_boundary_event_validation": {"status": "PASS" if not raw_event_reasons else "FAIL",
                                           "event_count": len(raw_events), "reasons": raw_event_reasons,
                                           "association_reasons": association_reasons},
        "metric_admission_status": "PASS" if admitted else "NOT_ADMITTED",
        "episode_final_admission": "PASS" if admitted else "NOT_GRANTED",
        "rejection_reasons": sorted(set(reasons)),
        "raw_metrics": metrics,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--episode-root", type=Path, required=True); parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = finalize_episode(args.episode_root, args.output)
    print(json.dumps({"metric_admission_status": result["metric_admission_status"], "rejection_reasons": result["rejection_reasons"]}, sort_keys=True))
    raise SystemExit(0 if result["metric_admission_status"] == "PASS" else 2)


if __name__ == "__main__":
    main()
