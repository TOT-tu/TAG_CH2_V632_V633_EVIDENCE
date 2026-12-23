#!/usr/bin/env python3
"""SC-T1..SC-T5 production-path offline gate tests.

All fixtures are SYNTHETIC_TEST_ONLY identities over a read-only historical
real C1 payload; no ROS, Gazebo, Explorer Start, or navigation is performed.
"""
from __future__ import annotations
import json, shutil, tempfile, subprocess
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c3"),str(ROOT/"scripts/c4")]
import c4_3_configuration as cfg
import c4_3_pilot_capture as cap
import c4_3_selection_protocol as sel
import c4_3_run_pilot_capture as runner
from c4_3_validate_pilot_freeze import validate
from run_c4_1_c1_real_capture import final_capture_status

EXPECTED="37db975e0ec26cba504a194b0d5dad2a22d6d012"
PROBLEM=Path("/home/robot/TAG_CH2_C1_FIXED_PROBLEM_VERIFY_20261115/real_bookstore_resume_02/problem_2c5ed321703c1576d290413717d6f6baf66afc16bedbc63f6e9e6a51fecc7478")

def check(v,m):
    if not v: raise AssertionError(m)

def make_fixture(root, protocol, config):
    attempt=root/"attempt"; (attempt/"c1_export").mkdir(parents=True); (attempt/"runtime").mkdir()
    cap.save(attempt/"runtime/effective_capture_configuration_validation.json",{"schema":"tag_ch2_c4_effective_configuration_validation_v1","overall_configuration_match":True})
    event={"session_id":"fixture-session","batch_id":"1","candidate_count":2,"capture_status":"CURRENT_FROZEN","directory":str(PROBLEM),"effective_horizon":2,"export_status":"C1_FIXED_PROBLEM_CAPTURED","frozen_roundtrip_verified":True,"problem_id":sel.read_c1_problem(PROBLEM).problem_id,"source_revision":EXPECTED,"validation_status":"PASS"}
    (attempt/"c1_export/capture_events.jsonl").write_text(json.dumps(event)+"\n")
    reg=cap.register_episode(protocol,config,"PILOT-01","fixture-episode")
    rows=cap.records_from_capture(reg,attempt,root/"metadata")
    return reg, rows

