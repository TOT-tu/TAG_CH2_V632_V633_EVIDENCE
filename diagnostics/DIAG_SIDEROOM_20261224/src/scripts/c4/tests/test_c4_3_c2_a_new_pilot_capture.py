#!/usr/bin/env python3
"""NP-T1..NP-T5 focused gates for the new pilot capture contract."""
import json, tempfile
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c4")]
import c4_3_selection_protocol as selection
import c4_3_pilot_capture as capture
import c4_3_run_pilot_capture as runner

def check(v,m):
    if not v: raise AssertionError(m)

def main():
    protocol=selection.validate_protocol(ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json")
    config=capture.load_config(ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json")
    check(protocol["identity_payload"]["selection_rules"]["candidate_batch_sampling_mode"]=="DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS","NP-T1 mode")
    source=(ROOT/"src/tag_ch2_ros_adapter/src/tag_ch2_fixed_problem_exporter.cpp").read_text()
    check("CandidateBatchSamplingState" in source and "sampling_state_" in source,"NP-T1 production state")
    check("QT_QPA_PLATFORM=offscreen" not in (ROOT/"scripts/c4/c4_3_run_pilot_capture.py").read_text(),"NP-T2 deployment environment")
    check(runner.classify_exporter_exit(Path(tempfile.mkdtemp())/"missing.json")=="UNEXPECTED_EXPORTER_EXIT","NP-T2 abnormal state")
    check([x["target_candidate_count"] for x in protocol["identity_payload"]["episode_plan"]]==[2,3,4,2,3,4,2,3,4],"NP-T3 slots")
    check(config["capture_sampling_mode"]=="DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS","NP-T3 config binding")
    with tempfile.TemporaryDirectory() as td:
        out=Path(td)/"selection"
        attempts=[{"pilot_slot_id":x["pilot_slot_id"],"target_candidate_count":x["target_candidate_count"],"status":"NOT_RUN"} for x in protocol["identity_payload"]["episode_plan"]]
        capture.freeze_records([],protocol,config,out,attempts,evidence_type="REAL_ROS_EVIDENCE")
        check(all((out/n).is_file() for n in ("capture_attempts.json","capture_records.csv","selection_result.json","capture_records_manifest.json")),"NP-T4 four files")
        from c4_3_validate_pilot_freeze import validate
        check(validate(out,ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json",ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json")["status"]=="PASS","NP-T4 disk validation")
    check(config["docker_image"]["id"]==runner.IMAGE_ID and config["docker_image"]["name"]==runner.IMAGE,"NP-T5 image identity")
    print(json.dumps({"status":"PASS","evidence_type":"SYNTHETIC_TEST_ONLY","tests":{"NP-T1":"PASS","NP-T2":"PASS","NP-T3":"PASS","NP-T4":"PASS","NP-T5":"PASS"}},sort_keys=True))

if __name__=="__main__":
    try: main()
    except Exception as e: print(json.dumps({"status":"FAIL","error":str(e)})); raise SystemExit(1)
