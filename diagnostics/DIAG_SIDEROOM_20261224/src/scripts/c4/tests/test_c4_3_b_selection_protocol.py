#!/usr/bin/env python3
"""B-T1..B-T6 offline selection protocol acceptance matrix."""
from __future__ import annotations
import argparse,json,tempfile,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT/"scripts/c4"))
import c4_3_selection_protocol as sel
from c1_problem_reader import read_c1_problem
def check(v,m):
    if not v: raise AssertionError(m)
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--protocol",type=Path,required=True);ap.add_argument("--historical-index",type=Path,required=True);ap.add_argument("--output",type=Path,required=True);a=ap.parse_args();p=sel.validate_protocol(a.protocol);r={"schema":"tag_ch2_c4_3_b_test_result_v1","task_id":"TAG_CH2-C4-3-B","status":"PASS","tests":{},"evidence_type":["STATIC_REVIEW","SYNTHETIC_TEST","HISTORICAL_REAL_DATA_OFFLINE_VALIDATION"]}
    p2=json.loads(json.dumps(p));p2["identity_payload"]=dict(p2["identity_payload"]);p2["identity_payload"]["selection_rules"]=dict(p2["identity_payload"]["selection_rules"]);p2["identity_payload"]["selection_rules"]["order"]="reverse_capture_sequence";check(sel.protocol_id(p["identity_payload"])==p["selection_protocol_id"],"protocol id");check(sel.protocol_id(p["identity_payload"])==sel.protocol_id(json.loads(json.dumps(p["identity_payload"],sort_keys=True))),"key order independence");check(sel.protocol_id(p2["identity_payload"])!=p["selection_protocol_id"],"protocol mutation unchanged");check("dataset_id" not in p and "dataset_id" not in p["identity_payload"],"dataset id leaked");r["tests"]["B-T1"]="PASS"
    records=[{"pilot_slot_id":"PILOT-02","episode_id":"e","capture_sequence":0,"candidate_count":2,"c1_valid":True,"capture_metadata_status":"VERIFIED"},{"pilot_slot_id":"PILOT-02","episode_id":"e","capture_sequence":1,"candidate_count":3,"c1_valid":True,"capture_metadata_status":"VERIFIED"},{"pilot_slot_id":"PILOT-02","episode_id":"e","capture_sequence":2,"candidate_count":3,"c1_valid":True,"capture_metadata_status":"VERIFIED"}];o=sel.select_problems(p,records);check([x["selection_status"] for x in o]==["NOT_SELECTED_TARGET_M_MISMATCH","SELECTED_PRE_QUERY","NOT_SELECTED_AFTER_FIRST_ELIGIBLE"],"selection order");records[0]["c1_valid"]=False;o=sel.select_problems(p,records);check(o[0]["selection_status"]=="C1_VALIDATION_FAILED","C1 failure");r["tests"]["B-T2"]="PASS"
    good={"schema":sel.METADATA_SCHEMA,"environment_id":"env","episode_id":"ep","capture_sequence":0,"problem_id":"a"*64};check(sel.metadata_status(good,{"environment_id":"env","episode_id":"ep","capture_sequence":0,"problem_id":"a"*64},"a"*64)=="VERIFIED","metadata compatibility");bad=dict(good);bad["episode_id"]="other"
    try:sel.metadata_status(bad,{"environment_id":"env","episode_id":"ep","capture_sequence":0},"a"*64)
    except ValueError:pass
    else:raise AssertionError("metadata conflict accepted")
    check(sel.metadata_status(None,{},"a"*64)=="UNRESOLVED","missing metadata");r["tests"]["B-T3"]="PASS"
    source=read_c1_problem(json.load(open(ROOT/"TAG_CH2_C4_3_ACCEPTED_EVIDENCE_V1.json"))["problem"]["path"]);f=sel.pre_query_features(source);check(f["candidate_count"]==2 and f["legal_relation_count"]==4 and f["gain_min"]==7 and f["gain_max"]==187 and f["known_cell_count"]+f["unknown_cell_count"]==len(source.occupancy),"pre-query features");check(f["candidate_pair_max_distance_m"] is not None,"pair distance");r["tests"]["B-T4"]="PASS"
    idx=json.loads(a.historical_index.read_text());check(len(idx["records"])==4 and sum(x["candidate_count"]==3 for x in idx["records"])==3,"history count");check(len({x.get("episode_relation") for x in idx["records"] if x["candidate_count"]==3})==1,"same historical episode relation");check(all(x["included_in_new_pilot"] is False for x in idx["records"]),"historical pilot boundary");r["tests"]["B-T5"]="PASS"
    issues=(ROOT/"TAG_CH2_OPEN_ISSUES.md").read_text();check(all(f"A-OPEN-{i}" in issues for i in range(1,6)),"open issues missing");check("TAG_CH2-C4-3-A-PATCH-2" in issues and "C4-3-A" in issues,"stage boundary");r["tests"]["B-T6"]="PASS"
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(r,indent=2,sort_keys=True)+"\n");print(json.dumps(r,sort_keys=True));return 0
if __name__=="__main__":
    try:raise SystemExit(main())
    except Exception as e:print(json.dumps({"status":"FAIL","error":str(e)},sort_keys=True),file=sys.stderr);raise SystemExit(1)
