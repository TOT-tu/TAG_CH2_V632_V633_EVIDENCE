"""C3-1 typed offline model, validation primitives, and deterministic outputs.

This module never talks to ROS.  It consumes a read-only C1 problem, a C2
reference context, and immutable per-query audit evidence.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from pathlib import Path
import struct
from typing import Any

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "c2"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "verification"))
from c1_problem_reader import c1, plain, read_c1_problem
import reference_context


class ValidationError(ValueError):
    pass


STATUSES = {
    "SUCCESS", "NO_VALID_PATH", "TIMEOUT", "ACTION_FAILED", "CANCELED",
    "INVALID_RESULT", "CLEANUP_UNCONFIRMED", "BASELINE_MISMATCH",
    "NOT_QUERIED", "NOT_APPLICABLE",
}
L2_VALUES = {"L2_QUERY_VALID", "L2_BASELINE_VERIFIED", "REFERENCE_DATA_INVALID", "NOT_QUERIED"}
SUCCESS = "SUCCESS"
REAL_EVIDENCE = "REAL_ROS_VERIFIED"

PATH_RESULT_FIELDS = (
    "path_polyline_length_m", "path_start", "path_goal",
    "start_endpoint_deviation_m", "goal_endpoint_deviation_m",
    "refined_length_m", "reference_cost", "unified_cost",
)


def fail(message: str) -> None:
    raise ValidationError(message)


def sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def canonical_id(value: Any) -> str:
    return sha_bytes(c1.encoded(c1.canonical(value)))


def strict_json(path: Path) -> Any:
    try:
        return c1.strict_json(path)
    except Exception as error:
        fail(f"invalid JSON {path}: {error}")


def finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def close(a: float, b: float, abs_tol: float = 1e-9, rel_tol: float = 1e-9) -> bool:
    return math.isclose(float(a), float(b), abs_tol=abs_tol, rel_tol=rel_tol)


def binary64_equal(a: Any, b: Any) -> bool:
    """C1 identity parameters use exact IEEE-754 binary64 semantics."""
    if not finite(a) or not finite(b):
        return False
    return struct.pack(">d", float(a)) == struct.pack(">d", float(b))


def require_real_evidence(inputs: dict[str, Any]) -> None:
    evidence_type = inputs["summary"].get("evidence_type")
    if evidence_type != REAL_EVIDENCE:
        fail(f"source evidence level is not {REAL_EVIDENCE}: {evidence_type!r}")


def _mapped_execution_status(action: dict[str, Any]) -> str:
    """Mirror tag_ch2_nav2_planner_adapter.cpp::mapped without inventing codes."""
    terminal = action.get("raw_action_terminal")
    code = action.get("planner_error_code")
    if type(code) is not int:
        fail("Planner error code is not an integer")
    if terminal == "SUCCEEDED": return "SUCCESS" if code == 0 else "ACTION_FAILED"
    if terminal == "TIMEOUT": return "TIMEOUT"
    if terminal == "CANCELED": return "CANCELED"
    if terminal in ("REJECTED", "SERVER_UNAVAILABLE"): return "ACTION_FAILED"
    if terminal != "ABORTED": fail(f"unknown raw Action terminal: {terminal!r}")
    if code in (203, 204, 205, 206): return "INVALID_ENDPOINT"
    if code == 207: return "TIMEOUT"
    if code == 208: return "NO_VALID_PATH"
    return "ACTION_FAILED"


def validate_action_contract(action: dict[str, Any], status: str) -> None:
    """Bind final status, raw Nav2 evidence, cleanup state, and path fields."""
    if (action.get("goal_sent") is not True or action.get("goal_accepted") is not True or
            action.get("action_terminal_confirmed") is not True or action.get("state") != "TERMINAL"):
        fail("Action terminal lifecycle is not trusted")
    cleanup = action.get("cleanup")
    if cleanup in (1, 2, 4):
        fail(f"Action cleanup is not complete: {cleanup}")
    if cleanup not in (0, 3):
        fail(f"unknown Action cleanup status: {cleanup!r}")
    mapped = _mapped_execution_status(action)
    if cleanup == 3:
        if status != "TIMEOUT" or action.get("raw_action_terminal") != "CANCELED":
            fail("confirmed cleanup lacks a timeout-locked canceled terminal")
    else:
        allowed = {
            "SUCCESS": {"SUCCESS"}, "NO_VALID_PATH": {"NO_VALID_PATH"},
            "TIMEOUT": {"TIMEOUT"}, "CANCELED": {"CANCELED"},
            "ACTION_FAILED": {"ACTION_FAILED", "INVALID_ENDPOINT"},
            "INVALID_RESULT": {"SUCCESS"},
        }
        if status not in allowed or mapped not in allowed[status]:
            fail(f"final status/Planner error code mismatch: {status} vs {mapped}")
    raw_path = action.get("raw_path")
    path_count = action.get("path_point_count")
    if status == "SUCCESS":
        if (not isinstance(raw_path, list) or not raw_path or type(path_count) is not int or
                path_count != len(raw_path) or action.get("path_validity") != "VALID" or
                any(action.get(field) is None for field in PATH_RESULT_FIELDS)):
            fail("successful Action path fields are inconsistent")
    elif status in ("NO_VALID_PATH", "TIMEOUT", "ACTION_FAILED", "CANCELED"):
        if (raw_path not in (None, []) or path_count != 0 or action.get("path_validity") != "INVALID" or
                any(action.get(field) is not None for field in PATH_RESULT_FIELDS)):
            fail("failed Action retains successful path fields")


def expected_edges(m: int) -> set[tuple[int, int]]:
    return {(0, j) for j in range(1, m + 1)} | {
        (i, j) for i in range(1, m + 1) for j in range(1, m + 1) if i != j
    }


def relation_identity(relation: dict[str, Any]) -> str:
    # C2 request generation binds the normalized C1 relation using the
    # repository's existing plain JSON encoding (not the problem_id canonical
    # float wrapper).  Reuse that exact identity for compatibility.
    return sha_bytes(c1.encoded(relation))


def _point(value: dict[str, Any]) -> tuple[float, float]:
    if not finite(value.get("x")) or not finite(value.get("y")):
        fail("path point is non-finite")
    return float(value["x"]), float(value["y"])


def distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def independent_path_cost(request: dict[str, Any], action: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Reproduce the REQUEST_ENDPOINT_ADJUSTED C++ contract independently."""
    raw_path = action.get("raw_path")
    if not isinstance(raw_path, list) or not raw_path:
        fail("successful action has no non-empty path_xy_polyline")
    frame = action.get("path_frame_id")
    if frame != request["start"]["frame_id"]:
        fail("path frame differs from request frame")
    path = [_point(point) for point in raw_path]
    start = _point(request["start"]); goal = _point(request["goal"])
    epsilon = float(config["cost_epsilon"])
    if epsilon < 0 or not math.isfinite(epsilon): fail("invalid cost epsilon")
    direct = distance(start, goal)
    # Use explicit left-to-right binary64 accumulation.  Built-in sum() has
    # version-dependent compensated summation behavior (notably across the
    # Python 3.10/3.12 environments used by TAG_CH2), which can change the
    # serialized path length by one or more ULPs.
    length = 0.0
    for index in range(1, len(path)):
        length += distance(path[index - 1], path[index])
    if not math.isfinite(length): fail("non-finite path length")
    start_deviation = distance(start, path[0]); goal_deviation = distance(path[-1], goal)
    if direct > epsilon and (len(path) < 2 or length <= epsilon):
        fail("non-coincident path is degenerate")
    if direct <= epsilon and (start_deviation > epsilon or goal_deviation > epsilon):
        fail("coincident path endpoint mismatch")
    refined = start_deviation + length + goal_deviation
    gain = float(request["target_information_gain"])
    wd = float(config["distance_weight"]); sensor = float(config["sensor_range_m"])
    exponent = float(config["gain_exponent"])
    if min(wd, sensor, exponent) < 0 or not all(math.isfinite(x) for x in (gain, wd, sensor, exponent)):
        fail("invalid unified cost parameters")
    denominator = max(1.0, gain) ** exponent
    lower_length = direct
    lower_cost = wd * max(0.0, lower_length - sensor) / denominator
    refined_cost = wd * max(0.0, refined - sensor) / denominator
    if lower_length > refined + epsilon or lower_cost > refined_cost + epsilon:
        fail("lower bound is not verified")
    values = {
        "path_point_count": len(path), "path_polyline_length_m": length,
        "start_endpoint_deviation_m": start_deviation,
        "goal_endpoint_deviation_m": goal_deviation, "refined_length_m": refined,
        "lower_length_m": lower_length, "lower_cost": lower_cost,
        "reference_cost": refined_cost,
    }
    for value in values.values():
        if not finite(value): fail("independent cost is non-finite")
    return values


