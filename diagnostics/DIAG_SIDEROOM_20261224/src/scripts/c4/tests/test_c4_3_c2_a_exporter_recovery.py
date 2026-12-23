#!/usr/bin/env python3
"""ER-T1..ER-T4 regression tests for exporter recovery and capture gating."""
from __future__ import annotations
import json,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c3"),str(ROOT/"scripts/c4")]
import c4_3_pilot_capture as capture
import c4_3_run_pilot_capture as runner
import c4_3_selection_protocol as selection
from c4_3_validate_pilot_freeze import validate

def check(v,m):
    if not v: raise AssertionError(m)
def main():
    protocol=selection.validate_protocol(ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V1.json"); config=capture.load_config(ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V2.json")
    with tempfile.TemporaryDirectory() as td:
        p=Path(td)/"summary.json"; p.write_text(json.dumps({"terminal_reason":"CAPTURE_DEADLINE_REACHED"}))
        check(runner.classify_exporter_exit(p)=="CAPTURE_DEADLINE_REACHED","normal exporter deadline")
        p.write_text(json.dumps({"terminal_reason":"EXPORTER_INTERNAL_ERROR"}))
        check(runner.classify_exporter_exit(p)=="EXPORTER_INTERNAL_ERROR","internal exporter failure")
    with tempfile.TemporaryDirectory() as td:
        root=Path(td); calls=[]
        def fake(slot,reg,slot_root):
            calls.append(slot)
            return {"actual_status":"CAPTURE_ABORTED" if slot=="PILOT-01" else "NO_ELIGIBLE_CAPTURE","records":[]}
        state=runner.orchestrate_slots(protocol,config,root,fake)
        check(calls==["PILOT-01"],"aborted episode stops future slots")
        check(all(x["status"]=="NOT_RUN" for x in state["attempts"][1:]),"remaining slots recorded")
        check(validate(state["freeze_dir"],ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V1.json")["status"]=="PASS","independent freeze validation")
    check(capture.records_from_capture({"pilot_slot_id":"PILOT-01","environment_id":"bookstore","episode_id":"e"},Path(tempfile.mkdtemp()),Path(tempfile.mkdtemp()))==[],"empty capture preserved")
    print(json.dumps({"status":"PASS","tests":{"ER-T1":"PASS","ER-T2":"PASS","ER-T3":"PASS","ER-T4":"PASS"},"evidence_type":"SYNTHETIC_TEST_ONLY"},sort_keys=True))
if __name__=="__main__":
    try: main()
    except Exception as e: print(json.dumps({"status":"FAIL","error":str(e)}));raise SystemExit(1)
