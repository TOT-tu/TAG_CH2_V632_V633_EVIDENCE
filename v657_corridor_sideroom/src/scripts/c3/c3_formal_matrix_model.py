#!/usr/bin/env python3
"""Formal C3 Batch to schema-1 reference edge/matrix model."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/verification")]

from c1_problem_reader import plain, read_c1_problem
from c3_formal_batch_cost import FormalBatchError, sha256_bytes, verify_formal_batch
from reference_data import CSV_FIELDS, canonical_id, expected_edges, matrix_identity, matrix_rows, relation_identity


class FormalMatrixError(RuntimeError):
    def __init__(self, category: str, detail: str):
        super().__init__(f"{category}: {detail}")
        self.category = category
        self.detail = detail


def reject(category: str, detail: str) -> None:
    raise FormalMatrixError(category, detail)


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _read_json(path: Path) -> tuple[dict, bytes]:
    if path.is_symlink() or not path.is_file():
        reject("FORMAL_EVIDENCE_FILE_INVALID", str(path))
    raw = path.read_bytes()
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        reject("FORMAL_EVIDENCE_JSON_INVALID", f"{path}: {error}")
    if not isinstance(value, dict):
        reject("FORMAL_EVIDENCE_JSON_INVALID", str(path))
    return value, raw


def format_float(value: float) -> str:
    if not _finite(value):
        reject("NONFINITE_NUMERIC", repr(value))
    text = format(float(value), ".17g")
    if text == "-0":
        return "0"
    return text


def format_csv_value(field: str, value: Any) -> str:
    if value == "":
        return ""
    if field in {
        "requested_start_x", "requested_start_y", "requested_start_yaw",
        "requested_goal_x", "requested_goal_y", "requested_goal_yaw",
        "target_information_gain", "heuristic_cost", "path_polyline_length_m",
        "start_endpoint_deviation_m", "goal_endpoint_deviation_m", "refined_length_m",
        "reference_cost",
    }:
        return format_float(float(value))
    if field == "path_point_count" or field in {"schema_version", "source_node_id", "target_node_id"}:
        if type(value) is not int:
            reject("CSV_INTEGER_INVALID", f"{field}: {value!r}")
        return str(value)
    return str(value)


def edge_rows_from_verified(problem_dir: Path, context_dir: Path, evidence_root: Path,
                            verified: dict) -> list[dict]:
    problem = read_c1_problem(problem_dir)
    m = len(problem.loaded["candidates"]["candidates"])
    expected = expected_edges(m)
    expected_count = m * m
    relations = [plain(item) for item in problem.loaded["relations"]]
    if verified.get("status") != "C3_3_A_FORMAL_BATCH_COST_RECOMPUTED":
        reject("SOURCE_REVALIDATION_REQUIRED", "C3-3-A status is not PASS")
    if (verified.get("legal_relation_count") != expected_count or
            verified.get("committed_relation_count") != expected_count or
            len(verified.get("relations", [])) != expected_count):
        reject("RELATION_COVERAGE_INVALID", "formal Batch M² count is incomplete")
    by_edge = {(int(item["source_node_id"]), int(item["target_node_id"])): item for item in relations}
    verified_by_edge = {(item["source_node_id"], item["target_node_id"]): item
                        for item in verified.get("relations", [])}
    if (len(by_edge) != expected_count or len(verified_by_edge) != expected_count or
            set(by_edge) != expected or set(verified_by_edge) != expected):
        reject("RELATION_BINDING_INVALID", "C1 and verified relation sets differ")
    edges: list[dict] = []
    for edge in sorted(by_edge):
        relation = by_edge[edge]; item = verified_by_edge[edge]
        if item.get("relation_identity") != relation_identity(relation):
            reject("RELATION_BINDING_INVALID", str(edge))
        attempt_id = item.get("attempt_id")
        audit_path = evidence_root / "run/batches" / f"batch_{verified['batch_id']}" / "attempts" / attempt_id / "controlled_query_audit.json"
        audit, audit_bytes = _read_json(audit_path)
        if sha256_bytes(audit_bytes) != item.get("audit_sha256"):
            reject("AUDIT_SHA_MISMATCH", str(edge))
        action = audit.get("action", {})
        status = item.get("effective_query_status")
        if status == "SUCCESS":
            raw_path = action.get("raw_path")
            path_sha = canonical_id(raw_path)
            if path_sha != item.get("path_evidence_sha256", path_sha):
                # C3-3-A uses the canonical path hash in its relation record.
                reject("PATH_SHA_MISMATCH", str(edge))
            cost = item.get("independent_reference_cost")
            if not _finite(cost):
                reject("INDEPENDENT_COST_INVALID", str(edge))
            path_count = item.get("path_point_count")
            path_length = item.get("independent_path_polyline_length_m")
            start_dev = item.get("independent_start_deviation_m")
            goal_dev = item.get("independent_goal_deviation_m")
            refined = item.get("independent_refined_length_m")
            final_status = "SUCCESS"; validity = "L2_QUERY_VALID"; failure = ""
        elif status in ("NO_VALID_PATH", "TIMEOUT"):
            cost = path_count = path_length = start_dev = goal_dev = refined = ""
            final_status = status; validity = item.get("query_validity"); failure = action.get("reason", status)
        else:
            reject("UNSUPPORTED_QUERY_STATUS", f"{edge}: {status}")
        edges.append({
            "schema_version": 1, "problem_id": problem.problem_id,
            "reference_context_id": verified["reference_context_id"],
            "source_node_id": edge[0], "target_node_id": edge[1],
            "relation_identity": relation_identity(relation),
            "final_status": final_status, "l2_query_validity": validity,
            "selected_attempt_id": attempt_id,
            "requested_start_x": relation["requested_start_x"], "requested_start_y": relation["requested_start_y"],
            "requested_start_yaw": relation["requested_start_yaw"], "requested_goal_x": relation["requested_goal_x"],
            "requested_goal_y": relation["requested_goal_y"], "requested_goal_yaw": relation["requested_goal_yaw"],
            "frame_id": relation["frame_id"], "planner_id": relation["planner_id"],
            "planner_use_start": relation["planner_use_start"],
            "target_information_gain": relation["target_information_gain"], "heuristic_cost": relation["heuristic_cost"],
            "path_point_count": path_count, "path_polyline_length_m": path_length,
            "start_endpoint_deviation_m": start_dev, "goal_endpoint_deviation_m": goal_dev,
            "refined_length_m": refined, "reference_cost": cost,
            "attempt_audit_sha256": item["audit_sha256"], "path_evidence_sha256": path_sha if status == "SUCCESS" else "",
            "failure_reason": failure,
        })
    return edges


def build_formal_model(problem_dir: Path, context_dir: Path, evidence_root: Path,
                       batch_id: str, algorithm_repo: Path, probe: Path,
                       verification_source_sha: str) -> dict:
    """Revalidate the formal Batch, then construct deterministic schema-1 model."""
    try:
        verified = verify_formal_batch(problem_dir, context_dir, evidence_root, batch_id,
                                       algorithm_repo, probe, verification_source_sha)
    except FormalBatchError as error:
        raise FormalMatrixError(error.category, error.detail) from error
    edges = edge_rows_from_verified(problem_dir, context_dir, evidence_root, verified)
    problem = read_c1_problem(problem_dir)
    m = len(problem.loaded["candidates"]["candidates"])
    if len(edges) != m * m or {(r["source_node_id"], r["target_node_id"]) for r in edges} != expected_edges(m):
        reject("RELATION_COVERAGE_INVALID", "formal edge rows are incomplete")
    edges.sort(key=lambda item: (item["source_node_id"], item["target_node_id"]))
    matrix_id, identity = matrix_identity(edges, m, problem.problem_id, verified["reference_context_id"])
    values, statuses = matrix_rows(edges, m)
    if not all(row["final_status"] == "SUCCESS" and row["reference_cost"] != "" for row in edges):
        reject("REFERENCE_COSTS_INCOMPLETE",
               "formal candidate requires every directed relation to have a finite cost")
    return {
        "edges": edges, "matrix_id": matrix_id, "identity": identity,
        "matrix_values": values, "matrix_statuses": statuses,
        "verified": verified, "problem_id": problem.problem_id,
        "reference_context_id": verified["reference_context_id"], "batch_id": batch_id,
        "node_count": m + 1, "legal_relation_count": m * m,
    }


def serialize_edge_csv(rows: list[dict]) -> str:
    import csv
    import io
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({field: format_csv_value(field, row[field]) for field in CSV_FIELDS})
    return output.getvalue()


def serialize_matrix_csv(rows: list[list[Any]]) -> str:
    import csv
    import io
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    for row in rows:
        writer.writerow([format_csv_value("matrix_value", value) if isinstance(value, float) else str(value)
                         for value in row])
    return output.getvalue()


def build_formal_provenance(model: dict, evidence_root: Path, context_dir: Path,
                            builder_source_sha: str) -> dict:
    evidence_root = Path(evidence_root).resolve()
    batch_dir = evidence_root / "run/batches" / f"batch_{model['batch_id']}"
    def raw_hash(path: Path) -> str:
        if path.is_symlink() or not path.is_file():
            reject("PROVENANCE_SOURCE_MISSING", str(path))
        return sha256_bytes(path.read_bytes())
    run_result = evidence_root / "run/run_result.json"
    deployment = evidence_root / "deployment_identity.json"
    context_manifest = Path(context_dir) / "context_manifest.json"
    plan = batch_dir / "batch_manifest.json"
    ledger = batch_dir / "batch_ledger.jsonl"
    attempts = []
    for edge in model["edges"]:
        attempt = batch_dir / "attempts" / edge["selected_attempt_id"]
        request = attempt / "controlled_request.json"; audit = attempt / "controlled_query_audit.json"
        proof = attempt / "execution_proof.json"
        qualification = batch_dir / "work" / edge["selected_attempt_id"] / "pre_query_qualification.json"
        raw_path = json.loads(audit.read_text())["action"].get("raw_path") if audit.is_file() else None
        attempts.append({
            "source_node_id": edge["source_node_id"], "target_node_id": edge["target_node_id"],
            "relation_index": next(r["relation_index"] for r in model["verified"]["relations"]
                                    if r["source_node_id"] == edge["source_node_id"] and r["target_node_id"] == edge["target_node_id"]),
            "relation_identity": edge["relation_identity"], "selected_attempt_id": edge["selected_attempt_id"],
            "attempt_identity_kind": "C3_IMMUTABLE_BATCH", "query_id": next(r["query_id"] for r in model["verified"]["relations"]
                                                                                 if r["source_node_id"] == edge["source_node_id"] and r["target_node_id"] == edge["target_node_id"]),
            "request_reference": str(request.relative_to(evidence_root)), "request_sha256": raw_hash(request),
            "audit_reference": str(audit.relative_to(evidence_root)), "audit_sha256": raw_hash(audit),
            "execution_proof_reference": str(proof.relative_to(evidence_root)), "execution_proof_sha256": raw_hash(proof),
            "pre_query_qualification_reference": str(qualification.relative_to(evidence_root)),
            "pre_query_qualification_sha256": raw_hash(qualification),
            "path_xy_sha256": edge["path_evidence_sha256"] or None,
        })
    return {
        "schema_version": 1, "dataset_status": "FORMAL_C3_BATCH_PENDING_L3",
        "problem_id": model["problem_id"], "reference_context_id": model["reference_context_id"],
        "batch_id": model["batch_id"], "execution_source_sha": model["verified"]["execution_source_sha"],
        "builder_source_sha": builder_source_sha, "source_evidence_type": "REAL_ROS_VERIFIED",
        "run_result_reference": str(run_result.relative_to(evidence_root)), "run_result_sha256": raw_hash(run_result),
        "batch_manifest_reference": str(plan.relative_to(evidence_root)), "batch_manifest_sha256": raw_hash(plan),
        "batch_ledger_reference": str(ledger.relative_to(evidence_root)), "batch_ledger_sha256": raw_hash(ledger),
        "context_manifest_reference": str(context_manifest.relative_to(evidence_root)), "context_manifest_sha256": raw_hash(context_manifest),
        "deployment_identity_reference": str(deployment.relative_to(evidence_root)), "deployment_identity_sha256": raw_hash(deployment),
        "attempts": sorted(attempts, key=lambda item: item["relation_index"]),
    }