def load_inputs(problem_dir: Path, context_dir: Path, evidence_dir: Path) -> dict[str, Any]:
    """Strictly load C1, C2 Context, and immutable C2-3 evidence."""
    problem = read_c1_problem(problem_dir)
    context = Path(context_dir).resolve()
    try:
        context_report = reference_context.validate_context(context, problem.directory, controlled=True)
    except Exception as error:
        fail(f"C2 context validation failed: {error}")
    run = Path(evidence_dir) / "run"
    summary_path = run / "run_result.json"
    summary = strict_json(summary_path)
    if summary.get("problem_id") != problem.problem_id:
        fail("evidence problem_id does not match strict C1 loader")
    if summary.get("reference_context_id") != strict_json(context / "context_manifest.json")["reference_context_id"]:
        fail("evidence Context ID mismatch")
    problem.assert_source_unchanged()
    return {"problem": problem, "context": context, "context_report": context_report,
            "evidence": Path(evidence_dir).resolve(), "summary": summary,
            "run_result_sha256": sha_bytes(summary_path.read_bytes())}


def _registered_attempts(inputs: dict[str, Any], relations: list[dict[str, Any]]) -> dict[tuple[int, int], dict[str, Any]]:
    """Resolve attempts through run_result; filesystem discovery is only a completeness check."""
    summary = inputs["summary"]
    if summary.get("status") != "PASS" or summary.get("cleanup", {}).get("status") != "PASS":
        fail("run_result or whole-run cleanup is not PASS")
    registered = summary.get("controlled_queries")
    if not isinstance(registered, list):
        fail("run_result controlled_queries is not an array")
    run_dir = inputs["evidence"] / "run"
    attempts: dict[tuple[int, int], dict[str, Any]] = {}
    audit_paths: set[Path] = set()
    relation_indices: set[int] = set()
    for item in registered:
        if not isinstance(item, dict) or type(item.get("relation_index")) is not int:
            fail("run_result has invalid relation_index")
        index = item["relation_index"]
        if index in relation_indices or index < 0 or index >= len(relations):
            fail(f"duplicate or invalid run relation_index {index}")
        relation_indices.add(index)
        if item.get("returncode") != 0:
            fail(f"registered query {index} did not exit successfully")
        audit_ref = item.get("audit")
        if not isinstance(audit_ref, str) or not audit_ref.startswith("/evidence/run/"):
            fail(f"invalid registered audit reference for relation_index {index}")
        audit_candidate = run_dir / audit_ref.removeprefix("/evidence/run/")
        if audit_candidate.is_symlink():
            fail(f"registered audit is a symlink: {audit_ref}")
        audit_path = audit_candidate.resolve()
        if run_dir.resolve() not in audit_path.parents or audit_path in audit_paths:
            fail("duplicate or escaping registered audit reference")
        audit_paths.add(audit_path)
        if not audit_path.is_file() or audit_path.is_symlink():
            fail(f"registered audit is missing or not a regular file: {audit_ref}")
        audit = strict_json(audit_path)
        relation = relations[index]
        edge = (int(relation["source_node_id"]), int(relation["target_node_id"]))
        if edge in attempts:
            fail(f"duplicate formal attempt for {edge}")
        if (audit.get("source_node_id"), audit.get("target_node_id")) != edge:
            fail(f"run/audit relation mismatch for relation_index {index}")
        attempts[edge] = {"relation_index": index, "audit_ref": audit_ref,
                          "audit_path": audit_path, "audit": audit}
    discovered = {path.resolve() for path in run_dir.glob("query_*/controlled_query_audit.json")}
    if discovered != audit_paths:
        fail("unregistered or missing controlled query audit")
    return attempts


