"""Independent offline C3-3-C L3 qualification.

This module never executes ROS.  It revalidates immutable source evidence and
compares a published candidate against fresh C1/Batch-derived values.
"""
from __future__ import annotations
import csv, hashlib, json, math, platform, struct
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/verification"), str(ROOT / "scripts/c3")]
from c1_problem_reader import plain, read_c1_problem
from c3_formal_batch_cost import verify_formal_batch, sha256_bytes
from reference_data import independent_path_cost, matrix_identity, relation_identity, canonical_id, expected_edges
from validate_c3_formal_candidate import validate as validate_candidate

HEX64 = set("0123456789abcdef")
def file_sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def binary_equal(a,b): return struct.pack(">d", float(a)) == struct.pack(">d", float(b))
def safe_ref(value):
    p=Path(value)
    if not isinstance(value,str) or not value or p.is_absolute() or ".." in p.parts: raise ValueError("unsafe evidence reference")

def _rows(path):
    with Path(path).open(newline="",encoding="utf-8") as s: return list(csv.DictReader(s))

def qualify(dataset, problem_dir, context_dir, evidence_root, batch_id, algorithm_repo, probe, verification_source_sha):
    dataset=Path(dataset).resolve(); problem=read_c1_problem(problem_dir)
    structural=validate_candidate(dataset)
    verified=verify_formal_batch(problem_dir, context_dir, evidence_root, batch_id, algorithm_repo, probe, verification_source_sha)
    rows=_rows(dataset/"edge_reference_costs.csv")
    relations={ (int(x["source_node_id"]),int(x["target_node_id"])): plain(x) for x in problem.loaded["relations"] }
    source_results={(x["source_node_id"],x["target_node_id"]):x for x in verified["relations"]}
    context_manifest=json.loads((Path(context_dir)/"context_manifest.json").read_text())
    if verified["problem_id"] != problem.problem_id or verified["reference_context_id"] != context_manifest["reference_context_id"] or verified["batch_id"] != batch_id:
        raise ValueError("SOURCE_BINDING_INVALID: verified source identity")
    candidate_manifest=json.loads((dataset/"reference_manifest.json").read_text())
    if any(candidate_manifest.get(k) != verified.get(k) for k in ("problem_id","reference_context_id","batch_id")):
        raise ValueError("SOURCE_BINDING_INVALID: candidate manifest identity")
    prov=json.loads((dataset/"provenance.json").read_text())
    attempts={(a["source_node_id"],a["target_node_id"]):a for a in prov["attempts"]}
    rel_results=[]; evidence_attempts=[]
    numeric_fields=("requested_start_x","requested_start_y","requested_start_yaw","requested_goal_x","requested_goal_y","requested_goal_yaw","target_information_gain","heuristic_cost")
    for row in rows:
        edge=(int(row["source_node_id"]),int(row["target_node_id"])); rel=relations[edge]; src=source_results[edge]; att=attempts[edge]
        audit_path=Path(evidence_root)/att["audit_reference"]; request_path=Path(evidence_root)/att["request_reference"]
        audit=json.loads(audit_path.read_text()); request=json.loads(request_path.read_text()); action=audit["action"]
        if row["relation_identity"] != relation_identity(rel) or att["relation_identity"] != row["relation_identity"]: raise ValueError("relation identity mismatch")
        source_binding={"relation_index":"relation_index","selected_attempt_id":"attempt_id","query_id":"query_id","request_sha256":"request_sha256","audit_sha256":"audit_sha256","execution_proof_sha256":"execution_proof_sha256","pre_query_qualification_sha256":"pre_query_qualification_sha256"}
        if any(att.get(k) != src.get(v) for k,v in source_binding.items()):
            raise ValueError("ATTEMPT_SOURCE_BINDING_INVALID")
        prefix=f"run/batches/batch_{batch_id}/attempts/{att['selected_attempt_id']}/"
        expected_refs={"request_reference":prefix+"controlled_request.json","audit_reference":prefix+"controlled_query_audit.json","execution_proof_reference":prefix+"execution_proof.json","pre_query_qualification_reference":f"run/batches/batch_{batch_id}/work/{att['selected_attempt_id']}/pre_query_qualification.json"}
        if any(att.get(k) != v for k,v in expected_refs.items()): raise ValueError("ATTEMPT_SOURCE_REFERENCE_INVALID")
        for f in numeric_fields:
            if not binary_equal(row[f], rel[f]): raise ValueError("C1 identity binary64 mismatch: "+f)
        for f, expected in (("frame_id",rel["frame_id"]),("planner_id",rel["planner_id"]),("planner_use_start",str(rel["planner_use_start"]).lower())):
            if row[f] != expected: raise ValueError("relation identity mismatch: "+f)
        metrics=independent_path_cost(request, action, plain(problem.loaded["configuration"]["values"]))
        raw_path_hash=canonical_id(action.get("raw_path"))
        if row["path_evidence_sha256"] != raw_path_hash or att.get("path_xy_sha256") != raw_path_hash: raise ValueError("PATH_SOURCE_BINDING_INVALID")
        for f, key in (("path_point_count","path_point_count"),("path_polyline_length_m","path_polyline_length_m"),("start_endpoint_deviation_m","start_endpoint_deviation_m"),("goal_endpoint_deviation_m","goal_endpoint_deviation_m"),("refined_length_m","refined_length_m"),("reference_cost","reference_cost")):
            if f=="path_point_count":
                ok=int(row[f])==metrics[key]
            else: ok=binary_equal(row[f],metrics[key])
            if not ok: raise ValueError("independent numeric mismatch: "+f)
        rel_results.append({"source_node_id":edge[0],"target_node_id":edge[1],"independent_reference_cost":metrics["reference_cost"],"published_reference_cost":float(row["reference_cost"]),"binary64_identity_pass":binary_equal(row["reference_cost"],metrics["reference_cost"]),"audit_cost_comparison_pass":src["cost_comparison_pass"],"attempt_source_binding_pass":True})
        evidence_attempts.append({"relation_index":att["relation_index"],"source_node_id":edge[0],"target_node_id":edge[1],"relation_identity":row["relation_identity"],"attempt_id":att["selected_attempt_id"],"query_id":att["query_id"],"request_sha256":file_sha(request_path),"audit_sha256":file_sha(audit_path),"execution_proof_sha256":att["execution_proof_sha256"],"path_xy_sha256":att["path_xy_sha256"],"independent_reference_cost":metrics["reference_cost"]})
    numeric = {"reference_cost","requested_start_x","requested_start_y","requested_start_yaw","requested_goal_x","requested_goal_y","requested_goal_yaw","target_information_gain","heuristic_cost","path_polyline_length_m","start_endpoint_deviation_m","goal_endpoint_deviation_m","refined_length_m"}
    integer = {"schema_version","source_node_id","target_node_id","path_point_count"}
    typed_rows=[]
    for raw in rows:
        typed_rows.append({k: (float(v) if k in numeric else int(v) if k in integer else v) for k,v in raw.items()})
    matrix_id, identity=matrix_identity(typed_rows, len(problem.loaded["candidates"]["candidates"]), problem.problem_id, prov["reference_context_id"])
    if matrix_id != structural["reference_matrix_id"]: raise ValueError("matrix identity mismatch")
    six={n:file_sha(dataset/n) for n in ("edge_reference_costs.csv","reference_matrix.csv","reference_status_matrix.csv","provenance.json","reference_manifest.json","validation_report.json")}
    evidence_index={"problem_id":problem.problem_id,"reference_context_id":prov["reference_context_id"],"batch_id":batch_id,"source_evidence_root_identity":verified["evidence_inventory_sha256"],"source_file_inventory":verified["evidence_inventory"],"attempts":sorted(evidence_attempts,key=lambda x:x["relation_index"])}
    recorded=len(rows); attempted=len(verified["relations"]); valid=sum(1 for x in rel_results if x["binary64_identity_pass"])
    relation_complete=recorded==len(expected_edges(len(problem.loaded["candidates"]["candidates"])))
    query_complete=attempted==recorded
    costs_valid=valid==recorded
    complete=relation_complete and query_complete and costs_valid
    report={"verification_level":"FULL_EVIDENCE_VERIFIED","source_validation":"PASS","batch_validation":"PASS","attempt_validation":"PASS","cost_validation":"PASS","matrix_validation":"PASS","publication_validation":"PASS","reference_matrix_id":matrix_id,"relations":sorted(rel_results,key=lambda x:(x["source_node_id"],x["target_node_id"])),"qualification_status":"REFERENCE_DATA_VALID" if complete else "REFERENCE_DATA_INCOMPLETE","limitations":["Controlled Context scope only","strict map-source equivalence and algorithm performance are not certified"]}
    return {"qualification":{"schema_version":1,"task_id":"TAG_CH2-C3-3-C","qualification_status":"REFERENCE_DATA_VALID" if complete else "REFERENCE_DATA_INCOMPLETE","reference_matrix_id":matrix_id,"problem_id":problem.problem_id,"reference_context_id":prov["reference_context_id"],"batch_id":batch_id,"dataset_status_at_verification":"FORMAL_C3_BATCH_PENDING_L3","candidate_l3_status_at_verification":structural["l3_qualification"],"candidate_file_sha256":six,"execution_source_sha":prov["execution_source_sha"],"builder_source_sha":prov["builder_source_sha"],"verifier_source_sha":verification_source_sha,"python_version":platform.python_version(),"relation_accounting_complete":relation_complete,"query_coverage_complete":query_complete,"all_reference_costs_valid":costs_valid,"qualification_scope":"Specified C1 problem and Controlled Context only"},"evidence_index":evidence_index,"verification_report":report}
