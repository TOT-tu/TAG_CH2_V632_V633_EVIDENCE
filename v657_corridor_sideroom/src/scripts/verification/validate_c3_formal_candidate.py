#!/usr/bin/env python3
"""Standalone structural validator for a C3-3-B candidate directory."""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "c3"))
from c3_formal_matrix_model import format_csv_value
from reference_data import CSV_FIELDS, expected_edges, matrix_identity, matrix_rows, sha_bytes


class CandidateError(RuntimeError): pass

HEX64 = re.compile(r"[0-9a-f]{64}\Z")
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
FLOAT_FIELDS = {"requested_start_x","requested_start_y","requested_start_yaw","requested_goal_x","requested_goal_y","requested_goal_yaw","target_information_gain","heuristic_cost","path_polyline_length_m","start_endpoint_deviation_m","goal_endpoint_deviation_m","refined_length_m","reference_cost"}

def sha(value, field):
    if not isinstance(value, str) or HEX64.fullmatch(value) is None:
        fail(f"invalid sha256 field: {field}")
    return value

def git_sha(value, field):
    if not isinstance(value, str) or HEX40.fullmatch(value) is None:
        fail(f"invalid git sha field: {field}")
    return value

def safe_ref(value, field):
    if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
        fail(f"unsafe reference: {field}")
    return value


def fail(message: str) -> None: raise CandidateError(message)


def regular(path: Path) -> None:
    if path.is_symlink() or not path.is_file(): fail(f"missing/non-regular file: {path.name}")


def read_json(path: Path) -> dict:
    regular(path)
    try: value = json.loads(path.read_text())
    except json.JSONDecodeError as error: fail(f"invalid JSON {path.name}: {error}")
    if not isinstance(value, dict): fail(f"JSON object required: {path.name}")
    return value


def read_edge(path: Path, manifest: dict) -> list[dict]:
    regular(path)
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.reader(stream); header = next(reader, None); raw = list(reader)
    if header != CSV_FIELDS: fail("edge CSV field order/duplicate/extra column mismatch")
    rows = [dict(zip(header, values)) for values in raw]
    if any(len(values) != len(header) for values in raw): fail("edge CSV column count mismatch")
    m = manifest["node_count"] - 1
    if len(rows) != m * m: fail("edge row count mismatch")
    expected = sorted(expected_edges(m)); typed_rows=[]
    manifest_rel = {(r.get("source_node_id"), r.get("target_node_id")): r for r in manifest.get("identity_payload", {}).get("relations", [])}
    for i,row in enumerate(rows):
        if row.get("schema_version") != "1": fail("EDGE_SCHEMA_VERSION_INVALID")
        try: edge=(int(row["source_node_id"]),int(row["target_node_id"]))
        except (TypeError, ValueError): fail("invalid edge node id")
        if edge != expected[i]: fail("edge ordering/coverage mismatch")
        if row["final_status"] != "SUCCESS" or row["l2_query_validity"] != "L2_QUERY_VALID": fail("formal candidate contains non-success edge")
        for field in FLOAT_FIELDS:
            if not row[field] or not math.isfinite(float(row[field])) or float(row[field]) < 0 and field in {"path_polyline_length_m","start_endpoint_deviation_m","goal_endpoint_deviation_m","refined_length_m","reference_cost"}: fail(f"invalid finite value {field}")
        if int(row["path_point_count"]) <= 0 or row["failure_reason"] != "": fail("invalid successful edge fields")
        for field in ("problem_id", "reference_context_id", "relation_identity", "selected_attempt_id", "attempt_audit_sha256", "path_evidence_sha256"):
            sha(row[field], field) if field not in ("selected_attempt_id",) else sha(row[field], field)
        if row["problem_id"] != manifest.get("problem_id") or row["reference_context_id"] != manifest.get("reference_context_id"): fail("edge identity mismatch")
        ident = manifest_rel.get(edge)
        if not ident or row["relation_identity"] != ident.get("relation_identity") or row["reference_cost"] == "": fail("edge relation identity mismatch")
        typed=dict(row)
        for field in FLOAT_FIELDS: typed[field]=float(row[field])
        for field in ("schema_version","source_node_id","target_node_id","path_point_count"):
            typed[field] = int(row[field])
        typed_rows.append(typed)
    return typed_rows