def build_edges(inputs: dict[str, Any]) -> list[dict[str, Any]]:
    problem = inputs["problem"]
    relations = [plain(value) for value in problem.loaded["relations"]]
    m = len(problem.loaded["candidates"]["candidates"])
    expected = expected_edges(m)
    relation_map: dict[tuple[int, int], dict[str, Any]] = {}
    for relation in relations:
        edge = (int(relation["source_node_id"]), int(relation["target_node_id"]))
        if edge in relation_map or edge not in expected: fail(f"invalid or duplicate C1 relation {edge}")
        relation_map[edge] = relation
    if set(relation_map) != expected or len(relations) != m * m:
        fail("C1 M² directed relation coverage failed")
    values = plain(problem.loaded["configuration"]["values"])
    request_files: dict[tuple[int, int], tuple[Path, dict[str, Any]]] = {}
    for path in inputs["evidence"].glob("run/controlled_request_*.json"):
        request = strict_json(path)
        edge = (int(request["source_node_id"]), int(request["target_node_id"]))
        if edge in request_files:
            fail(f"duplicate controlled request for {edge}")
        request_files[edge] = (path.resolve(), request)
    attempts = _registered_attempts(inputs, relations)
    if set(request_files) != expected or set(attempts) != expected:
        fail("evidence does not cover all C1 M² relations")
    edges = []; provenance_attempts = []; query_ids: set[int] = set(); attempt_ids: set[str] = set()
    for edge in sorted(expected):
        relation = relation_map[edge]; request_path, request = request_files[edge]
        attempt = attempts[edge]; audit_path = attempt["audit_path"]; audit = attempt["audit"]
        rid = relation_identity(relation)
        if request.get("relation_identity") != rid:
            fail(f"relation identity mismatch for {edge}")
        expected_context = inputs["summary"]["reference_context_id"]
        if request.get("problem_id") != problem.problem_id or request.get("reference_context_id") != expected_context:
            fail(f"request identity mismatch for {edge}")
        runtime = strict_json(inputs["context"] / "planner_runtime_configuration.json")
        if request.get("planner_configuration_identity") != runtime.get("configuration_identity"):
            fail(f"planner configuration identity mismatch for {edge}")
        if audit.get("problem_id") != problem.problem_id or audit.get("reference_context_id") != expected_context:
            fail(f"audit identity mismatch for {edge}")
        if type(request.get("query_id")) is not int or request.get("query_id") != audit.get("query_id"):
            fail(f"request/audit query_id mismatch for {edge}")
        if request["query_id"] in query_ids:
            fail(f"query_id reused by multiple relations: {request['query_id']}")
        query_ids.add(request["query_id"])
        checks = {
            "source_node_id": int(request["source_node_id"]) == edge[0] == int(relation["source_node_id"]),
            "target_node_id": int(request["target_node_id"]) == edge[1] == int(relation["target_node_id"]),
            "frame_id": request["start"]["frame_id"] == relation["frame_id"] == request["goal"]["frame_id"],
            "planner_id": request["planner_id"] == relation["planner_id"],
            "planner_use_start": request["use_start"] == (relation["planner_use_start"] == "true"),
        }
        for name, ok in checks.items():
            if not ok: fail(f"C1 relation/request mismatch {edge}: {name}")
        for label in ("start", "goal"):
            prefix = "requested_" + label + "_"
            for coord in ("x", "y", "yaw"):
                if not close(float(request[label][coord]), float(relation[prefix + coord])):
                    fail(f"endpoint mismatch {edge} {label}.{coord}")
        if not close(float(request["target_information_gain"]), float(relation["target_information_gain"])):
            fail(f"target gain mismatch {edge}")
        expected_heuristic = float(relation["heuristic_cost"])
        if not close(float(request["heuristic_cost"]), expected_heuristic): fail(f"heuristic mismatch {edge}")
        unified = request.get("unified_cost", {})
        for request_name, c1_name in (("w_d", "distance_weight"), ("r_s", "sensor_range_m"),
                                      ("gamma", "gain_exponent"), ("epsilon", "cost_epsilon")):
            if not binary64_equal(unified.get(request_name), values.get(c1_name)):
                fail(f"unified cost identity mismatch {edge}: {request_name}")
        action = audit.get("action", {})
        reported_status = action.get("status")
        status = {"PLANNER_FAILURE": "ACTION_FAILED", "INVALID_ENDPOINT": "ACTION_FAILED"}.get(
            reported_status, reported_status)
        query_validity = action.get("query_validity")
        if audit.get("status") != "PASS": fail(f"attempt audit is not PASS for {edge}")
        if audit.get("submission_count") != 1: fail(f"attempt submission count invalid for {edge}")
        if action.get("source") != "CONTROLLED_REFERENCE" or action.get("submission") != "SUBMITTED":
            fail(f"attempt source/submission contract failed for {edge}")
        if audit.get("baseline_before_submit", {}).get("equal") is not True: fail(f"H0 mismatch for {edge}")
        post = audit.get("post_query_costmap", {})
        if post.get("mutation_classification") not in ("NO_CHANGE", "EXPECTED_NAVFN_START_CLEAR"):
            fail(f"invalid Costmap mutation for {edge}")
        if len(post.get("changed_indices", [])) != post.get("changed_cell_count"):
            fail(f"Costmap diff count mismatch for {edge}")
        if post.get("mutation_classification") == "EXPECTED_NAVFN_START_CLEAR":
            if post.get("changed_cell_count") != 1 or post.get("changed_indices", [None])[0] != post.get("navfn_start_linear_index"):
                fail(f"NavFn start-clear evidence mismatch for {edge}")
            if post.get("baseline_start_cell_cost") == 0 or post.get("post_start_cell_cost") != 0:
                fail(f"NavFn start-clear value transition mismatch for {edge}")
        restore = audit.get("restore", {})
        if restore.get("first_equal_h0") is not True or restore.get("second_equal_h0") is not True:
            fail(f"restore evidence incomplete for {edge}")
        if status == "SUCCESS":
            try: validate_action_contract(action, status)
            except ValidationError as error: fail(f"successful Action contract failed for {edge}: {error}")
            if query_validity != "L2_QUERY_VALID": fail(f"successful edge lacks L2 validity {edge}")
            metrics = independent_path_cost(request, action, values)
            for field in ("path_polyline_length_m", "start_endpoint_deviation_m", "goal_endpoint_deviation_m", "refined_length_m", "reference_cost"):
                if not close(float(action[field]), metrics[field]): fail(f"saved {field} mismatch for {edge}")
            final_status = "SUCCESS"; cost = metrics["reference_cost"]
        else:
            if query_validity not in ("L2_BASELINE_VERIFIED", "REFERENCE_DATA_INVALID"):
                fail(f"invalid failed-edge query validity {edge}")
            try: validate_action_contract(action, status)
            except ValidationError as error: fail(f"failed Action contract invalid for {edge}: {error}")
            final_status = status if status in STATUSES else "ACTION_FAILED"; cost = None
        audit_sha = sha_bytes(audit_path.read_bytes()); request_sha = sha_bytes(request_path.read_bytes())
        attempt_id = f"c2-3-readonly-{edge[0]}-{edge[1]}-{audit_sha[:16]}"
        if attempt_id in attempt_ids: fail("derived attempt identity reused")
        attempt_ids.add(attempt_id)
        path_sha = canonical_id(action.get("raw_path")) if status == "SUCCESS" else ""
        edges.append({"schema_version": 1, "problem_id": problem.problem_id,
                      "reference_context_id": expected_context,
                      "source_node_id": edge[0], "target_node_id": edge[1], "relation_identity": rid,
                      "final_status": final_status, "l2_query_validity": query_validity,
                      "selected_attempt_id": attempt_id, "requested_start_x": relation["requested_start_x"],
                      "requested_start_y": relation["requested_start_y"], "requested_start_yaw": relation["requested_start_yaw"],
                      "requested_goal_x": relation["requested_goal_x"], "requested_goal_y": relation["requested_goal_y"],
                      "requested_goal_yaw": relation["requested_goal_yaw"], "frame_id": relation["frame_id"],
                      "planner_id": relation["planner_id"], "planner_use_start": relation["planner_use_start"],
                      "target_information_gain": relation["target_information_gain"], "heuristic_cost": relation["heuristic_cost"],
                      "path_point_count": metrics["path_point_count"] if status == "SUCCESS" else "",
                      "path_polyline_length_m": metrics["path_polyline_length_m"] if status == "SUCCESS" else "",
                      "start_endpoint_deviation_m": metrics["start_endpoint_deviation_m"] if status == "SUCCESS" else "",
                      "goal_endpoint_deviation_m": metrics["goal_endpoint_deviation_m"] if status == "SUCCESS" else "",
                      "refined_length_m": metrics["refined_length_m"] if status == "SUCCESS" else "",
                      "reference_cost": cost if cost is not None else "",
                      "attempt_audit_sha256": audit_sha,
                      "path_evidence_sha256": path_sha,
                      "failure_reason": "" if status == "SUCCESS" else action.get("reason", final_status)})
        provenance_attempts.append({"relation_index": attempt["relation_index"],
                                    "source_node_id": edge[0], "target_node_id": edge[1],
                                    "relation_identity": rid, "selected_attempt_id": attempt_id,
                                    "attempt_identity_kind": "HISTORICAL_C2_3_READONLY_DERIVED",
                                    "request_reference": str(request_path.relative_to(inputs["evidence"])),
                                    "request_sha256": request_sha, "request_query_id": request["query_id"],
                                    "audit_reference": str(audit_path.relative_to(inputs["evidence"])),
                                    "audit_sha256": audit_sha, "audit_query_id": audit["query_id"],
                                    "path_xy_sha256": path_sha or None})
    inputs["provenance_attempts"] = provenance_attempts
    inputs["problem"].assert_source_unchanged()
    return edges


