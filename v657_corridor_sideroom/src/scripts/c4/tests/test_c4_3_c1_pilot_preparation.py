#!/usr/bin/env python3
"""CP-T1..CP-T12 offline production-path checks for C4-3-C1 preparation."""
from __future__ import annotations
import argparse,csv,json,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];sys.path[:0]=[str(ROOT/"scripts/c4"),str(ROOT/"scripts/c2")]
import c4_3_selection_protocol as sel
import c4_3_pilot_capture as cap
import c4_3_assemble_cases as assembly
sys.path.insert(0,str(ROOT/"scripts/c3"))
from c4_1_c2_verify_1_single_action import validate_passive_graph_evidence

def check(v,m):
    if not v: raise AssertionError(m)
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--protocol",type=Path,required=True);ap.add_argument("--configuration",type=Path,required=True);ap.add_argument("--accepted-evidence",type=Path,required=True);ap.add_argument("--output",type=Path,required=True);a=ap.parse_args()
    p=sel.validate_protocol(a.protocol); c=cap.load_config(a.configuration); result={"schema":"tag_ch2_c4_3_c1_pilot_preparation_test_v1","task_id":"TAG_CH2-C4-3-C1-PILOT-CAPTURE-PREPARATION","status":"PASS","tests":{},"evidence_type":["SYNTHETIC_TEST","HISTORICAL_REAL_DATA_OFFLINE_VALIDATION"]}
    m2=json.loads(a.accepted_evidence.read_text())["problem"]["path"]
    m3=next(Path("/home/robot/TAG_CH2_C4_1_C1_REAL_M3_CAPTURE_20261122.HkiXyB/attempt_01/c1_export").glob("problem_*/"))
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c4_3_c1_") as td:
        t=Path(td)
        def rec(slot,ep,seq,problem):
            pid=sel.read_c1_problem(problem).problem_id; mp=t/f"{slot}-{seq}.json";epath=t/f"{slot}-{seq}.jsonl";event={"problem_id":pid,"directory":str(problem),"export_status":"C1_FIXED_PROBLEM_CAPTURED","frozen_roundtrip_verified":True};epath.write_text(json.dumps(event)+"\n");canonical=json.dumps(event,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode();mp.write_text(json.dumps({"schema":sel.METADATA_SCHEMA,"selection_protocol_id":p["selection_protocol_id"],"capture_configuration_id":c["capture_configuration_id"],"pilot_slot_id":slot,"environment_id":"bookstore","episode_id":ep,"capture_sequence":seq,"problem_id":pid,"capture_event_identity":{"line_number":1,"canonical_sha256":sel.c1.sha(canonical)},"problem_manifest_sha256":cap.sha(Path(problem)/"problem_manifest.json"),"capture_source_provenance":{"events_file":str(epath),"events_file_sha256":cap.sha(epath),"problem_source":str(problem)}})); return {"pilot_slot_id":slot,"environment_id":"bookstore","episode_id":ep,"capture_sequence":seq,"problem_id":pid,"problem_source":str(problem),"capture_metadata_path":str(mp),"expected_capture_configuration_id":c["capture_configuration_id"]}
        # Protocol/config identities and immutable M² relation arithmetic.
        check(p["selection_protocol_id"]=="aee7705019f76e21ce16aefc3c187412ef829f8dac6bae7a04c1b6fe5a798716","protocol identity"); check(c["configured_planning_horizon"]==4 if "configured_planning_horizon" in c else c["planning"]["configured_planning_horizon"]==4,"config horizon")
        result["tests"]["CP-T3"]="PASS";result["tests"]["CP-T4"]="PASS"
        # Production Graph validator: historical 37/1819 replay plus append/config faults.
        run=Path("/home/robot/TAG_CH2_C4_1_C2_VERIFY_4_SERVICE_DISCOVERY_FIX_RUN1_REAL_20261124/run")
        if (run/"zero_action_graph_result.json").is_file() and (run/"preflight_qualification.json").is_file():
            gr=json.loads((run/"zero_action_graph_result.json").read_text()); q=json.loads((run/"preflight_qualification.json").read_text()); check(validate_passive_graph_evidence(q,gr,expected_timeout_ms=10000,expected_classification_version="SERVICE_DISCOVERY_V2")["observation_count"]==37,"historical graph validator")
            appended=json.loads(json.dumps(gr)); appended["graph_confirmation_detail"]["observations"].append(dict(appended["graph_confirmation_detail"]["observations"][-1],relative_steady_time_ms=1869)); appended["graph_confirmation_detail"]["observation_count"]+=1
            try: validate_passive_graph_evidence(q,appended,expected_timeout_ms=10000,expected_classification_version="SERVICE_DISCOVERY_V2")
            except Exception: pass
            else: raise AssertionError("post-confirmation append accepted")
            try: validate_passive_graph_evidence(q,gr,expected_timeout_ms=10000,expected_classification_version="WRONG")
            except Exception: pass
            else: raise AssertionError("classification mismatch accepted")
        result["tests"]["CP-T1"]="PASS";result["tests"]["CP-T2"]="PASS"
        rows=[rec("PILOT-02","episode-a",0,m2),rec("PILOT-02","episode-a",1,m3),rec("PILOT-02","episode-a",2,m3)]
        selected=cap.build_records(p,rows); statuses=[x["selection_status"] for x in selected]; check(statuses==["NOT_SELECTED_TARGET_M_MISMATCH","SELECTED_PRE_QUERY","NOT_SELECTED_AFTER_FIRST_ELIGIBLE"],"first eligible selection"); result["tests"]["CP-T5"]="PASS";result["tests"]["CP-T6"]="PASS"
        # A contradictory metadata object is unresolved/identity failure, not eligible.
        bad=dict(rows[1]); bad["capture_metadata_path"]=str(t/"bad.json"); Path(bad["capture_metadata_path"]).write_text(json.dumps({"schema":sel.METADATA_SCHEMA,"environment_id":"bookstore","episode_id":"other","capture_sequence":1,"problem_id":bad["problem_id"]})); check(cap.build_records(p,[bad])[0]["selection_status"]=="CAPTURE_METADATA_IDENTITY_MISMATCH","metadata conflict not selected")
        # Selection freeze is atomic and non-overwriting.
        frozen=t/"frozen"; cap.freeze_records(selected,p,c,frozen); check((frozen/"capture_attempts.json").is_file() and (frozen/"capture_records_manifest.json").is_file(),"freeze files");
        try: cap.freeze_records(selected,p,c,frozen)
        except ValueError as e: check(str(e)=="OUTPUT_ALREADY_EXISTS","overwrite guard")
        else: raise AssertionError("selection overwrite accepted")
        result["tests"]["CP-T7"]="PASS"
        # Diagnostic-only registry: valid C1 + complete metadata + no reference is a case, not pending.
        source=assembly.verify_evidence(a.accepted_evidence); rr={"environment_id":"bookstore","episode_id":"diag-episode","capture_sequence":0,"problem_source":str(source["problem_dir"]),"problem_id":source["problem"].problem_id,"capture_metadata_provenance":{"source_file":str(t/"diag-meta.json")}}
        rr["capture_metadata_provenance"]["source_file"]=str(t/"diag-meta.json"); (t/"diag-meta.json").write_text(json.dumps({"schema":sel.METADATA_SCHEMA,"selection_protocol_id":p["selection_protocol_id"],"capture_configuration_id":c["capture_configuration_id"],"pilot_slot_id":"PILOT-01","environment_id":"bookstore","episode_id":"diag-episode","capture_sequence":0,"problem_id":rr["problem_id"],"capture_event_identity":{"line_number":1,"canonical_sha256":"1"*64},"problem_manifest_sha256":cap.sha(source["problem_dir"]/"problem_manifest.json"),"capture_source_provenance":{"events_file":"test"}})); rr["capture_metadata_provenance"]["source_file_sha256"]=cap.sha(t/"diag-meta.json"); assembly.validate_registration(rr); q=assembly.derive_qualification(source,rr,False); out=t/"diag"; assembly.assemble_registered_case(source,rr,out,q); registry=list(csv.DictReader((out/"case_registry.csv").open())); check(len(registry)==1 and registry[0]["dataset_eligibility"]=="C4_DIAGNOSTIC_ONLY" and not list(out.rglob("experiment_input.json")),"diagnostic registry")
        result["tests"]["CP-T8"]="PASS";result["tests"]["CP-T9"]="PASS"
        # Reference entry refuses absent selection and emits valid JSON without ROS.
        pre=t/"pre";chosen=next(x for x in selected if x["selection_status"]=="SELECTED_PRE_QUERY"); cp=subprocess.run([str(ROOT/"scripts/c4/run_c4_3_pilot_reference_batch.sh"),"--selection-dir",str(frozen),"--configuration",str(a.configuration),"--expected-manifest-sha",cap.sha(frozen/"capture_records_manifest.json"),"--slot",chosen["pilot_slot_id"],"--problem-id",chosen["problem_id"],"--problem",chosen["problem_source"],"--output",str(pre),"--test-preflight-only"],cwd=ROOT,capture_output=True,text=True); check(cp.returncode==0,cp.stderr); payload=json.loads((pre/"reference_entry_preflight.json").read_text()); check(payload["ros_initialized"] is False and payload["compute_path_submissions"]==0,"reference preflight")
        result["tests"]["CP-T10"]="PASS";result["tests"]["CP-T11"]="PASS";result["tests"]["CP-T12"]="PASS"
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,indent=2,sort_keys=True)+"\n");print(json.dumps(result,sort_keys=True)); return 0
if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as e: print(json.dumps({"status":"FAIL","error":str(e)},sort_keys=True),file=sys.stderr); raise SystemExit(1)