def validate_candidate_m2_structure(manifest: dict, rows: list[dict],
                                    attempts: list[dict]) -> int:
    """Validate scale-independent directed-edge and attempt coverage."""
    node_count = manifest.get("node_count")
    if (type(node_count) is not int or node_count < 2 or
            manifest.get("legal_relation_count") != (node_count - 1) ** 2):
        fail("manifest M² count invalid")
    m = node_count - 1; count = m * m
    row_edges = [(r.get("source_node_id"), r.get("target_node_id")) for r in rows]
    if len(rows) != count or row_edges != sorted(expected_edges(m)):
        fail("edge ordering/coverage mismatch")
    if any(r.get("final_status") != "SUCCESS" or
           r.get("l2_query_validity") != "L2_QUERY_VALID" or
           not isinstance(r.get("reference_cost"), (int, float)) or
           isinstance(r.get("reference_cost"), bool) or
           not math.isfinite(float(r["reference_cost"])) for r in rows):
        fail("formal candidate contains non-success or invalid-cost edge")
    if not isinstance(attempts, list) or len(attempts) != count:
        fail("provenance coverage mismatch")
    if (len({a.get("selected_attempt_id") for a in attempts}) != count or
            {a.get("query_id") for a in attempts} != set(range(1, count + 1)) or
            {a.get("relation_index") for a in attempts} != set(range(count))):
        fail("attempt/query/index coverage mismatch")
    attempt_edges = {(a.get("source_node_id"), a.get("target_node_id")) for a in attempts}
    if attempt_edges != expected_edges(m):
        fail("provenance edge uniqueness mismatch")
    expected_query_ids = {
        edge: sequence + 1 for sequence, edge in enumerate(sorted(expected_edges(m)))}
    for attempt in attempts:
        edge = (attempt.get("source_node_id"), attempt.get("target_node_id"))
        if (type(attempt.get("query_id")) is not int or
                attempt["query_id"] != expected_query_ids[edge]):
            fail("QUERY_ID_EDGE_BINDING_INVALID")
    return m