def build_provenance(inputs: dict[str, Any]) -> dict[str, Any]:
    if "provenance_attempts" not in inputs:
        fail("edges must be built before provenance")
    return {"schema_version": 1, "dataset_status": "C2_SAMPLE_DERIVED",
            "problem_id": inputs["problem"].problem_id,
            "reference_context_id": inputs["summary"]["reference_context_id"],
            "source_problem_directory": str(inputs["problem"].directory.resolve()),
            "source_context_directory": str(inputs["context"].resolve()),
            "source_evidence_directory": str(inputs["evidence"].resolve()),
            "selection_policy": "readonly-c2-3-adapter; exactly one run-registered attempt per relation; no retry selection",
            "run_result_reference": "run/run_result.json",
            "run_result_sha256": inputs["run_result_sha256"],
            "attempts": inputs["provenance_attempts"]}


CSV_FIELDS = [
    "schema_version", "problem_id", "reference_context_id", "source_node_id", "target_node_id",
    "relation_identity", "final_status", "l2_query_validity", "selected_attempt_id",
    "requested_start_x", "requested_start_y", "requested_start_yaw", "requested_goal_x",
    "requested_goal_y", "requested_goal_yaw", "frame_id", "planner_id", "planner_use_start",
    "target_information_gain", "heuristic_cost", "path_point_count", "path_polyline_length_m",
    "start_endpoint_deviation_m", "goal_endpoint_deviation_m", "refined_length_m", "reference_cost",
    "attempt_audit_sha256", "path_evidence_sha256", "failure_reason",
]


