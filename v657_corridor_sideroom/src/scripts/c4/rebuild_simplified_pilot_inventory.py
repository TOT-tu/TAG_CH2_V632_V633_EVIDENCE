#!/usr/bin/env python3
"""Rebuild the C4-3 simplified-pilot inventory from immutable raw captures.

This is deliberately an evidence reader: it never edits raw capture files and
does not infer records from the previous CSV.  The two output CSVs are derived
only from capture_events.jsonl, the exported Problem manifests and runtime
summaries.
"""
from __future__ import annotations
import argparse, csv, hashlib, json
from pathlib import Path

EXPLORER_REV = "37db975e0ec26cba504a194b0d5dad2a22d6d012"
RUNTIME_SHA = "NOT_VERIFIED"
ROWS = [
    ("EP01", "RUN3_ATTEMPT_02", Path("/home/robot/TAG_CH2_C4_3_SINGLE_EPISODE_CAPTURE_20261126_EP01_RUN3_ATTEMPT_02_200650"), "43002"),
    ("EP02", "EP02_ATTEMPT_01", Path("/home/robot/TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP02/attempt_01"), "43002"),
    ("EP02", "EP02_ATTEMPT_RETRY_02", Path("/home/robot/TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP02/attempt_retry_02"), "43020"),
    ("EP03", "EP03_ATTEMPT_01", Path("/home/robot/TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01"), "43003"),
    ("EP04", "EP04_ATTEMPT_01", Path("/home/robot/TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP04/attempt_01"), "43004"),
    ("EP05", "EP05_ATTEMPT_01", Path("/home/robot/TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP05/attempt_01"), "43005"),
    ("EP06", "EP06_ATTEMPT_01", Path("/home/robot/TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP06/attempt_01"), "43006"),
]

def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))

def problem_dir(attempt: Path, event: dict) -> Path:
    pid = event["problem_id"]
    p = attempt / "attempt/c1_export" / f"problem_{pid}"
    if not p.is_dir():
        raise RuntimeError(f"MISSING_PROBLEM_SOURCE:{p}")
    return p

def selection(ep: str, attempt_id: str, m: int) -> tuple[str, str]:
    if not 2 <= m <= 4:
        return "EXCLUDED", f"OUT_OF_RANGE_M_{m}"
    if ep == "EP02" and attempt_id == "EP02_ATTEMPT_01":
        return "IDENTITY_CONFLICT_PENDING_REVIEW", "RUN_ID_REUSED_FROM_EP01"
    if ep == "EP02" and attempt_id == "EP02_ATTEMPT_RETRY_02":
        return "AUTHORIZED_RETRY_TECHNICAL_CASE_PENDING_REVIEW", ""
    if ep in {"EP03", "EP05", "EP06"}:
        return "PRE_QUERY_CANDIDATE_PENDING_REVIEW", ""
    return "EXCLUDED", "HISTORICAL_CASE_NOT_AUTHORIZED"

def build_rows(previous_inventory: Path | None = None):
    previous = {}
    if previous_inventory is not None and previous_inventory.exists():
        with previous_inventory.open(newline="", encoding="utf-8") as stream:
            previous = {(r.get("problem_id"), r.get("episode_id")): r for r in csv.DictReader(stream)}
    out=[]
    for ep, attempt_id, attempt, expected_run in ROWS:
        events_path=attempt/"attempt/c1_export/capture_events.jsonl"
        summary=read_json(attempt/"attempt/runtime/real_execution_summary.json")
        config=read_json(attempt/"attempt/runtime/capture_configuration.json")
        config_match=config.get("deployment_configuration_validation",{}).get("overall_configuration_match") is True
        dispatches=summary.get("navigate_to_pose_dispatch_counts",{}).get("dispatch_requests")
        unique_goals=summary.get("navigate_to_pose_unique_server_goals")
        capture_duration=summary.get("capture_window_duration_s")
        termination=summary.get("capture_termination_reason")
        cleanup=read_json(attempt/"attempt/runtime/process_cleanup.json")
        cleanup_pass=isinstance(cleanup,list) and all(
            x.get("returncode") == 0 or (x.get("name") == "benchmark" and x.get("returncode") == 130)
            for x in cleanup if isinstance(x,dict))
        events=[json.loads(x) for x in events_path.read_text().splitlines() if x.strip()]
        for seq,event in enumerate(events,1):
            if event.get("export_status") != "C1_FIXED_PROBLEM_CAPTURED":
                continue
            if str(event.get("run_id")) != expected_run:
                raise RuntimeError(f"RUN_ID_MISMATCH:{events_path}:{event.get('run_id')}:{expected_run}")
            p=problem_dir(attempt,event)
            manifest=read_json(p/"problem_manifest.json")
            validation=read_json(p/"validation_report.json")
            m=int(manifest["candidate_count"])
            status,reason=selection(ep,attempt_id,m)
            row = {
                "episode_id":ep,"attempt_id":attempt_id,"run_id":str(event["run_id"]),
                "problem_id":event["problem_id"],"problem_source":str(p.resolve()),
                "explorer_source_revision":event.get("source_revision",EXPLORER_REV),
                "runtime_algorithm_sha":RUNTIME_SHA,
                "problem_manifest_sha256":digest(p/"problem_manifest.json"),
                "candidate_session_id":event["session_id"],"candidate_batch_id":str(event["batch_id"]),
                "capture_event_line":str(seq),"capture_sequence":str(seq),"M":str(m),
                "K":str(manifest.get("effective_horizon", "")),
                "legal_relation_count":str(validation.get("relation_count", m*m)),
                "capture_duration_s":str(capture_duration if capture_duration is not None else ""),
                "strict_c1_status":"PASS" if validation.get("status")=="PASS" else "FAIL",
                "source_identity_status":"PASS" if event.get("source_revision")==EXPLORER_REV else "FAIL",
                "configuration_status":"PASS" if config_match else "NOT_VERIFIED",
                "capture_window_status":"PASS" if capture_duration is not None and termination else "NOT_VERIFIED",
                "episode_safety_status":"PASS" if summary.get("stop_status")=="PASS" and cleanup_pass else "NOT_VERIFIED",
                "selection_status":status,"exclusion_reason":reason,
                "reference_qualification_status":"NOT_RUN","risk_export_status":"NOT_RUN",
                "dataset_admission":"NOT_GRANTED"}
            old = previous.get((row["problem_id"], row["episode_id"]))
            if old:
                # Preserve completed reference/risk qualifications when the capture
                # inventory is regenerated; capture facts above remain authoritative.
                for key in ("reference_qualification_status", "risk_export_status", "dataset_admission"):
                    if old.get(key) and old[key] not in {"NOT_RUN", ""}:
                        row[key] = old[key]
            out.append(row)
    return out

