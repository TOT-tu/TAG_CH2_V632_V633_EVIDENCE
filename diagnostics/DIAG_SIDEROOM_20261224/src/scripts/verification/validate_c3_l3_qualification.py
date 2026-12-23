#!/usr/bin/env python3
"""Independent structure/full verifier for C3-3-C qualification packages."""
from __future__ import annotations
import argparse, hashlib, json, re, subprocess
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT/"c3"))
from c3_l3_qualification import qualify
from reference_data import expected_edges
from validate_c3_formal_candidate import validate as validate_candidate
HEX40=re.compile(r"[0-9a-f]{40}\Z"); HEX64=re.compile(r"[0-9a-f]{64}\Z")
OFFICIAL_CANDIDATE_FILES={"edge_reference_costs.csv","reference_matrix.csv","reference_status_matrix.csv","reference_manifest.json","provenance.json","validation_report.json"}
PACKAGE_FILES={"l3_qualification.json","evidence_index.json","verification_report.json"}
def digest(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def regular(p):
    p=Path(p)
    if p.is_symlink() or not p.is_file(): raise ValueError(f"unsafe/non-regular file: {p}")
def strict(path):
    regular(path)
    def hook(pairs):
        d={}
        for k,v in pairs:
            if k in d: raise ValueError(f"duplicate JSON key: {k}")
            d[k]=v
        return d
    return json.loads(Path(path).read_text(), object_pairs_hook=hook, parse_constant=lambda x: (_ for _ in ()).throw(ValueError(f"nonfinite JSON: {x}")))
def validate_structure(directory,dataset=None):
    d=Path(directory).resolve()
    if {p.name for p in d.iterdir() if p.is_file()} != PACKAGE_FILES: raise ValueError("PACKAGE_FILE_SET_INVALID")
    q=strict(d/"l3_qualification.json"); e=strict(d/"evidence_index.json"); r=strict(d/"verification_report.json")
    for k in ("problem_id","reference_context_id","batch_id","reference_matrix_id","qualification_status","execution_source_sha","builder_source_sha","verifier_source_sha","python_version","candidate_file_sha256","evidence_index_sha256","verification_report_sha256","schema_version","task_id"):
        if k not in q: raise ValueError("QUALIFICATION_FIELD_MISSING:"+k)
    for k in ("execution_source_sha","builder_source_sha","verifier_source_sha"):
        if not isinstance(q[k],str) or not HEX40.fullmatch(q[k]): raise ValueError("INVALID_GIT_SHA:"+k)
    if set(q["candidate_file_sha256"]) != OFFICIAL_CANDIDATE_FILES: raise ValueError("CANDIDATE_FILE_SHA_SET_INVALID")
    for k,v in q["candidate_file_sha256"].items():
        if not isinstance(v,str) or not HEX64.fullmatch(v): raise ValueError("INVALID_FILE_SHA:"+k)
        if dataset is not None and digest(Path(dataset)/k)!=v: raise ValueError("CANDIDATE_FILE_BINDING_INVALID:"+k)
    if digest(d/"evidence_index.json") != q["evidence_index_sha256"] or digest(d/"verification_report.json") != q["verification_report_sha256"]: raise ValueError("PACKAGE_SHA_MISMATCH")
    if q["problem_id"]!=e.get("problem_id") or q["reference_context_id"]!=e.get("reference_context_id") or q["batch_id"]!=e.get("batch_id"): raise ValueError("PACKAGE_SOURCE_IDENTITY_MISMATCH")
    if q["reference_matrix_id"]!=r.get("reference_matrix_id"): raise ValueError("PACKAGE_MATRIX_ID_MISMATCH")
    attempts=e.get("attempts",[])
    if not isinstance(attempts,list) or not attempts: raise ValueError("ATTEMPT_COVERAGE_INVALID")
    if dataset is not None:
        candidate_result=validate_candidate(Path(dataset))
        manifest=strict(Path(dataset)/"reference_manifest.json")
        m=manifest.get("node_count",0)-1
        if (type(m) is not int or m < 1 or manifest.get("legal_relation_count") != m*m or
                q["problem_id"] != manifest.get("problem_id") or
                q["reference_context_id"] != manifest.get("reference_context_id") or
                q["batch_id"] != manifest.get("batch_id") or
                q["reference_matrix_id"] != manifest.get("reference_matrix_id") or
                candidate_result.get("reference_matrix_id") != q["reference_matrix_id"]):
            raise ValueError("CERTIFICATE_CANDIDATE_IDENTITY_INVALID")
        provenance=strict(Path(dataset)/"provenance.json")
        candidate_attempts={(a.get("source_node_id"),a.get("target_node_id")):a
                            for a in provenance.get("attempts",[])}
    else:
        nodes={value for a in attempts for value in (a.get("source_node_id"),a.get("target_node_id"))
               if type(value) is int}
        if not nodes or 0 not in nodes or nodes != set(range(max(nodes)+1)):
            raise ValueError("ATTEMPT_NODE_SET_INVALID")
        m=max(nodes)
    count=m*m
    edges={(a.get("source_node_id"),a.get("target_node_id")) for a in attempts}
    if (len(attempts) != count or edges != expected_edges(m) or
            {a.get("query_id") for a in attempts} != set(range(1,count+1)) or
            {a.get("relation_index") for a in attempts} != set(range(count))):
        raise ValueError("ATTEMPT_COVERAGE_INVALID")
    for attempt in attempts:
        if (not isinstance(attempt.get("relation_identity"),str) or
                HEX64.fullmatch(attempt["relation_identity"]) is None or
                not isinstance(attempt.get("attempt_id"),str) or
                HEX64.fullmatch(attempt["attempt_id"]) is None):
            raise ValueError("ATTEMPT_IDENTITY_INVALID")
        if dataset is not None:
            candidate=candidate_attempts.get(
                (attempt["source_node_id"],attempt["target_node_id"]))
            if (candidate is None or
                    candidate.get("relation_index") != attempt["relation_index"] or
                    candidate.get("relation_identity") != attempt["relation_identity"] or
                    candidate.get("selected_attempt_id") != attempt["attempt_id"] or
                    candidate.get("query_id") != attempt["query_id"]):
                raise ValueError("CERTIFICATE_ATTEMPT_CANDIDATE_BINDING_INVALID")
    return q,e,r
def validate_package(directory,dataset=None,mode="structure",problem=None,context=None,evidence_root=None,batch_id=None,algorithm_repo=None,probe=None):
    q,e,r=validate_structure(directory,dataset)
    if mode=="structure": return {"status":"PASS","structure_status":"PASS","verification_level":"STRUCTURE_VERIFIED","full_evidence_status":"NOT_CHECKED","qualification_status":q.get("qualification_status")}
    if mode!="full": raise ValueError("MODE_INVALID")
    if any(x is None for x in (problem,context,evidence_root,batch_id,algorithm_repo,probe)): raise ValueError("EVIDENCE_UNAVAILABLE: full mode requires source inputs")
    current=subprocess.run(["git","-C",str(algorithm_repo),"rev-parse","HEAD"],text=True,stdout=subprocess.PIPE,check=True).stdout.strip()
    result=qualify(dataset,problem,context,evidence_root,batch_id,algorithm_repo,probe,current)
    rq,re,rr=result["qualification"],result["evidence_index"],result["verification_report"]
    if q.get("qualification_status") != rq.get("qualification_status") or rq.get("qualification_status") != "REFERENCE_DATA_VALID": raise ValueError("QUALIFICATION_STATUS_MISMATCH")
    if q["reference_matrix_id"]!=rq["reference_matrix_id"] or q["candidate_file_sha256"]!=rq["candidate_file_sha256"] or q["problem_id"]!=rq["problem_id"] or q["reference_context_id"]!=rq["reference_context_id"] or q["batch_id"]!=rq["batch_id"]: raise ValueError("CERTIFICATE_SOURCE_RECOMPUTATION_MISMATCH")
    for field in ("execution_source_sha","builder_source_sha","dataset_status_at_verification","candidate_l3_status_at_verification","relation_accounting_complete","query_coverage_complete","all_reference_costs_valid","schema_version","task_id","qualification_scope"):
        if q.get(field) != rq.get(field): raise ValueError("QUALIFICATION_FIELD_MISMATCH:"+field)
    if any(q.get(field) is not True for field in ("relation_accounting_complete","query_coverage_complete","all_reference_costs_valid")): raise ValueError("QUALIFICATION_COVERAGE_INVALID")
    if e.get("attempts") != re.get("attempts"): raise ValueError("CERTIFICATE_ATTEMPT_RECOMPUTATION_MISMATCH")
    if e.get("source_evidence_root_identity") != re.get("source_evidence_root_identity") or e.get("source_file_inventory") != re.get("source_file_inventory"): raise ValueError("EVIDENCE_INDEX_SOURCE_INVENTORY_MISMATCH")
    if r.get("relations") != rr.get("relations"): raise ValueError("CERTIFICATE_RELATION_RECOMPUTATION_MISMATCH")
    if r.get("qualification_status") != rr.get("qualification_status") or rr.get("qualification_status") != "REFERENCE_DATA_VALID": raise ValueError("VERIFICATION_REPORT_STATUS_MISMATCH")
    if r.get("verification_level") != rr.get("verification_level") or rr.get("verification_level") != "FULL_EVIDENCE_VERIFIED": raise ValueError("VERIFICATION_REPORT_LEVEL_MISMATCH")
    for field in ("source_validation","batch_validation","attempt_validation","cost_validation","matrix_validation","publication_validation"):
        if r.get(field) != rr.get(field) or rr.get(field) != "PASS": raise ValueError("VERIFICATION_REPORT_FIELD_MISMATCH:"+field)
    if subprocess.run(["git","-C",str(algorithm_repo),"cat-file","-e",q["verifier_source_sha"]+"^{commit}"],check=False).returncode != 0: raise ValueError("CERTIFICATE_VERIFIER_SOURCE_UNAVAILABLE")
    return {"status":"PASS","structure_status":"PASS","full_evidence_status":"PASS","verification_level":"FULL_EVIDENCE_VERIFIED","qualification_status":"REFERENCE_DATA_VALID"}
def main():
    p=argparse.ArgumentParser(); p.add_argument("--directory",required=True,type=Path); p.add_argument("--dataset",type=Path); p.add_argument("--mode",choices=("structure","full"),default="structure"); p.add_argument("--problem",type=Path); p.add_argument("--context",type=Path); p.add_argument("--evidence-root",type=Path); p.add_argument("--batch-id"); p.add_argument("--algorithm-repo",type=Path); p.add_argument("--probe",type=Path); a=p.parse_args()
    try: print(json.dumps(validate_package(a.directory,a.dataset,a.mode,a.problem,a.context,a.evidence_root,a.batch_id,a.algorithm_repo,a.probe),sort_keys=True)); return 0
    except Exception as e: print(json.dumps({"status":"FAIL","error":str(e)},sort_keys=True)); return 1
if __name__=="__main__": raise SystemExit(main())