def matrix_identity(edges: list[dict[str, Any]], m: int, problem_id: str, context_id: str) -> tuple[str, dict[str, Any]]:
    relations = [{"source_node_id": row["source_node_id"], "target_node_id": row["target_node_id"],
                  "relation_identity": row["relation_identity"], "final_status": row["final_status"],
                  "l2_query_validity": row["l2_query_validity"],
                  "reference_cost": row["reference_cost"] if row["reference_cost"] != "" else None} for row in edges]
    identity = {"schema": "tag_ch2_reference_matrix_identity_v1", "matrix_schema_version": 1,
                "problem_id": problem_id, "reference_context_id": context_id, "node_count": m + 1,
                "legal_relation_count": m * m, "relations": relations}
    return canonical_id(identity), identity


def matrix_rows(edges: list[dict[str, Any]], m: int) -> tuple[list[list[Any]], list[list[Any]]]:
    lookup = {(r["source_node_id"], r["target_node_id"]): r for r in edges}
    values = [["node_id"] + list(range(m + 1))]
    statuses = [["node_id"] + list(range(m + 1))]
    for source in range(m + 1):
        value_row = [source]; status_row = [source]
        for target in range(m + 1):
            if source == target or target == 0:
                value_row.append(""); status_row.append("NOT_APPLICABLE")
            else:
                row = lookup[(source, target)]; status_row.append(row["final_status"])
                value_row.append(row["reference_cost"] if row["final_status"] == "SUCCESS" and row["l2_query_validity"] == "L2_QUERY_VALID" else "")
        values.append(value_row); statuses.append(status_row)
    return values, statuses


def write_csv(path: Path, rows: list[list[Any]], fields: list[str] | None = None) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        for row in rows: writer.writerow(row)
        stream.flush(); os.fsync(stream.fileno())


def write_edge_csv(path: Path, edges: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        for row in edges: writer.writerow({field: row[field] for field in CSV_FIELDS})
        stream.flush(); os.fsync(stream.fileno())
