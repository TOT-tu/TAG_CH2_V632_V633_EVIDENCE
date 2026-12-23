#!/usr/bin/env python3
"""Independent disk-based validation for a C4-3 pilot freeze."""
from __future__ import annotations
import argparse, csv, hashlib, json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c4")]
import c4_3_selection_protocol as selection

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def validate(freeze, protocol_path, configuration_path=None, allow_synthetic=False):
    freeze=Path(freeze); protocol=selection.validate_protocol(Path(protocol_path))
    config=None
    if configuration_path:
        import c4_3_pilot_capture as capture
        config=capture.load_config(Path(configuration_path),Path(protocol_path))
    manifest=json.loads((freeze/"capture_records_manifest.json").read_text())
    files={n:sha(freeze/n) for n in ("capture_attempts.json","capture_records.csv","selection_result.json")}
    if files != manifest.get("files"): raise ValueError("FREEZE_FILE_HASH_MISMATCH")
    attempts=json.loads((freeze/"capture_attempts.json").read_text())
    if configuration_path and attempts.get("evidence_type") != "REAL_ROS_EVIDENCE" and not allow_synthetic: raise ValueError("REAL_EVIDENCE_TYPE_REQUIRED")
    planned={x["pilot_slot_id"] for x in protocol["identity_payload"]["episode_plan"]}
    attempt_rows=attempts.get("attempts",[])
    actual_list=[x.get("pilot_slot_id") for x in attempt_rows]
    actual=set(actual_list)
    if len(actual_list) != len(set(actual_list)): raise ValueError("DUPLICATE_PILOT_SLOT")
    if actual != planned: raise ValueError("NINE_SLOT_ACCOUNTING_INVALID")
    result=json.loads((freeze/"selection_result.json").read_text())
    if configuration_path and result.get("evidence_type") != "REAL_ROS_EVIDENCE" and not allow_synthetic: raise ValueError("SELECTION_EVIDENCE_TYPE_INVALID")
    if config and result.get("capture_configuration_id") != config["capture_configuration_id"]: raise ValueError("CONFIGURATION_BINDING_INVALID")
    records=result.get("records",[])
    source_records=[]
    reconstruction=[]
    for attempt in attempt_rows:
        attempt_root=attempt.get("attempt_root")
        if configuration_path and not allow_synthetic and not attempt_root and any(
            r.get("record_status") in (None,"EXPORTED") for r in attempt.get("records", [])):
            raise ValueError("SOURCE_RECORD_RECONSTRUCTION_MISSING")
        if config is not None:
            for declared in attempt.get("records",[]):
                source_path=declared.get("problem_source")
                if source_path and Path(source_path).is_dir():
                    from c4_3_configuration import validate_problem_configuration
                    manifest=json.loads((Path(source_path)/"problem_manifest.json").read_text())
                    semantic=validate_problem_configuration(Path(source_path),config,int(manifest["candidate_count"]))
                    expected_declared = next((x for x in records
                                              if x.get("pilot_slot_id") == declared.get("pilot_slot_id")
                                              and x.get("episode_id") == declared.get("episode_id")
                                              and x.get("capture_sequence") == declared.get("capture_sequence")), {})
                    if (not semantic["overall_configuration_match"] and
                            expected_declared.get("selection_status") == "SELECTED_PRE_QUERY"):
                        raise ValueError("PROBLEM_CONFIGURATION_REVALIDATION_FAILED")
        if configuration_path and attempt_root:
            import c4_3_pilot_capture as capture
            registration_path=Path(attempt_root).parent/"episode_registration.json"
            if not registration_path.is_file():
                registration_path=Path(attempt_root).parent.parent/"episode_registration.json"
            registration=json.loads(registration_path.read_text()) if registration_path.is_file() else {
                "selection_protocol_id":protocol["selection_protocol_id"],"capture_configuration_id":config["capture_configuration_id"],
                "pilot_slot_id":attempt["pilot_slot_id"],"environment_id":protocol["identity_payload"]["environment_plan"]["environment_id"],
                "episode_id":attempt.get("episode_id",""),"metadata_schema":protocol["identity_payload"].get("metadata_schema",selection.METADATA_SCHEMA)}
            qpath=Path(attempt_root)/"episode_qualification.json"
            qualification=json.loads(qpath.read_text()) if qpath.is_file() else None
            runtime=Path(attempt_root)/"runtime"
            summary_path=runtime/"real_execution_summary.json"
            cleanup_path=runtime/"process_cleanup.json"
            container_path=Path(attempt_root).parent/"container_cleanup.json"
            if not allow_synthetic:
                if not summary_path.is_file() or not cleanup_path.is_file() or not container_path.is_file():
                    raise ValueError("EPISODE_RUNTIME_EVIDENCE_MISSING")
                summary=json.loads(summary_path.read_text())
                cleanup=json.loads(cleanup_path.read_text())
                container_cleanup=json.loads(container_path.read_text())
                recomputed_qualification=capture.qualify_episode(
                    summary, cleanup,
                    container_removed=container_cleanup.get("container_absent") is True,
                    container_cleanup=container_cleanup,
                    expected_source_revision=config["deployment_identity"]["explorer_revision"])
                if qualification != recomputed_qualification:
                    raise ValueError("EPISODE_QUALIFICATION_RECOMPUTE_MISMATCH")
                qualification=recomputed_qualification
            rebuilt=capture.records_from_capture(
                registration,Path(attempt_root),Path(attempt_root)/"capture_metadata",
                config,qualification,write_metadata=False)
            reconstruction.append({"pilot_slot_id":attempt["pilot_slot_id"],"record_count":len(rebuilt),"status":"PASS"})
            for source_record in rebuilt:
                if source_record.get("record_status") not in (None,"EXPORTED"): continue
                if config is not None:
                    from c4_3_configuration import validate_problem_configuration
                    manifest=json.loads((Path(source_record["problem_source"])/"problem_manifest.json").read_text())
                    semantic=validate_problem_configuration(Path(source_record["problem_source"]),config,int(manifest["candidate_count"]))
                    # A source record with a configuration mismatch is a
                    # valid diagnostic exclusion; only an actually selected
                    # mismatching record is a freeze failure.
                    expected_record = next((x for x in records
                                            if x.get("pilot_slot_id") == source_record.get("pilot_slot_id")
                                            and x.get("episode_id") == source_record.get("episode_id")
                                            and x.get("capture_sequence") == source_record.get("capture_sequence")), {})
                    if (not semantic["overall_configuration_match"] and
                            expected_record.get("selection_status") == "SELECTED_PRE_QUERY"):
                        raise ValueError("PROBLEM_CONFIGURATION_REVALIDATION_FAILED")
                source_records.append(selection.validate_capture_record(protocol, source_record))
        else:
            for source_record in attempt.get("records",[]):
                if source_record.get("record_status") not in (None,"EXPORTED"): continue
                source_records.append(selection.validate_capture_record(protocol, source_record))
    recomputed=selection.select_problems(protocol, source_records)
    if recomputed != records: raise ValueError("FROZEN_RECORD_SOURCE_MISMATCH")
    return {"status":"PASS","record_count":len(records),"selected_count":sum(r.get("selection_status")=="SELECTED_PRE_QUERY" for r in records),"manifest_sha256":sha(freeze/"capture_records_manifest.json"),"selection_sha256":sha(freeze/"selection_result.json"),"source_revalidation":"DISK_RELOADED","source_reconstruction":reconstruction or [{"status":"FALLBACK_RECORD_REVIEW"}]}
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--freeze",type=Path,required=True);ap.add_argument("--protocol",type=Path,required=True);ap.add_argument("--configuration",type=Path);ap.add_argument("--allow-synthetic",action="store_true");a=ap.parse_args(); print(json.dumps(validate(a.freeze,a.protocol,a.configuration,a.allow_synthetic),sort_keys=True))
if __name__=="__main__":
    try: main()
    except Exception as e: print(json.dumps({"status":"FAIL","error":str(e)})); raise SystemExit(1)