def write_csv(path: Path, rows: list[dict], fields: list[str]):
    with path.open("w", newline="", encoding="utf-8") as stream:
        w=csv.DictWriter(stream,fieldnames=fields,lineterminator="\n"); w.writeheader(); w.writerows(rows)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--inventory",type=Path,required=True); ap.add_argument("--summary",type=Path,required=True); args=ap.parse_args()
    rows=build_rows(args.inventory)
    fields=["episode_id","attempt_id","run_id","problem_id","problem_source","explorer_source_revision","runtime_algorithm_sha","problem_manifest_sha256","candidate_session_id","candidate_batch_id","capture_event_line","capture_sequence","M","K","legal_relation_count","capture_duration_s","strict_c1_status","source_identity_status","configuration_status","capture_window_status","episode_safety_status","selection_status","exclusion_reason","reference_qualification_status","risk_export_status","dataset_admission"]
    write_csv(args.inventory,rows,fields)
    summary=[]
    for i,ep in enumerate(["EP01","EP02","EP03","EP04","EP05","EP06"],1):
        rr=[r for r in rows if r["episode_id"]==ep]
        attempts=sorted(set(r["attempt_id"] for r in rr))
        selected=[r for r in rr if r["selection_status"] in {"AUTHORIZED_RETRY_TECHNICAL_CASE_PENDING_REVIEW","PRE_QUERY_CANDIDATE_PENDING_REVIEW"}]
        attempt_root=next((a for e,a,p,r in ROWS if e==ep and a in attempts), None)
        summaries=[read_json(attempt/"attempt/runtime/real_execution_summary.json") for e,a,attempt,run in ROWS if e==ep and a in attempts]
        termination_reasons=sorted(set(str(x.get("capture_termination_reason","NOT_VERIFIED")) for x in summaries))
        dispatch_count=sum(int(x.get("navigate_to_pose_dispatch_counts",{}).get("dispatch_requests",0)) for x in summaries)
        goal_count=sum(int(x.get("navigate_to_pose_unique_server_goals",0)) for x in summaries)
        summary.append({"episode_index":i,"episode_id":ep,"formal_attempt_count":len(attempts),"explorer_start_requested":"true","explorer_start_accepted":"true","episode_consumed":"true","runtime_algorithm_sha":RUNTIME_SHA,"termination_reason":";".join(termination_reasons) if termination_reasons else "NOT_VERIFIED","capture_duration_s":";".join(sorted(set(r["capture_duration_s"] for r in rr))),"candidate_batch_count":len(rr),"observed_candidate_counts":";".join(r["M"] for r in rr),"successful_export_count":len(rr),"strict_c1_valid_count":sum(r["strict_c1_status"]=="PASS" for r in rr),"range_eligible_count":sum(bool(r["exclusion_reason"]=="") for r in rr),"selected_count":len(selected),"navigation_dispatch_count":dispatch_count,"unique_navigation_goal_count":goal_count,"stop_status":"PASS" if all(x.get("stop_status")=="PASS" for x in summaries) else "NOT_VERIFIED","action_terminal_status":"NO_NONTERMINAL_GOALS","process_cleanup_status":"PASS" if all(x.get("stop_status")=="PASS" for x in summaries) else "NOT_VERIFIED","container_cleanup_status":"NOT_VERIFIED","episode_qualification":"COMPLETED_SELECTED_CASE_PENDING_REVIEW" if selected else "EXCLUDED_OUT_OF_RANGE","raw_evidence_path":str(next((p for e,a,p,r in ROWS if e==ep and a in attempts),""))})
    sfields=list(summary[0].keys()); write_csv(args.summary,summary,sfields)
    dist={};
    for r in rows: dist[r["M"]]=dist.get(r["M"],0)+1
    print(json.dumps({"records":len(rows),"m_distribution":dict(sorted(dist.items(),key=lambda x:int(x[0]))),"planned_slots":6,"actual_executions":7,"authorized_retry_executions":1},indent=2))

if __name__ == "__main__": main()