def validate(directory: Path) -> dict:
    directory=directory.resolve()
    files=("edge_reference_costs.csv","reference_matrix.csv","reference_status_matrix.csv","provenance.json","reference_manifest.json","validation_report.json")
    for name in files: regular(directory/name)
    manifest=read_json(directory/"reference_manifest.json")
    if manifest.get("schema_version") != 1 or manifest.get("dataset_status") != "FORMAL_C3_BATCH_PENDING_L3": fail("dataset status/schema invalid")
    if manifest.get("l3_qualification") != "NOT_GRANTED_PENDING_C3_3_C": fail("L3 status invalid")
    if manifest.get("relation_accounting_complete") is not True or manifest.get("query_coverage_complete") is not True or manifest.get("all_reference_costs_valid") is not True: fail("coverage flags invalid")
    hashes=manifest.get("file_sha256")
    official=("edge_reference_costs.csv","reference_matrix.csv","reference_status_matrix.csv","provenance.json")
    if not isinstance(hashes,dict) or set(hashes)!=set(official): fail("manifest hash set invalid")
    for name in official:
        if sha_bytes((directory/name).read_bytes()) != hashes[name]: fail(f"file hash mismatch: {name}")
    for field in ("problem_id", "reference_context_id", "reference_matrix_id"): sha(manifest.get(field), field)
    for field in ("execution_source_sha", "builder_source_sha"): git_sha(manifest.get(field), field)
    if not isinstance(manifest.get("identity_payload"), dict): fail("identity payload missing")
    rows=read_edge(directory/"edge_reference_costs.csv",manifest)
    matrix_id,identity=matrix_identity(rows,manifest["node_count"]-1,manifest["problem_id"],manifest["reference_context_id"])
    if matrix_id != manifest.get("reference_matrix_id") or identity != manifest.get("identity_payload"): fail("matrix identity mismatch")
    values,statuses=matrix_rows(rows,manifest["node_count"]-1)
    def raw_csv(path):
        with path.open(newline="",encoding="utf-8") as s:return list(csv.reader(s))
    expected_values=[[format_csv_value("matrix_value",v) if isinstance(v,float) else str(v) for v in row] for row in values]
    expected_status=[[str(v) for v in row] for row in statuses]
    if raw_csv(directory/"reference_matrix.csv") != expected_values: fail("numeric matrix mismatch")
    if raw_csv(directory/"reference_status_matrix.csv") != expected_status: fail("status matrix mismatch")
    provenance=read_json(directory/"provenance.json")
    for field in ("dataset_status","batch_id","problem_id","reference_context_id","execution_source_sha","builder_source_sha","source_evidence_type"):
        if provenance.get(field) != manifest.get(field) and field not in {"source_evidence_type"}: fail("provenance identity mismatch")
    if provenance.get("source_evidence_type") != "REAL_ROS_VERIFIED": fail("provenance source type mismatch")
    for field in ("run_result_sha256","batch_manifest_sha256","batch_ledger_sha256","context_manifest_sha256","deployment_identity_sha256"): sha(provenance.get(field), field)
    for field in ("run_result_reference","batch_manifest_reference","batch_ledger_reference","context_manifest_reference","deployment_identity_reference"): safe_ref(provenance.get(field), field)
    attempts=provenance.get("attempts")
    validate_candidate_m2_structure(manifest, rows, attempts)
    by_edge={(a.get("source_node_id"),a.get("target_node_id")):a for a in attempts}
    for row in rows:
        a=by_edge[(row["source_node_id"],row["target_node_id"])]
        if a.get("attempt_identity_kind") != "C3_IMMUTABLE_BATCH" or a.get("selected_attempt_id") != row["selected_attempt_id"] or a.get("relation_identity") != row["relation_identity"]: fail("provenance attempt binding mismatch")
        if type(a.get("relation_index")) is not int or a.get("relation_index") not in range(len(rows)): fail("RELATION_INDEX_BINDING_INVALID")
        for field in ("selected_attempt_id","relation_identity","request_sha256","audit_sha256","execution_proof_sha256","pre_query_qualification_sha256"): sha(a.get(field), field)
        if a.get("query_id", 0) <= 0: fail("invalid query id")
        for field in ("request_reference","audit_reference","execution_proof_reference","pre_query_qualification_reference"): safe_ref(a.get(field), field)
        if a.get("audit_sha256") != row["attempt_audit_sha256"] or a.get("path_xy_sha256") != row["path_evidence_sha256"]: fail("edge/provenance hash mismatch")
    report=read_json(directory/"validation_report.json")
    for field in ("dataset_status","batch_id","execution_source_sha","builder_source_sha","reference_matrix_id","relation_accounting_complete","query_coverage_complete","all_reference_costs_valid"):
        if report.get(field) != manifest.get(field): fail("validation report identity mismatch")
    if report.get("source_evidence_type") != "REAL_ROS_VERIFIED" or report.get("structure_status") != "PASS" or report.get("builder_source_recomputation_status") != "PASS" or report.get("formal_candidate_published") is not True or report.get("l3_qualification") != "NOT_GRANTED_PENDING_C3_3_C" or report.get("reference_matrix_id") != matrix_id: fail("validation report mismatch")
    return {"status":"PASS","structure_status":"PASS","reference_matrix_id":matrix_id,"relation_count":len(rows),"l3_qualification":manifest["l3_qualification"]}


def main():
    parser=argparse.ArgumentParser(); parser.add_argument("--directory",type=Path,required=True); args=parser.parse_args()
    try: print(json.dumps(validate(args.directory),sort_keys=True)); return 0
    except (CandidateError,ValueError,KeyError,OSError) as error: print(json.dumps({"status":"FAIL","error":str(error)},sort_keys=True)); return 1


if __name__ == "__main__": raise SystemExit(main())