def main():
    protocol=sel.validate_protocol(ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json")
    config=cap.load_config(ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json")
    result={"task_id":"TAG_CH2-C4-3-C2-A-SOURCE-IDENTITY-AND-CAPTURE-GATE-CLOSEOUT","status":"PASS","evidence_type":"SYNTHETIC_TEST_ONLY","problem_payload_origin":"HISTORICAL_REAL_C1","tests":{}}
    binary=Path("/home/robot/TAG_CH2_C4_3_C2_A_SOURCE_GATE_DEPLOYMENT_MmOL/deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer")
    node_library=binary.parent.parent/"libfrontier_exploration_ros2_node.so"
    embedded=cfg.embedded_source_revision(node_library,EXPECTED)
    check(embedded==EXPECTED,"embedded revision from actual deployment binary")
    check(cfg.embedded_source_revision(binary,"0"*40) != "0"*40,"wrong revision rejected")
    result["tests"]["SC-T1"]={"status":"PASS","production_entrypoint":"validate_deployment/embedded_source_revision","embedded_revision":embedded}
    calls=[]
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        def fake(slot,reg,slot_root):
            calls.append(slot)
            return {"actual_status":"SAFETY_GATE_BLOCKED","records":[]}
        state=runner.orchestrate_slots(protocol,config,root,fake)
        check(calls==["PILOT-01"],"identity failure did not stop slots")
        check(all(x["status"]=="NOT_RUN" for x in state["attempts"][1:]),"remaining slots not NOT_RUN")
    check(final_capture_status(target_problem_obtained=False,started=True,stop_passed=True,active_nonterminal=False,limits_passed=True,error="CANDIDATE_SOURCE_REVISION_MISMATCH")=="SAFETY_GATE_BLOCKED","source failure status")
    check(final_capture_status(target_problem_obtained=False,started=True,stop_passed=True,active_nonterminal=False,limits_passed=True,error="EXPORTER_UNEXPECTED_EXIT")=="SAFETY_GATE_BLOCKED","exporter failure status")
    result["tests"]["SC-T2"]={"status":"PASS","production_entrypoint":"orchestrate_slots/final_capture_status","executor_calls":calls}
    # Compile and execute the production C++ sampling state itself.  This is
    # deliberately independent of the ROS node, while using the same header
    # included by tag_ch2_fixed_problem_exporter.cpp.
    with tempfile.TemporaryDirectory() as td:
        td_path=Path(td); source=td_path/"sampling_probe.cpp"; binary=td_path/"sampling_probe"
        source.write_text(r'''#include "tag_ch2_ros_adapter/tag_ch2_batch_sampling.hpp"
#include <cassert>
int main() {
  tag_ch2::ros_adapter::CandidateBatchSamplingState s("DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS");
  assert(s.should_process("1:A")); s.record_success("1:A");
  assert(!s.should_process("1:A")); assert(s.should_process("2:A"));
  tag_ch2::ros_adapter::CandidateBatchSamplingState legacy("LEGACY_SNAPSHOT_BASED");
  assert(legacy.should_process("1:A")); legacy.record_success("1:A");
  assert(legacy.should_process("1:A")); return 0;
}
''')
        subprocess.run(["g++","-std=c++17","-Wall","-Wextra","-Werror","-I",str(ROOT/"src/tag_ch2_ros_adapter/include"),str(source),"-o",str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
    result["tests"]["SC-T3"]={"status":"PASS","production_entrypoint":"CandidateBatchSamplingState","production_mode":"DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS","legacy_mode":"PRESERVED"}
    with tempfile.TemporaryDirectory() as td:
        root=Path(td); reg,rows=make_fixture(root,protocol,config); check(rows and rows[0]["record_status"]=="EXPORTED","nonempty production records")
        records=cap.build_records(protocol,rows); check(records[0]["selection_status"]=="SELECTED_PRE_QUERY","nonempty selected")
        bad=dict(records[0]);bad["candidate_count"]=3; check(sel.select_problems(protocol,[bad])[0]["selection_status"]=="NOT_SELECTED_TARGET_M_MISMATCH","target mismatch")
        freeze=root/"selection"; attempts=[{"pilot_slot_id":x["pilot_slot_id"],"target_candidate_count":x["target_candidate_count"],"status":"CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM" if x["pilot_slot_id"]=="PILOT-01" else "NOT_RUN","records":records if x["pilot_slot_id"]=="PILOT-01" else []} for x in protocol["identity_payload"]["episode_plan"]]
        cap.freeze_records(records,protocol,config,freeze,attempts,"SYNTHETIC_TEST_ONLY")
        check(validate(freeze,ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json",ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",True)["selected_count"]==1,"source revalidation")
        result["tests"]["SC-T4"]={"status":"PASS","selected_count":1,"problem_id":records[0]["problem_id"]}
        mutated=json.loads((PROBLEM/"problem_manifest.json").read_text()); mutated["candidate_count"]=99
        # Mutate only the fixture source record, never the historical problem.
        attempts[0]["records"][0]["problem_manifest_sha256"]="0"*64
        (freeze/"capture_attempts.json").write_text(json.dumps({"schema":"tag_ch2_c4_capture_attempts_v1","evidence_type":"SYNTHETIC_TEST_ONLY","attempts":attempts}))
        try: validate(freeze,ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json",ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",True)
        except Exception: tamper_rejected=True
        else: tamper_rejected=False
        check(tamper_rejected,"tampered source accepted")
        result["tests"]["SC-T5"]={"status":"PASS","source_revalidation":"DISK_RELOADED","tamper_rejection":True,"synthetic_selection_evidence":"SYNTHETIC_TEST_ONLY"}
    print(json.dumps(result,indent=2,sort_keys=True))

if __name__=="__main__":
    try: main()
    except Exception as e: print(json.dumps({"status":"FAIL","error":str(e)},sort_keys=True)); raise SystemExit(1)
