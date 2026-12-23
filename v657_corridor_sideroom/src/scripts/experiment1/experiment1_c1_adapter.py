#!/usr/bin/env python3
"""Adapt strict historical C1 exports into Experiment 1 selection records.

The adapter is deliberately read-only.  It calls the repository's strict C1
reader first, then binds the C1 identity to the original capture event and
runtime configuration.  It never infers an Episode from a Problem ID or a
filesystem name and never manufactures a C1 PASS flag.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "c2"), str(ROOT / "scripts" / "verification")]

from c1_problem_reader import plain, read_c1_problem  # noqa: E402
import validate_c1_problem as c1  # noqa: E402

from experiment1_capture_chain import (  # noqa: E402
    expected_edges, load_config, scene_preflight, validate_runtime_scene_identity,
)


class AdapterError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _json(path: Path) -> Any:
    try:
        return c1.strict_json(Path(path))
    except Exception as error:
        raise AdapterError(f"INVALID_METADATA_JSON:{path}:{error}") from error


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise AdapterError(f"MISSING_METADATA_FIELD:{field}")
    return value


def _same(actual: Any, expected: Any, field: str) -> None:
    if str(actual) != str(expected):
        raise AdapterError(f"C1_METADATA_IDENTITY_MISMATCH:{field}")


def _find_event(events_path: Path, problem_id: str) -> tuple[dict[str, Any], int, str]:
    if not events_path.is_file():
        raise AdapterError("HISTORICAL_C1_CAPTURE_EVENTS_UNAVAILABLE")
    matches: list[tuple[dict[str, Any], int, str]] = []
    for line_number, line in enumerate(events_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as error:
            raise AdapterError(f"MALFORMED_CAPTURE_EVENT:{line_number}:{error}") from error
        if event.get("problem_id") == problem_id:
            canonical = json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            matches.append((event, line_number, hashlib.sha256(canonical).hexdigest()))
    if len(matches) != 1:
        raise AdapterError("CAPTURE_EVENT_PROBLEM_ID_NOT_UNIQUE")
    return matches[0]


def _validate_scene(scene: str, config: dict[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    try:
        preflight = scene_preflight(scene, config)
    except Exception as error:
        raise AdapterError(f"SCENE_ID_NOT_ACCEPTED:{error}") from error
    if (config.get("configuration_family") == "TAG_CH2_EXPERIMENT1_BATCH_C1_CAPTURE_V1" or
            any(key in runtime for key in ("requested_scene", "runtime_scene", "world_sha256"))):
        try:
            runtime_scene = validate_runtime_scene_identity(scene, config, runtime)
        except ValueError as error:
            raise AdapterError(f"SCENE_RUNTIME_IDENTITY_INVALID:{error}") from error
        if runtime_scene["status"] != "PASS":
            raise AdapterError("SCENE_RUNTIME_IDENTITY_NOT_VERIFIED")
    else:
        runtime_scene = {"status": "NOT_APPLICABLE", "evidence_scope": "LEGACY_BOOKSTORE_RECORD"}
    if preflight["status"] == "PASS":
        return {**preflight, "runtime_scene_identity": runtime_scene}

    # The real runner executes in a container where the frozen configuration's
    # host paths are intentionally not mounted.  In that deployment, accept
    # the scene only when the runtime identity gate independently verified the
    # actual container paths and their frozen SHA-256 values.  Missing paths
    # alone never qualify; this fallback is bound to the saved PASS gate.
    deployment = runtime.get("deployment_configuration_validation", {})
    checks = deployment.get("checks", {}) if isinstance(deployment, dict) else {}
    entry = config["scenes"][scene]
    world_check = checks.get(f"{scene}_world")
    launch_check = checks.get("benchmark_launch_script")
    runtime_identity_ok = (
        deployment.get("overall_configuration_match") is True and
        runtime.get("capture_configuration_id") == config.get("configuration_id") and
        isinstance(world_check, dict) and world_check.get("match") is True and
        world_check.get("actual_sha256") == entry.get("world_sha256") and
        isinstance(launch_check, dict) and launch_check.get("match") is True and
        launch_check.get("actual_sha256") == entry.get("benchmark_launch_sha256")
    )
    if not runtime_identity_ok:
        raise AdapterError("SCENE_STATIC_IDENTITY_NOT_VERIFIED")
    return {
        **preflight,
        "status": "PASS",
        "evidence_scope": "REAL_RUNTIME_DEPLOYMENT_IDENTITY_FALLBACK",
        "runtime_scene_identity": runtime_scene,
        "runtime_world_check": world_check,
        "runtime_benchmark_launch_check": launch_check,
    }


def _identity_fields(identity: dict[str, Any]) -> dict[str, Any]:
    planner = identity["planner"]
    return {
        "run_id": identity["run_id"],
        "candidate_session_id": identity["candidate_session_id"],
        "candidate_batch_id": identity["candidate_batch_id"],
        "candidate_pool_snapshot_id": identity["candidate_pool_snapshot_id"],
        "map_snapshot_id": identity["map_snapshot_id"],
        "map_epoch": identity["map_epoch"],
        "occupancy_content_version": identity["occupancy_content_version"],
        "cost_content_version": identity["cost_content_version"],
        "source_revision": identity["source_revision"],
        "planner_identity": c1.sha(c1.encoded(c1.canonical(planner))),
    }


def validate_adapter_record(record: dict[str, Any]) -> dict[str, Any]:
    """Validate the adapter output without trusting its declared PASS fields."""
    if record.get("schema") != "tag_ch2_experiment1_real_c1_record_v1":
        raise AdapterError("ADAPTER_SCHEMA_INVALID")
    if record.get("source_format") != "C1_STRICT_LOADED":
        raise AdapterError("ADAPTER_SOURCE_FORMAT_INVALID")
    if record.get("c1_validation_status") != "PASS" or record.get("c1_validation_origin") != "STRICT_C1_LOADER":
        raise AdapterError("ADAPTER_C1_QUALIFICATION_INVALID")
    m = record.get("candidate_count")
    if type(m) is not int or not 1 <= m <= 12:
        raise AdapterError("ADAPTER_CANDIDATE_COUNT_INVALID")
    candidates = record.get("candidates")
    if not isinstance(candidates, list) or len(candidates) != m:
        raise AdapterError("ADAPTER_CANDIDATE_POOL_INVALID")
    for index, candidate in enumerate(candidates, 1):
        if candidate.get("candidate_id") != index or candidate.get("sorted_position") != index - 1:
            raise AdapterError("ADAPTER_CANDIDATE_ID_ORDER_INVALID")
        if type(candidate.get("frontier_size")) is not int or candidate["frontier_size"] < 0:
            raise AdapterError("ADAPTER_FRONTIER_SIZE_INVALID")
    relations = record.get("relations")
    observed = {(row.get("source_node_id"), row.get("target_node_id")) for row in relations or []}
    if not isinstance(relations, list) or len(relations) != m * m or observed != expected_edges(m):
        raise AdapterError("ADAPTER_RELATION_M2_INVALID")
    for field in ("problem_id", "episode_id", "run_id", "scene_id", "candidate_session_id", "candidate_batch_id",
                  "map_snapshot_id", "map_epoch", "occupancy_content_version", "cost_content_version", "source_revision"):
        _text(record.get(field), field)
    if record.get("capture_sequence") != int(record["candidate_pool_snapshot_id"]):
        raise AdapterError("ADAPTER_CAPTURE_SEQUENCE_NOT_BOUND")
    return {"status": "PASS", "candidate_count": m, "relation_count": len(relations),
            "capture_sequence": record["capture_sequence"],
            "source_map_association_status": record.get("source_map_association_status")}


def adapt_real_c1_problem(problem_directory: Path, capture_events_path: Path,
                          runtime_configuration_path: Path, scene: str,
                          config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load one real C1 directory and bind it to original runtime evidence."""
    config = config or load_config()
    problem_directory = Path(problem_directory)
    for required in ("problem_manifest.json", "candidate_pool.json", "directed_relations.csv",
                     "query_configuration.json", "planner_configuration.json", "map_identity.json",
                     "occupancy_grid.bin", "raw_costmap.bin", "validation_report.json"):
        if not (problem_directory / required).is_file():
            raise AdapterError("HISTORICAL_C1_RAW_EVIDENCE_UNAVAILABLE:" + required)
    try:
        verified = read_c1_problem(problem_directory)
    except Exception as error:
        raise AdapterError(f"STRICT_C1_LOADER_REJECTED:{error}") from error
    verified.assert_source_unchanged()
    manifest = plain(verified.manifest)
    identity = manifest["source_identity"]
    event, event_line, event_hash = _find_event(Path(capture_events_path), verified.problem_id)
    runtime = _json(Path(runtime_configuration_path))
    scene_evidence = _validate_scene(scene, config, runtime)
    query = plain(verified.loaded["configuration"])
    candidates_payload = plain(verified.loaded["candidates"])
    relations = [plain(row) for row in verified.loaded["relations"]]

    if event.get("export_status") != "C1_FIXED_PROBLEM_CAPTURED" or event.get("validation_status", "PASS") != "PASS":
        raise AdapterError("CAPTURE_EVENT_NOT_SUCCESSFUL")
    _same(event.get("problem_id"), verified.problem_id, "problem_id")
    for event_field, identity_field in (("run_id", "run_id"), ("session_id", "candidate_session_id"),
                                        ("batch_id", "candidate_batch_id"),
                                        ("candidate_pool_snapshot_id", "candidate_pool_snapshot_id"),
                                        ("map_snapshot_id", "map_snapshot_id"),
                                        ("source_revision", "source_revision")):
        _same(event.get(event_field), identity[identity_field], event_field)
    _same(event.get("candidate_count"), manifest["candidate_count"], "candidate_count")
    _same(event.get("effective_horizon"), manifest["effective_horizon"], "effective_horizon")
    _same(runtime.get("run_id"), identity["run_id"], "runtime.run_id")
    episode_id = _text(runtime.get("episode_id"), "runtime.episode_id")
    _same(runtime.get("required_source_revision"), identity["source_revision"], "runtime.source_revision")
    if runtime.get("capture_sampling_mode") not in {
        "DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS", "LEGACY_TARGET_M",
        "FULL_EXPLORATION_STAGED_C1",
    }:
        raise AdapterError("RUNTIME_CAPTURE_MODE_INVALID")
    if (type(query.get("configured_horizon")) is not int or
            not 1 <= query["configured_horizon"] <= 8 or
            query.get("effective_horizon") != min(query["configured_horizon"], manifest["candidate_count"])):
        raise AdapterError("C1_QUERY_CONFIGURATION_INVALID")

    # The C1 source identity is copied from the strict loader, not from caller
    # supplied strings.  Scene is statically checked but runtime scene binding
    # remains explicitly unverified until a scene-specific run manifest exists.
    candidates = []
    for candidate in candidates_payload["candidates"]:
        candidates.append({
            "candidate_id": candidate["candidate_id"],
            "sorted_position": candidate["sorted_position"],
            "frontier_size": candidate["frontier_size"],
            "representative_position_x": candidate["representative_position_x"],
            "representative_position_y": candidate["representative_position_y"],
            "position_source": candidate["position_source"],
            "source_frame_id": candidate["source_frame_id"],
        })
    identity_fields = _identity_fields(identity)
    record = {
        "schema": "tag_ch2_experiment1_real_c1_record_v1",
        "source_format": "C1_STRICT_LOADED",
        "c1_validation_status": "PASS",
        "c1_validation_origin": "STRICT_C1_LOADER",
        "problem_id": verified.problem_id,
        "episode_id": episode_id,
        "run_id": identity_fields["run_id"],
        "scene_id": scene,
        "scene_static_preflight": scene_evidence,
        "scene_runtime_association_status": "NOT_VERIFIED",
        "capture_sequence": int(identity_fields["candidate_pool_snapshot_id"]),
        "capture_event_line": event_line,
        "capture_event_sha256": event_hash,
        "capture_event_source": str(Path(capture_events_path).resolve()),
        "runtime_configuration_source": str(Path(runtime_configuration_path).resolve()),
        "runtime_configuration_sha256": sha256_file(Path(runtime_configuration_path)),
        "candidate_session_id": identity_fields["candidate_session_id"],
        "candidate_batch_id": identity_fields["candidate_batch_id"],
        "source_revision": identity_fields["source_revision"],
        "candidate_pool_snapshot_id": identity_fields["candidate_pool_snapshot_id"],
        "map_snapshot_id": identity_fields["map_snapshot_id"],
        "map_epoch": identity_fields["map_epoch"],
        "map_identity": sha256_file(problem_directory / "map_identity.json"),
        "costmap_identity": sha256_file(problem_directory / "raw_costmap.bin"),
        "occupancy_content_version": identity_fields["occupancy_content_version"],
        "cost_content_version": identity_fields["cost_content_version"],
        "planner_identity": identity_fields["planner_identity"],
        "configured_planning_horizon": query["configured_horizon"],
        "effective_horizon": manifest["effective_horizon"],
        "candidate_count": manifest["candidate_count"],
        "relation_count": len(relations),
        "candidates": candidates,
        "relations": relations,
        "problem_manifest_sha256": sha256_file(problem_directory / "problem_manifest.json"),
        "source_map_association_status": manifest["source_map_association_status"],
        "qualification": {
            "C1_RAW_CAPTURED": True,
            "C1_STRICT_VALIDATED": True,
            "SOURCE_ASSOCIATION_VERIFIED": False,
            "EXPERIMENT1_PRE_QUERY_SELECTED": False,
            "C2_REFERENCE_CONTEXT_READY": False,
            "C3_REFERENCE_MATRIX_QUALIFIED": False,
            "RISK_EVALUATION_ELIGIBLE": False,
            "SENSITIVITY_EVALUATION_ELIGIBLE": False,
            "THESIS_SAMPLE_ADMITTED": False,
        },
        "k8_configuration_match": query["configured_horizon"] == 8 and
        manifest["effective_horizon"] == min(8, manifest["candidate_count"]),
        "capture_strategy": runtime["capture_sampling_mode"],
        "evaluation_strategy": config["offline_evaluation_method"],
    }
    validate_adapter_record(record)
    return record


def adapt_and_write(problem_directory: Path, capture_events_path: Path,
                    runtime_configuration_path: Path, scene: str, output: Path,
                    config: dict[str, Any] | None = None) -> dict[str, Any]:
    record = adapt_real_c1_problem(problem_directory, capture_events_path,
                                   runtime_configuration_path, scene, config)
    output = Path(output)
    if output.exists():
        raise AdapterError("ADAPTER_OUTPUT_ALREADY_EXISTS")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return record


if __name__ == "__main__":
    raise SystemExit("Use adapt_real_c1_problem from the offline runner; no implicit file discovery is allowed.")
