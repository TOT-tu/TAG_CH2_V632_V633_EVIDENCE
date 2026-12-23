#!/usr/bin/env python3
"""Layered C3-1 structure and full-evidence validation (offline only)."""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import re
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "c3"))
from reference_data import (CSV_FIELDS, STATUSES, ValidationError, build_edges,
                            build_provenance, expected_edges, load_inputs,
                            matrix_identity, matrix_rows, require_real_evidence,
                            sha_bytes, strict_json)

OFFICIAL_FILES = ("edge_reference_costs.csv", "reference_matrix.csv",
                  "reference_status_matrix.csv", "provenance.json")
FLOAT_FIELDS = ("requested_start_x", "requested_start_y", "requested_start_yaw",
                "requested_goal_x", "requested_goal_y", "requested_goal_yaw",
                "target_information_gain", "heuristic_cost", "path_polyline_length_m",
                "start_endpoint_deviation_m", "goal_endpoint_deviation_m",
                "refined_length_m", "reference_cost")


def regular_file(path: Path) -> None:
    try: mode = path.lstat().st_mode
    except FileNotFoundError: raise ValidationError(f"missing required file: {path.name}")
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        raise ValidationError(f"required file is not a regular non-symlink: {path.name}")


def _int(value: str, field: str) -> int:
    if not value or value.strip() != value: raise ValidationError(f"invalid integer field {field}")
    try: result = int(value)
    except ValueError as error: raise ValidationError(f"invalid integer field {field}") from error
    if str(result) != value: raise ValidationError(f"non-canonical integer field {field}")
    return result


def _float(value: str, field: str, optional: bool = False) -> float | str:
    if optional and value == "": return ""
    try: result = float(value)
    except ValueError as error: raise ValidationError(f"invalid numeric field {field}") from error
    if not math.isfinite(result): raise ValidationError(f"non-finite numeric field {field}")
    return result


def read_edges(path: Path, problem_id: str, context_id: str, m: int) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != CSV_FIELDS: raise ValidationError("edge CSV field order mismatch")
        raw = list(reader)
    expected_order = sorted(expected_edges(m)); rows = []
    if len(raw) != m * m: raise ValidationError("M² relation count mismatch")
    for index, row in enumerate(raw):
        if set(row) != set(CSV_FIELDS) or any(value is None for value in row.values()):
            raise ValidationError("malformed edge CSV row")
        typed = dict(row)
        typed["schema_version"] = _int(row["schema_version"], "schema_version")
        typed["source_node_id"] = _int(row["source_node_id"], "source_node_id")
        typed["target_node_id"] = _int(row["target_node_id"], "target_node_id")
        typed["path_point_count"] = "" if row["path_point_count"] == "" else _int(row["path_point_count"], "path_point_count")
        for field in FLOAT_FIELDS:
            typed[field] = _float(row[field], field, field in FLOAT_FIELDS[8:])
        edge = (typed["source_node_id"], typed["target_node_id"])
        if edge != expected_order[index]: raise ValidationError("edge rows are not in fixed canonical order")
        if typed["schema_version"] != 1 or row["problem_id"] != problem_id or row["reference_context_id"] != context_id:
            raise ValidationError(f"edge identity/schema binding mismatch {edge}")
        if row["final_status"] not in STATUSES - {"NOT_APPLICABLE"}: raise ValidationError(f"unknown final status {row['final_status']}")
        if row["planner_use_start"] not in ("true", "false"): raise ValidationError("invalid planner_use_start")
        if row["final_status"] == "SUCCESS":
            if row["l2_query_validity"] != "L2_QUERY_VALID" or typed["reference_cost"] == "" or typed["path_point_count"] == "":
                raise ValidationError(f"successful edge lacks valid finite cost/path {edge}")
            if not row["path_evidence_sha256"] or row["failure_reason"]: raise ValidationError("SUCCESS evidence fields invalid")
        else:
            if typed["reference_cost"] != "" or typed["path_point_count"] != "" or row["path_evidence_sha256"]:
                raise ValidationError(f"failed edge has finite cost or path evidence {edge}")
            if not row["failure_reason"]: raise ValidationError("failed edge lacks reason")
        rows.append(typed)
    return rows


