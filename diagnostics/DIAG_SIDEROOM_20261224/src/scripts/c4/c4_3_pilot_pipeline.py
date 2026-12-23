#!/usr/bin/env python3
"""Production C4-3 selection gate and conditional C3/C4 tool-chain orchestration."""
from __future__ import annotations
import hashlib,json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c3"),str(ROOT/"scripts/c4")]
from c1_problem_reader import read_c1_problem

def require(v,m):
    if not v: raise ValueError(m)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def validate_frozen_selection(root,expected_protocol,expected_config,expected_manifest_sha,slot,problem_id,problem_dir,allow_test=False):
    root=Path(root);manifest_path=root/"capture_records_manifest.json"
    require(sha(manifest_path)==expected_manifest_sha,"SELECTION_MANIFEST_SHA_MISMATCH")
    manifest=json.loads(manifest_path.read_text());require(manifest["selection_protocol_id"]==expected_protocol,"SELECTION_PROTOCOL_MISMATCH");require(manifest["capture_configuration_id"]==expected_config,"CAPTURE_CONFIGURATION_MISMATCH")
    for name,expected in manifest["files"].items(): require(sha(root/name)==expected,"SELECTION_FILE_SHA_MISMATCH:"+name)
    selected=json.loads((root/"selection_result.json").read_text());require(selected.get("evidence_type")!="SYNTHETIC_TEST_ONLY" or allow_test,"SYNTHETIC_SELECTION_FORBIDDEN")
    matches=[x for x in selected.get("records",[]) if x.get("pilot_slot_id")==slot and x.get("problem_id")==problem_id and x.get("selection_status")=="SELECTED_PRE_QUERY"]
    require(len(matches)==1,"SELECTED_PROBLEM_NOT_UNIQUE")
    record=matches[0];problem=read_c1_problem(problem_dir);require(problem.problem_id==problem_id,"PROBLEM_ID_BINDING_INVALID")
    m=len(problem.loaded["candidates"]["candidates"]);require(len(problem.loaded["relations"])==m*m,"M2_RELATION_COVERAGE_INVALID")
    require(Path(record["problem_source"]).resolve()==Path(problem_dir).resolve(),"PROBLEM_SOURCE_MISMATCH")
    return record

def run_pipeline(selection,dependencies):
    """Execute the production order; dependencies are injectable only before ROS execution."""
    trace=[]
    def call(name,*args):
        trace.append(name);return dependencies[name](*args)
    preflight=call("deployment_preflight",selection);require(preflight.get("status")=="PASS","DEPLOYMENT_PREFLIGHT_FAILED")
    batch=call("c3_full_m2_action",selection,preflight)
    verified=call("verify_formal_batch",batch);require(verified.get("status")=="PASS","FORMAL_BATCH_INVALID")
    if not verified.get("all_reference_costs_valid"):
        return {"status":"C4_REFERENCE_COMPLETE_NOT_GRANTED","trace":trace,"batch":batch}
    costs=call("independent_path_cost",batch,verified)
    candidate=call("build_reference_candidate",batch,costs)
    l3=call("validate_l3",candidate);require(l3.get("qualification_status")=="REFERENCE_DATA_VALID","L3_NOT_GRANTED")
    risk=call("export_risk",selection,candidate,l3)
    risk_validation=call("validate_risk",risk)
    require(risk_validation.get("status")=="PASS","RISK_VALIDATION_FAILED")
    return {"status":"PASS","trace":trace,"reference":candidate,"l3":l3,"risk":risk_validation}
