#!/usr/bin/env python3
"""FP-T1..FP-T6 production-path offline tests for the first-slot gate patch."""
from __future__ import annotations
import hashlib,json,shutil,tempfile,os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c3"),str(ROOT/"scripts/c4")]
import c4_3_selection_protocol as selection
import c4_3_pilot_capture as capture
from c4_3_configuration import (validate_problem_configuration,evaluate_effective_configuration)
from c4_3_run_pilot_capture import (orchestrate_slots,batch_manifest,validate_resume_authorization)
from c4_3_validate_pilot_freeze import validate
from run_c4_1_c1_real_capture import navigation_readiness_failures

PROBLEM_ROOT=Path("/home/robot/TAG_CH2_C1_FIXED_PROBLEM_VERIFY_20261115/real_bookstore_resume_02")
PROBLEM=next(PROBLEM_ROOT.glob("problem_*/"), PROBLEM_ROOT)
REV="37db975e0ec26cba504a194b0d5dad2a22d6d012"
def check(v,m):
    if not v: raise AssertionError(m)
def save(p,v):
    Path(p).parent.mkdir(parents=True,exist_ok=True);Path(p).write_text(json.dumps(v,indent=2,sort_keys=True)+"\n")
def facts(summary=None):
    d={"capture_observations":{"source_identity_status":"PASS","batches":[{"source_revision":REV}]},"start_requested":True,"explorer_start_response":{"state":"RUNNING"},"capture_termination_reason":"CAPTURE_DEADLINE_REACHED","capture_window_duration_s":1.0,"successful_export_count":1,"navigate_to_pose_dispatch_counts":{"dispatch_requests":0},"navigate_to_pose_unique_server_goals":0,"c1_exporter_action_submissions":0,"stop_status":"PASS","no_post_stop_goal_dispatch":True,"active_nonterminal_goals_after_stop":{},"capture_duration_limit_s":90,"max_navigate_goals":3}
    if summary:d.update(summary)
    return d
def make_attempt(root, protocol, config, slot, episode, problem=PROBLEM):
    attempt=Path(root)/slot/"attempt"; (attempt/"c1_export").mkdir(parents=True);(attempt/"runtime").mkdir()
    problem_copy=attempt/"problem";shutil.copytree(problem,problem_copy)
    event={"session_id":f"session-{slot}","batch_id":"1","candidate_count":2,"capture_status":"CURRENT_FROZEN","directory":str(problem_copy),"effective_horizon":2,"export_status":"C1_FIXED_PROBLEM_CAPTURED","frozen_roundtrip_verified":True,"problem_id":json.loads((problem_copy/"problem_manifest.json").read_text())["problem_id"],"source_revision":REV,"validation_status":"PASS"}
    (attempt/"c1_export/capture_events.jsonl").write_text(json.dumps(event)+"\n")
    effective={"deployment":{"checks":{"one":True}},"explorer":{"explorer_parameters_match":True},"slam_nav2":{"status":"SOURCE_BOUND_TO_FIXED_IMAGE_FILES"},"c1_export":{"status":"PARAMETERS_BOUND_FROM_V2"},"overall_configuration_match":True}
    save(attempt/"runtime/effective_capture_configuration_validation.json",effective)
    reg=capture.register_episode(protocol,config,slot,episode)
    qualification=capture.qualify_episode(facts(),[{"name":"explorer","returncode":0}],container_removed=True,container_cleanup={"remove_returncode":0,"container_absent":True},expected_source_revision=REV)
    rows=capture.records_from_capture(reg,attempt,attempt/"capture_metadata",config,qualification)
    return attempt,rows,qualification