def _read_matrix(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8") as stream: return list(csv.reader(stream))


def validate_dataset(dataset: Path) -> dict:
    dataset = dataset.resolve()
    for name in ("reference_manifest.json", *OFFICIAL_FILES): regular_file(dataset / name)
    manifest = strict_json(dataset / "reference_manifest.json")
    if manifest.get("schema_version") != 1 or manifest.get("dataset_status") != "C2_SAMPLE_DERIVED":
        raise ValidationError("unsupported manifest schema or dataset status")
    hashes = manifest.get("file_sha256")
    if not isinstance(hashes, dict) or set(hashes) != set(OFFICIAL_FILES):
        raise ValidationError("manifest official file list mismatch")
    for name in OFFICIAL_FILES:
        if hashes[name] != sha_bytes((dataset / name).read_bytes()):
            raise ValidationError(f"manifest SHA-256 mismatch: {name}")
    if type(manifest.get("node_count")) is not int or manifest["node_count"] < 2:
        raise ValidationError("invalid node_count")
    m = manifest["node_count"] - 1
    if manifest.get("legal_relation_count") != m * m: raise ValidationError("legal relation count mismatch")
    rows = read_edges(dataset / "edge_reference_costs.csv", manifest["problem_id"], manifest["reference_context_id"], m)
    matrix_id, identity = matrix_identity(rows, m, manifest["problem_id"], manifest["reference_context_id"])
    if matrix_id != manifest.get("reference_matrix_id") or identity != manifest.get("identity_payload"):
        raise ValidationError("reference_matrix_id or identity payload mismatch")
    values, statuses = matrix_rows(rows, m)
    if _read_matrix(dataset / "reference_matrix.csv") != [[str(v) for v in row] for row in values]:
        raise ValidationError("reference matrix semantic/deterministic mismatch")
    if _read_matrix(dataset / "reference_status_matrix.csv") != [[str(v) for v in row] for row in statuses]:
        raise ValidationError("status matrix semantic/deterministic mismatch")
    provenance = strict_json(dataset / "provenance.json")
    sha_pattern = re.compile(r"[0-9a-f]{64}")
    if (provenance.get("schema_version") != 1 or provenance.get("dataset_status") != "C2_SAMPLE_DERIVED" or
            provenance.get("problem_id") != manifest["problem_id"] or
            provenance.get("reference_context_id") != manifest["reference_context_id"] or
            not sha_pattern.fullmatch(str(provenance.get("run_result_sha256", ""))) or
            provenance.get("run_result_reference") != "run/run_result.json" or
            not all(isinstance(provenance.get(name), str) for name in
                    ("source_problem_directory", "source_context_directory", "source_evidence_directory", "selection_policy"))):
        raise ValidationError("provenance identity/schema mismatch")
    attempts = provenance.get("attempts")
    if not isinstance(attempts, list) or len(attempts) != m * m: raise ValidationError("provenance attempt coverage mismatch")
    by_edge = {(a.get("source_node_id"), a.get("target_node_id")): a for a in attempts if isinstance(a, dict)}
    if len(by_edge) != m * m or set(by_edge) != expected_edges(m): raise ValidationError("provenance duplicate/illegal attempt")
    relation_indices = [a.get("relation_index") for a in attempts]
    selected_ids = [a.get("selected_attempt_id") for a in attempts]
    if sorted(relation_indices) != list(range(m * m)) or len(set(selected_ids)) != m * m:
        raise ValidationError("provenance relation index or selected attempt uniqueness mismatch")
    for row in rows:
        edge = (row["source_node_id"], row["target_node_id"]); attempt = by_edge[edge]
        if (attempt.get("relation_identity") != row["relation_identity"] or
                attempt.get("selected_attempt_id") != row["selected_attempt_id"] or
                attempt.get("attempt_identity_kind") != "HISTORICAL_C2_3_READONLY_DERIVED" or
                attempt.get("audit_sha256") != row["attempt_audit_sha256"] or
                (attempt.get("path_xy_sha256") or "") != row["path_evidence_sha256"]):
            raise ValidationError(f"provenance/edge binding mismatch {edge}")
        if (not isinstance(attempt.get("request_reference"), str) or attempt["request_reference"].startswith("/") or
                not isinstance(attempt.get("audit_reference"), str) or attempt["audit_reference"].startswith("/") or
                type(attempt.get("request_query_id")) is not int or
                attempt.get("request_query_id") != attempt.get("audit_query_id") or
                not sha_pattern.fullmatch(str(attempt.get("request_sha256", ""))) or
                not sha_pattern.fullmatch(str(attempt.get("audit_sha256", "")))):
            raise ValidationError(f"provenance evidence reference/hash/query_id invalid {edge}")
        if row["final_status"] == "SUCCESS" and not sha_pattern.fullmatch(str(attempt.get("path_xy_sha256", ""))):
            raise ValidationError(f"provenance successful path hash invalid {edge}")
    relation_complete = len(rows) == m * m
    query_complete = all(row["selected_attempt_id"] for row in rows)
    all_valid = all(row["final_status"] == "SUCCESS" and row["l2_query_validity"] == "L2_QUERY_VALID" for row in rows)
    for name, actual in (("relation_accounting_complete", relation_complete), ("query_coverage_complete", query_complete),
                         ("all_reference_costs_valid", all_valid)):
        if manifest.get(name) is not actual: raise ValidationError(f"manifest coverage statistic mismatch: {name}")
    return {"status": "PASS", "structure_status": "PASS", "verification_level": "STRUCTURE_VERIFIED",
            "full_evidence_status": "NOT_CHECKED", "reference_matrix_id": matrix_id,
            "relation_count": len(rows), "all_reference_costs_valid": all_valid,
            "l3_qualification": "NOT_GRANTED_IN_C3_1"}


def _same_value(actual, expected, field: str) -> bool:
    if field in FLOAT_FIELDS:
        if actual == "" or expected == "": return actual == expected
        return math.isclose(float(actual), float(expected), rel_tol=1e-12, abs_tol=1e-12)
    return actual == expected


def validate_full(dataset: Path, problem: Path, context: Path, evidence: Path) -> dict:
    structure = validate_dataset(dataset)
    inputs = load_inputs(problem, context, evidence)
    require_real_evidence(inputs)
    expected = build_edges(inputs)
    manifest = strict_json(dataset / "reference_manifest.json")
    actual = read_edges(dataset / "edge_reference_costs.csv", manifest["problem_id"], manifest["reference_context_id"], manifest["node_count"] - 1)
    for index, (published, reconstructed) in enumerate(zip(actual, expected)):
        priority = ("attempt_audit_sha256", "path_evidence_sha256", "selected_attempt_id")
        for field in (*priority, *(name for name in CSV_FIELDS if name not in priority)):
            if not _same_value(published[field], reconstructed[field], field):
                raise ValidationError(f"full evidence edge field mismatch row {index}: {field}")
    if strict_json(dataset / "provenance.json") != build_provenance(inputs):
        raise ValidationError("full evidence provenance/attempt binding mismatch")
    inputs["problem"].assert_source_unchanged()
    return {**structure, "verification_level": "FULL_EVIDENCE_VERIFIED", "full_evidence_status": "PASS",
            "l3_qualification": "NOT_GRANTED_IN_C3_1"}


def validate_validation_report(dataset: Path) -> dict:
    dataset = dataset.resolve(); regular_file(dataset / "validation_report.json")
    manifest = strict_json(dataset / "reference_manifest.json")
    report = strict_json(dataset / "validation_report.json")
    if report.get("reference_matrix_id") != manifest.get("reference_matrix_id"):
        raise ValidationError("validation report matrix identity mismatch")
    if report.get("dataset_status") != "C2_SAMPLE_DERIVED":
        raise ValidationError("validation report dataset status mismatch")
    if (report.get("verification_level") != "FULL_EVIDENCE_VERIFIED" or
            report.get("full_evidence_status") != "PASS"):
        raise ValidationError("validation report evidence level mismatch")
    if report.get("l3_qualification") != "NOT_GRANTED_IN_C3_1":
        raise ValidationError("validation report improperly grants L3")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(); sub = parser.add_subparsers(dest="command", required=True)
    evidence_p = sub.add_parser("evidence")
    for name in ("problem", "context", "evidence"): evidence_p.add_argument(f"--{name}", type=Path, required=True)
    structure_p = sub.add_parser("structure", aliases=["dataset"]); structure_p.add_argument("--directory", type=Path, required=True)
    full = sub.add_parser("full"); full.add_argument("--directory", type=Path, required=True)
    for name in ("problem", "context", "evidence"): full.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "evidence":
            inputs = load_inputs(args.problem, args.context, args.evidence); edges = build_edges(inputs)
            report = {"status": "PASS", "relation_count": len(edges), "problem_id": inputs["problem"].problem_id,
                      "reference_context_id": inputs["summary"]["reference_context_id"],
                      "evidence_type": inputs["summary"].get("evidence_type"),
                      "formal_evidence_qualification": "NOT_GRANTED"}
        elif args.command in ("structure", "dataset"): report = validate_dataset(args.directory)
        else:
            validate_dataset(args.directory)
            unavailable = next((path for path in (args.problem, args.context, args.evidence) if not path.is_dir()), None)
            if unavailable is not None:
                report = {"status": "FAIL", "structure_status": "PASS", "full_evidence_status": "EVIDENCE_UNAVAILABLE",
                          "l3_qualification": "NOT_GRANTED", "error": f"evidence directory unavailable: {unavailable}"}
                print(json.dumps(report, sort_keys=True)); return 2
            report = validate_full(args.directory, args.problem, args.context, args.evidence)
        print(json.dumps(report, sort_keys=True)); return 0
    except (ValidationError, ValueError, KeyError, OSError, TypeError) as error:
        print(json.dumps({"status": "FAIL", "error": str(error)}, sort_keys=True)); return 1


if __name__ == "__main__": raise SystemExit(main())
