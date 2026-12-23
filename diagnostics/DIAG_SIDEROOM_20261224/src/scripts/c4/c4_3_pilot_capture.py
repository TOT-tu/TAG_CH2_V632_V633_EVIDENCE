#!/usr/bin/env python3
"""Evidence-bound C4-3 Pilot capture registration, execution and freezing.

Real execution requires the explicit CLI authorization gate; offline tests use
the same registration, event, metadata, selection and publication functions.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,os,tempfile,subprocess
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c3"),str(ROOT/"scripts/c4")]
import c4_3_selection_protocol as selection
from c1_problem_reader import c1
from build_reference_dataset import fsync_directory,rename_noreplace

def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,value):
    Path(path).write_text(json.dumps(value,indent=2,sort_keys=True,allow_nan=False)+"\n",encoding="utf-8")
def config_id(config):
    payload={k:v for k,v in config.items() if k not in ("capture_configuration_id","provenance")}
    return c1.sha(c1.encoded(c1.canonical(payload)))
def load_config(path, protocol_path=None):
    d=json.loads(Path(path).read_text()); expected=config_id(d)
    if d.get("capture_configuration_id") != expected: raise ValueError("CAPTURE_CONFIGURATION_ID_INVALID")
    protocol_path=protocol_path or ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V1.json"
    if d.get("selection_protocol_id") != selection.validate_protocol(protocol_path)["selection_protocol_id"]: raise ValueError("SELECTION_PROTOCOL_BINDING_INVALID")
    return d
def validate_slot(protocol,slot):
    entries={x["pilot_slot_id"]:x for x in protocol["identity_payload"]["episode_plan"]}
    if slot not in entries: raise ValueError("PILOT_SLOT_UNKNOWN")
    return entries[slot]
def register_episode(protocol,config,slot,episode_id):
    planned=validate_slot(protocol,slot)
    if not isinstance(episode_id,str) or not episode_id: raise ValueError("EPISODE_ID_INVALID")
    return {"schema":"tag_ch2_c4_pilot_episode_registration_v1",
      "selection_protocol_id":protocol["selection_protocol_id"],
      "capture_configuration_id":config["capture_configuration_id"],
      "pilot_slot_id":slot,"environment_id":protocol["identity_payload"]["environment_plan"]["environment_id"],
      "episode_id":episode_id,"target_candidate_count":planned["target_candidate_count"],
      "metadata_schema":protocol["identity_payload"].get("metadata_schema",selection.METADATA_SCHEMA),
      "capture_limits":config["capture_limits"],
      "expected_source_identity":config["deployment_identity"]}

NORMAL_TERMINATION_REASONS = {
    "STRICT_TARGET_M_OBTAINED", "NAVIGATE_GOAL_LIMIT_REACHED",
    "C1_EXPORT_LIMIT_REACHED", "EXPORT_LIMIT_REACHED",
    "CAPTURE_DEADLINE_REACHED",
}

def qualify_episode(summary: dict, cleanup: list[dict], *, container_removed: bool,
                    expected_source_revision: str | None = None,
                    container_cleanup: dict | None = None,
                    formal: bool = True) -> dict:
    """Compute final episode qualification from post-cleanup runtime facts."""
    observations = summary.get("capture_observations", {})
    source_ok = (observations.get("source_identity_status") == "PASS" and
                 bool(observations.get("batches")))
    if expected_source_revision is not None:
        source_ok = source_ok and all(
            x.get("source_revision") == expected_source_revision
            for x in observations.get("batches", [])
        )
    start = summary.get("start_requested") is True and summary.get(
        "explorer_start_response", {}).get("state") == "RUNNING"
    termination_reason = summary.get("capture_termination_reason")
    termination = termination_reason in NORMAL_TERMINATION_REASONS and not summary.get("error")
    exported = summary.get("successful_export_count")
    if exported is None:
        exported = len([x for x in summary.get("problems", []) if x.get("directory")])
    export_ok = isinstance(exported, int) and exported > 0
    dispatch = summary.get("navigate_to_pose_dispatch_counts", {})
    limits = (dispatch.get("dispatch_requests", 0) <= summary.get("max_navigate_goals", 3)
              and summary.get("navigate_to_pose_unique_server_goals", 0) <= summary.get("max_navigate_goals", 3)
              and summary.get("c1_exporter_action_submissions", 0) == 0)
    window = summary.get("capture_window_duration_s")
    window_ok = (isinstance(window, (int, float)) and
                 window >= 0 and window <= summary.get("capture_duration_limit_s", 90))
    action_ok = (summary.get("active_nonterminal_goals_after_stop", {}) == {}
                 and summary.get("no_post_stop_goal_dispatch") is True)
    cleanup_ok = (container_removed and bool(cleanup)
                  and all(x.get("returncode") is not None for x in cleanup))
    if container_cleanup is not None:
        cleanup_ok = cleanup_ok and container_cleanup.get("remove_returncode") == 0 \
            and container_cleanup.get("container_absent") is True
    elif formal:
        cleanup_ok = False
    checks = {"source": source_ok, "start": start, "termination": termination,
              "export": export_ok, "limits": limits, "stop": summary.get("stop_status") == "PASS",
              "action": action_ok, "window": window_ok, "cleanup": cleanup_ok}
    return {"schema": "tag_ch2_c4_episode_qualification_v1",
            "status": "PASS" if all(checks.values()) else "FAIL",
            "checks": checks, "evidence_scope": "POST_CLEANUP_RUNTIME_FACTS",
            "failure_reasons": [k for k, value in checks.items() if not value]}

def parse_export_events(events_path):
    """Return successful exports in authoritative JSONL append order."""
    records=[];seen=set()
    for line_number,line in enumerate(Path(events_path).read_text(encoding="utf-8").splitlines(),1):
        if not line.strip(): continue
        try: event=json.loads(line)
        except json.JSONDecodeError as error:
            records.append({"event_line":line_number,"event_status":"MALFORMED","error":str(error)});continue
        identity=(event.get("problem_id"),event.get("directory"),event.get("export_status"))
        if identity in seen: raise ValueError("DUPLICATE_CAPTURE_EVENT")
        seen.add(identity)
        if event.get("export_status")!="C1_FIXED_PROBLEM_CAPTURED":
            records.append({"event_line":line_number,"event_status":"EXPORT_FAILED","raw_event":event});continue
        records.append({"event_line":line_number,"event_status":"PUBLISHED","raw_event":event})
    return records

def metadata_from_event(registration,event_record,sequence):
    event=event_record["raw_event"];problem=Path(event["directory"])
    if not problem.is_absolute(): problem=Path(event_record["events_root"])/problem
    loaded=selection.read_c1_problem(problem)
    if loaded.problem_id!=event.get("problem_id"): raise ValueError("CAPTURE_EVENT_PROBLEM_MISMATCH")
    if event.get("frozen_roundtrip_verified") is not True: raise ValueError("FROZEN_ROUNDTRIP_NOT_VERIFIED")
    event_bytes=json.dumps(event,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    config_path=Path(event_record["attempt_root"])/"runtime/effective_capture_configuration_validation.json"
    if not config_path.is_file():
        raise ValueError("EFFECTIVE_CONFIGURATION_VALIDATION_MISSING")
    config_validation=json.loads(config_path.read_text(encoding="utf-8"))
    if config_validation.get("overall_configuration_match") is not True:
        raise ValueError("EFFECTIVE_CONFIGURATION_MISMATCH")
    return {"schema":registration.get("metadata_schema",selection.METADATA_SCHEMA),
      **{k:registration[k] for k in ("selection_protocol_id","capture_configuration_id","pilot_slot_id","environment_id","episode_id")},
      "capture_sequence":sequence,"problem_id":loaded.problem_id,
      "capture_event_identity":{"line_number":event_record["event_line"],"canonical_sha256":hashlib.sha256(event_bytes).hexdigest()},
      "problem_manifest_sha256":sha(problem/"problem_manifest.json"),
      "effective_configuration_validation":{"path":str(config_path.resolve()),"sha256":sha(config_path),"overall_configuration_match":True},
      "capture_source_provenance":{"events_file":str(Path(event_record["events_file"]).resolve()),
        "events_file_sha256":sha(event_record["events_file"]),"problem_source":str(problem.resolve()),
        "source_revision":event.get("source_revision")}}

def records_from_capture(registration,attempt_root,metadata_root,config=None,episode_qualification=None,
                         *, write_metadata=True):
    events=Path(attempt_root)/"c1_export/capture_events.jsonl";metadata_root=Path(metadata_root);metadata_root.mkdir(parents=True,exist_ok=True)
    if not events.is_file():
        return []
    rows=[];sequence=0
    for item in parse_export_events(events):
        if item["event_status"]!="PUBLISHED":
            rows.append({"pilot_slot_id":registration["pilot_slot_id"],"environment_id":registration["environment_id"],"episode_id":registration["episode_id"],"capture_sequence":sequence,"record_status":item["event_status"],"failure_reason":item.get("error",item.get("raw_event",{}).get("reason"))});sequence+=1;continue
        item.update({"events_file":str(events),"events_root":str(events.parent),"attempt_root":str(Path(attempt_root))})
        try:
            md=metadata_from_event(registration,item,sequence);mp=metadata_root/f"capture_metadata_{sequence:03d}.json"
            if write_metadata:
                save(mp,md)
            elif not mp.is_file():
                raise ValueError("CAPTURE_METADATA_MISSING_FOR_READ_ONLY_REVIEW")
            else:
                existing=json.loads(mp.read_text())
                if existing != md:
                    raise ValueError("CAPTURE_METADATA_CHANGED_DURING_READ_ONLY_REVIEW")
            row={"pilot_slot_id":registration["pilot_slot_id"],"environment_id":registration["environment_id"],"episode_id":registration["episode_id"],"capture_sequence":sequence,"problem_id":md["problem_id"],"problem_source":md["capture_source_provenance"]["problem_source"],"capture_metadata_path":str(mp),"expected_capture_configuration_id":registration["capture_configuration_id"],"record_status":"EXPORTED"}
            if config is not None:
                from c4_3_configuration import validate_problem_configuration, evaluate_effective_configuration
                manifest=json.loads((Path(row["problem_source"])/"problem_manifest.json").read_text())
                problem_validation=validate_problem_configuration(Path(row["problem_source"]),config,int(manifest["candidate_count"]))
                effective=json.loads((Path(attempt_root)/"runtime/effective_capture_configuration_validation.json").read_text())
                row["problem_configuration_match"]=problem_validation["overall_configuration_match"]
                row["problem_configuration_validation"]=problem_validation
                layers=evaluate_effective_configuration(effective)
                row.update(layers)
                row["capture_configuration_match"] = layers["capture_configuration_match"] and row["problem_configuration_match"]
            if episode_qualification is not None:
                row["episode_qualification_status"]=episode_qualification["status"]
                row["episode_qualification"]=episode_qualification
            rows.append(row)
        except Exception as error:
            rows.append({"pilot_slot_id":registration["pilot_slot_id"],"environment_id":registration["environment_id"],"episode_id":registration["episode_id"],"capture_sequence":sequence,"problem_id":item["raw_event"].get("problem_id"),"problem_source":item["raw_event"].get("directory"),"record_status":"C1_VALIDATION_FAILED","failure_reason":str(error)})
        sequence+=1
    return rows
def build_records(protocol,records):
    validated=[]
    slot_episode={}; episode_slot={}; episode_keys={}
    for raw in records:
        if raw.get("record_status") not in (None,"EXPORTED"):
            slot=raw.get("pilot_slot_id");episode=raw.get("episode_id")
            validate_slot(protocol,slot)
            if slot in slot_episode and slot_episode[slot]!=episode: raise ValueError("PILOT_SLOT_EPISODE_CONFLICT")
            if episode in episode_slot and episode_slot[episode]!=slot: raise ValueError("EPISODE_PILOT_SLOT_CONFLICT")
            slot_episode[slot]=episode;episode_slot[episode]=slot
            validated.append(dict(raw,selection_status=raw.get("record_status")))
            continue
        r=selection.validate_capture_record(protocol,raw)
        slot=r["pilot_slot_id"]; episode=r["episode_id"]; key=(episode,r["capture_sequence"])
        if slot in slot_episode and slot_episode[slot] != episode: raise ValueError("PILOT_SLOT_EPISODE_CONFLICT")
        if episode in episode_slot and episode_slot[episode] != slot: raise ValueError("EPISODE_PILOT_SLOT_CONFLICT")
        if key in episode_keys and episode_keys[key] != r["problem_id"]:
            raise ValueError("EPISODE_CAPTURE_SEQUENCE_CONFLICT")
        if key in episode_keys:
            raise ValueError("DUPLICATE_CAPTURE_REGISTRATION")
        slot_episode[slot]=episode;episode_slot[episode]=slot;episode_keys[key]=r["problem_id"];validated.append(r)
    return selection.select_problems(protocol,validated)
def freeze_records(records,protocol,config,out,attempts=None,evidence_type="SYNTHETIC_TEST_ONLY"):
    out=Path(out)
    if out.exists(): raise ValueError("OUTPUT_ALREADY_EXISTS")
    out.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix="c4_3_capture_",dir=out.parent))
    try:
        if attempts is None:
            attempts=[]
            for slot in protocol["identity_payload"]["episode_plan"]:
                found=[r for r in records if r["pilot_slot_id"]==slot["pilot_slot_id"]]
                attempts.append({"pilot_slot_id":slot["pilot_slot_id"],"target_candidate_count":slot["target_candidate_count"],"status":"NOT_RUN" if not found else "CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM","records":found})
        save(stage/"capture_attempts.json",{"schema":"tag_ch2_c4_capture_attempts_v1","evidence_type":evidence_type,"attempts":attempts})
        fields=["pilot_slot_id","environment_id","episode_id","capture_sequence","problem_id","record_status","failure_reason","candidate_count","actual_effective_horizon","legal_relation_count","c1_valid","capture_metadata_status","selection_status","problem_manifest_sha256"]
        with (stage/"capture_records.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=fields,lineterminator="\n");w.writeheader();w.writerows([{k:r.get(k,"") for k in fields} for r in records])
        save(stage/"selection_result.json",{"schema":"tag_ch2_c4_selection_result_v1","evidence_type":evidence_type,"selection_protocol_id":protocol["selection_protocol_id"],"capture_configuration_id":config["capture_configuration_id"],"records":records})
        manifest={"schema":"tag_ch2_c4_capture_records_manifest_v1","evidence_type":evidence_type,"selection_protocol_id":protocol["selection_protocol_id"],"capture_configuration_id":config["capture_configuration_id"],"files":{n:sha(stage/n) for n in ("capture_attempts.json","capture_records.csv","selection_result.json")}}
        save(stage/"capture_records_manifest.json",manifest)
        for p in stage.rglob("*"):
            if p.is_file():
                with p.open("rb") as f: os.fsync(f.fileno())
        fsync_directory(stage);rename_noreplace(stage,out);fsync_directory(out.parent)
    except Exception:
        import shutil; shutil.rmtree(stage,ignore_errors=True); raise
    return out

def execute_registered_episode(protocol,config,slot,episode_id,attempt_root,executor):
    registration=register_episode(protocol,config,slot,episode_id)
    result=executor(registration,config,Path(attempt_root))
    if result.get("status") not in {"CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM","NO_ELIGIBLE_CAPTURE","PRE_START_GATE_BLOCKED","SAFETY_GATE_BLOCKED","CAPTURE_ABORTED"}: raise ValueError("CAPTURE_STATUS_INVALID")
    return registration,result
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--protocol",type=Path,required=True);ap.add_argument("--configuration",type=Path,required=True);ap.add_argument("--records",type=Path);ap.add_argument("--output",type=Path,required=True);ap.add_argument("--real",action="store_true");ap.add_argument("--real-execution-authorized",action="store_true");ap.add_argument("--slot");ap.add_argument("--episode-id");ap.add_argument("--attempt-root",type=Path);ap.add_argument("--runner-command",nargs=argparse.REMAINDER);a=ap.parse_args()
    protocol=selection.validate_protocol(a.protocol);config=load_config(a.configuration,a.protocol)
    if a.real:
        if not a.real_execution_authorized: raise ValueError("REAL_CAPTURE_AUTHORIZATION_REQUIRED")
        if not all((a.slot,a.episode_id,a.attempt_root,a.runner_command)): raise ValueError("REAL_CAPTURE_ARGUMENTS_MISSING")
        registration=register_episode(protocol,config,a.slot,a.episode_id);a.output.parent.mkdir(parents=True,exist_ok=True);save(a.output.parent/"episode_registration.json",registration)
        planned=validate_slot(protocol,a.slot);limits=config["capture_limits"]
        command=list(a.runner_command)+["--attempt-root",str(a.attempt_root),"--target-candidate-count",str(planned["target_candidate_count"]),"--configured-planning-horizon",str(config["planning"]["configured_planning_horizon"]),"--capture-duration-s",str(limits["capture_duration_limit_s"]),"--max-exported-problems",str(limits["max_exported_problems"]),"--max-navigate-goals",str(limits["max_navigate_goals"]),"--pilot-slot-id",a.slot,"--episode-id",a.episode_id,"--selection-protocol-id",protocol["selection_protocol_id"],"--capture-configuration-id",config["capture_configuration_id"]]
        completed=subprocess.run(command,check=False);summary=a.attempt_root/"runtime/real_execution_summary.json"
        if not summary.is_file(): raise ValueError("REAL_CAPTURE_SUMMARY_MISSING")
        outcome=json.loads(summary.read_text());records=records_from_capture(registration,a.attempt_root,a.attempt_root/"capture_metadata")
        print(json.dumps({"status":outcome.get("status"),"runner_returncode":completed.returncode,"registration":registration,"records":records},sort_keys=True));return 0 if outcome.get("status") in ("CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM","NO_ELIGIBLE_CAPTURE") else 2
    records=json.loads(a.records.read_text()) if a.records else []
    result=build_records(protocol,records); print(json.dumps({"status":"PASS","output":str(freeze_records(result,protocol,config,a.output))},sort_keys=True)); return 0
if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as e: print(json.dumps({"status":"FAIL","error":str(e)},sort_keys=True),file=sys.stderr); raise SystemExit(1)