def main():
    protocol=selection.validate_protocol(ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json")
    config=capture.load_config(ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json")
    result={"task_id":"TAG_CH2-C4-3-C2-A-FIRST-SLOT-GATE-PATCH","status":"PASS","evidence_type":"SYNTHETIC_TEST_ONLY","tests":{}}
    # FP-T1: production configuration validator computes mismatch despite any metadata claim.
    valid=validate_problem_configuration(PROBLEM,config,2);check(valid["overall_configuration_match"],"valid configuration")
    tamper=Path(tempfile.mkdtemp())/"problem";shutil.copytree(PROBLEM,tamper);os.chmod(tamper/"query_configuration.json",0o644);q=json.loads((tamper/"query_configuration.json").read_text());q["values"]["distance_weight"]+=1;(tamper/"query_configuration.json").write_text(json.dumps(q))
    bad=validate_problem_configuration(tamper,config,2);check(not bad["overall_configuration_match"],"configuration tamper accepted")
    result["tests"]["FP-T1"]={"status":"PASS","valid_result":valid["overall_configuration_match"],"tamper_result":bad["overall_configuration_match"],"failure_stage":"PROBLEM_CONFIGURATION_REVALIDATION"}
    # FP-T2: final qualification is computed from runtime facts and gates selection.
    good=capture.qualify_episode(facts(),[{"name":"explorer","returncode":0}],container_removed=True,container_cleanup={"remove_returncode":0,"container_absent":True},expected_source_revision=REV);check(good["status"]=="PASS","good episode")
    failed=capture.qualify_episode(facts({"stop_status":"FAIL"}),[{"name":"explorer","returncode":0}],container_removed=True,container_cleanup={"remove_returncode":0,"container_absent":True},expected_source_revision=REV);check(failed["status"]=="FAIL","cleanup failure accepted")
    result["tests"]["FP-T2"]={"status":"PASS","normal":"PASS","stop_failure":"FAIL","failure_reason":failed["failure_reasons"]}
    with tempfile.TemporaryDirectory() as td:
        root=Path(td); a1,r1,q1=make_attempt(root,protocol,config,"PILOT-01","episode-1");a2,r2,q2=make_attempt(root,protocol,config,"PILOT-02","episode-2")
        records=capture.build_records(protocol,r1+r2); attempts=[{"pilot_slot_id":"PILOT-01","target_candidate_count":2,"status":"CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM","episode_id":"episode-1","attempt_root":str(a1),"records":r1},{"pilot_slot_id":"PILOT-02","target_candidate_count":3,"status":"CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM","episode_id":"episode-2","attempt_root":str(a2),"records":r2}]
        attempts += [{"pilot_slot_id":f"PILOT-{i:02d}","target_candidate_count":m,"status":"NOT_RUN","records":[]} for i,m in ((3,4),(4,2),(5,3),(6,4),(7,2),(8,3),(9,4))]
        freeze=root/"freeze";capture.freeze_records(records,protocol,config,freeze,attempts,evidence_type="SYNTHETIC_TEST_ONLY")
        # FP-T3: hashes remain valid after omission, but source reconstruction rejects it.
        sr=json.loads((freeze/"selection_result.json").read_text());sr["records"]=sr["records"][:1];save(freeze/"selection_result.json",sr)
        man=json.loads((freeze/"capture_records_manifest.json").read_text());man["files"]["selection_result.json"]=hashlib.sha256((freeze/"selection_result.json").read_bytes()).hexdigest();save(freeze/"capture_records_manifest.json",man)
        try: validate(freeze,ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json",ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",True)
        except Exception as e: omission_reason=str(e)
        else: omission_reason="ACCEPTED"
        check(omission_reason=="FROZEN_RECORD_SOURCE_MISMATCH","omission not rejected semantically")
        result["tests"]["FP-T3"]={"status":"PASS","file_hash_validation":"PASS","source_reconstruction":"FAIL","failure_reason":omission_reason}
        # FP-T4: alter source semantics and update outer hashes; semantic validation still rejects.
        sr["records"]=records;save(freeze/"selection_result.json",sr);man["files"]["selection_result.json"]=hashlib.sha256((freeze/"selection_result.json").read_bytes()).hexdigest();save(freeze/"capture_records_manifest.json",man)
        qpath=a1/"problem/query_configuration.json";os.chmod(qpath,0o644);q=json.loads(qpath.read_text());q["values"]["distance_weight"]+=1;qpath.write_text(json.dumps(q))
        try: validate(freeze,ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json",ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",True)
        except Exception as e: tamper_reason=str(e)
        else: tamper_reason="ACCEPTED"
        check(tamper_reason=="PROBLEM_CONFIGURATION_REVALIDATION_FAILED","semantic tamper accepted")
        result["tests"]["FP-T4"]={"status":"PASS","outer_hashes":"PASS","semantic_revalidation":"FAIL","failure_reason":tamper_reason}
    # FP-T5: production orchestration only runs first slot, and recovery cannot be authorized by a loose string.
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);calls=[]
        def fake(slot,reg,path): calls.append(slot);return {"actual_status":"NO_ELIGIBLE_CAPTURE","records":[],"episode_id":reg["episode_id"]}
        state=orchestrate_slots(protocol,config,root,fake,slots=("PILOT-01",),publish_final=False);check(calls==["PILOT-01"],"first slot scope");check(not (root/"selection").exists(),"final selection published")
        manifest=batch_manifest("batch-1",protocol,config,"a"*40,"b"*40,REV,{"image_id":"image"});save(root/"pilot_batch_manifest.json",manifest);cp=root/"checkpoints/first_slot";cp.mkdir(parents=True);save(cp/"first_slot_evidence_summary.json",{"status":"PAUSED"});anchor=hashlib.sha256((cp/"first_slot_evidence_summary.json").read_bytes()).hexdigest();save(cp/"gpt_review_authorization.json",{"status":"APPROVED","pilot_batch_id":"batch-1","review_anchor":anchor});check(validate_resume_authorization(root,anchor)["pilot_batch_id"]=="batch-1","resume authorization")
        try: validate_resume_authorization(root,"0"*64)
        except Exception as e: resume_reason=str(e)
        else: resume_reason="ACCEPTED"
        check(resume_reason=="FIRST_SLOT_ANCHOR_MISMATCH","loose resume anchor accepted")
        result["tests"]["FP-T5"]={"status":"PASS","first_slot_calls":calls,"final_selection_exists":False,"resume_calls_not_run":"PENDING_AUTHORIZATION","unauthorized_reason":resume_reason}
    # FP-T6: actual readiness and layer evaluators, plus source identity distinction.
    stale={"slam_state":3,"planner_state":3,"controller_state":3,"bt_navigator_state":3,"occupancy_message_count":1,"raw_costmap_message_count":1,"global_costmap_message_count":1,"local_costmap_message_count":1,"navigate_to_pose_server_ready":True,"clock_advancing":False,"map_to_odom_transform_status":"AVAILABLE","odom_to_base_footprint_transform_status":"AVAILABLE","map_to_base_footprint_transform_status":"AVAILABLE","benchmark_process_alive":True}
    check("CLOCK_NOT_ADVANCING" in navigation_readiness_failures(stale),"stale clock accepted")
    layers=evaluate_effective_configuration({"deployment":{"checks":{"identity":True,"binary":False}},"explorer":{"explorer_parameters_match":True},"slam_nav2":{"status":"SOURCE_BOUND_TO_FIXED_IMAGE_FILES"},"c1_export":{"status":"PARAMETERS_BOUND_FROM_V2"}});check(layers["deployment_configuration_match"] is False and layers["capture_configuration_match"] is False,"deployment mismatch accepted")
    result["tests"]["FP-T6"]={"status":"PASS","stale_clock_reason":navigation_readiness_failures(stale)[0],"deployment_layer_mismatch":layers["deployment_configuration_match"],"real_execution":"NOT_RUN"}
    print(json.dumps(result,indent=2,sort_keys=True))
if __name__=="__main__":
    try: main()
    except Exception as e: print(json.dumps({"status":"FAIL","error":str(e)},sort_keys=True));raise SystemExit(1)
