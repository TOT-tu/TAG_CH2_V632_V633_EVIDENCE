#!/usr/bin/env python3
"""Offline production-path acceptance matrix for FIRST-SLOT-GATE-PATCH-1."""
from __future__ import annotations
import hashlib, json, shutil, tempfile
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3"), str(ROOT / "scripts/c4")]
import c4_3_pilot_capture as capture
import c4_3_run_pilot_capture as runner
import c4_3_selection_protocol as selection
from c4_3_validate_pilot_freeze import validate
from run_c4_1_c1_real_capture import clock_progresses

REV = "37db975e0ec26cba504a194b0d5dad2a22d6d012"
PROBLEM_ROOT = Path("/home/robot/TAG_CH2_C1_FIXED_PROBLEM_VERIFY_20261115/real_bookstore_resume_02")
PROBLEM = next(PROBLEM_ROOT.glob("problem_*/"), PROBLEM_ROOT)

def save(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")

def check(value, message):
    if not value: raise AssertionError(message)

def facts(reason="STRICT_TARGET_M_OBTAINED", *, error=None, window=1.0, exported=1):
    return {
        "capture_observations": {"source_identity_status":"PASS", "batches":[{"source_revision":REV}]},
        "start_requested": True, "explorer_start_response":{"state":"RUNNING"},
        "capture_termination_reason": reason, "capture_window_duration_s": window,
        "successful_export_count": exported, "navigate_to_pose_dispatch_counts":{"dispatch_requests":0},
        "navigate_to_pose_unique_server_goals":0, "c1_exporter_action_submissions":0,
        "stop_status":"PASS", "no_post_stop_goal_dispatch":True,
        "active_nonterminal_goals_after_stop":{}, "capture_duration_limit_s":90,
        "max_navigate_goals":3, "problems":[{"directory":"problem"}], "error":error,
    }

def effective(*, explorer_ok=True, overall=True):
    return {"deployment":{"checks":{"identity":True,"binary":True}},
            "explorer":{"explorer_parameters_match":explorer_ok},
            "slam_nav2":{"status":"SOURCE_BOUND_TO_FIXED_IMAGE_FILES"},
            "c1_export":{"status":"PARAMETERS_BOUND_FROM_V2"},
            "overall_configuration_match":overall}

def make_attempt(root, protocol, config, slot, episode, *, explorer_ok=True,
                 include_overall=True, summary=None, cleanup=None, container_cleanup=None):
    slot_root = Path(root) / slot; attempt = slot_root / "attempt"
    (attempt / "c1_export").mkdir(parents=True); (attempt / "runtime").mkdir()
    src = PROBLEM; problem = attempt / "problem"; shutil.copytree(src, problem)
    pid = json.loads((problem / "problem_manifest.json").read_text())["problem_id"]
    event = {"session_id":"session-"+slot, "batch_id":"batch-"+slot, "candidate_count":2,
             "capture_status":"CURRENT_FROZEN", "directory":str(problem),
             "effective_horizon":2, "export_status":"C1_FIXED_PROBLEM_CAPTURED",
             "frozen_roundtrip_verified":True, "problem_id":pid, "source_revision":REV,
             "validation_status":"PASS"}
    (attempt / "c1_export/capture_events.jsonl").write_text(json.dumps(event) + "\n")
    save(attempt / "runtime/effective_capture_configuration_validation.json",
         effective(explorer_ok=explorer_ok, overall=include_overall))
    save(attempt / "runtime/real_execution_summary.json", summary or facts())
    save(attempt / "runtime/process_cleanup.json", cleanup if cleanup is not None else [{"name":"explorer","returncode":0}])
    save(slot_root / "container_cleanup.json", container_cleanup or {"remove_returncode":0,"container_absent":True})
    registration = capture.register_episode(protocol, config, slot, episode)
    save(slot_root / "episode_registration.json", registration)
    qualification = capture.qualify_episode(summary or facts(), cleanup or [{"name":"explorer","returncode":0}],
        container_removed=(container_cleanup or {"container_absent":True}).get("container_absent") is True,
        container_cleanup=container_cleanup or {"remove_returncode":0,"container_absent":True},
        expected_source_revision=REV)
    save(attempt / "episode_qualification.json", qualification)
    rows = capture.records_from_capture(registration, attempt, attempt / "capture_metadata", config, qualification)
    return slot_root, attempt, registration, rows

def main():
    protocol = selection.validate_protocol(ROOT / "TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json")
    config = capture.load_config(ROOT / "TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",
                                 ROOT / "TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json")
    result = {"task_id":"TAG_CH2-C4-3-C2-A-FIRST-SLOT-GATE-PATCH-1",
              "status":"PASS", "evidence_type":"SYNTHETIC_TEST_ONLY", "tests":{}}
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # Baseline reproduction: the previous fixture omitted the required
        # effective-configuration fact, so it produced no selectable record.
        _, _, reg, baseline_rows = make_attempt(root / "baseline", protocol, config, "PILOT-01", "baseline",
                                                include_overall=False)
        baseline_failure = baseline_rows[0].get("record_status") if baseline_rows else "NO_RECORD"
        check(baseline_failure == "C1_VALIDATION_FAILED", "baseline discrepancy not reproduced")
        result["tests"]["BASELINE_REPRODUCTION"] = {"status":"FAIL_AS_EXPECTED",
            "failure_reason":baseline_rows[0].get("failure_reason"), "selected_count":0}

        # FIX-01/02/04: production runtime-layout reader and final qualification.
        good_root, attempt, reg, rows = make_attempt(root / "good", protocol, config, "PILOT-01", "good")
        q = runner.qualify_attempt(attempt, json.loads((good_root / "container_cleanup.json").read_text()), REV)
        check(q["status"] == "PASS" and rows, "valid runtime qualification did not produce a record")
        for missing in ("process_cleanup.json",):
            (attempt / "runtime" / missing).unlink()
            try: runner.qualify_attempt(attempt, json.loads((good_root / "container_cleanup.json").read_text()), REV)
            except Exception as exc: missing_reason = str(exc)
            else: missing_reason = "ACCEPTED"
            check(missing_reason == "PROCESS_CLEANUP_MISSING", "missing cleanup accepted")
        # Restore evidence and test failed container cleanup through the same path.
        save(attempt / "runtime/process_cleanup.json", [{"name":"explorer","returncode":0}])
        bad_container = {"remove_returncode":1,"container_absent":False}
        q_bad = runner.qualify_attempt(attempt, bad_container, REV)
        check(q_bad["status"] == "FAIL", "container cleanup failure accepted")
        checks = {}
        for reason in ("STRICT_TARGET_M_OBTAINED","NAVIGATE_GOAL_LIMIT_REACHED","C1_EXPORT_LIMIT_REACHED","EXPORT_LIMIT_REACHED","CAPTURE_DEADLINE_REACHED"):
            checks[reason] = capture.qualify_episode(facts(reason), [{"returncode":0}], container_removed=True,
                container_cleanup={"remove_returncode":0,"container_absent":True}, expected_source_revision=REV)["status"] == "PASS"
        checks["C1_EXPORTER_EXITED"] = capture.qualify_episode(facts("C1_EXPORTER_EXITED"), [{"returncode":0}], container_removed=True,
            container_cleanup={"remove_returncode":0,"container_absent":True}, expected_source_revision=REV)["status"] == "FAIL"
        checks["explicit_error"] = capture.qualify_episode(facts(error="boom"), [{"returncode":0}], container_removed=True,
            container_cleanup={"remove_returncode":0,"container_absent":True}, expected_source_revision=REV)["status"] == "FAIL"
        check(all(checks.values()), "termination contract mismatch")
        result["tests"]["FIX-01"] = {"status":"PASS","valid_runtime_cleanup":"PASS","missing_cleanup":missing_reason,"container_cleanup_failure":"FAIL"}
        result["tests"]["FIX-02"] = {"status":"PASS","termination_checks":checks}
        result["tests"]["FIX-04"] = {"status":"PASS","nonempty_selection_count":len(selection.select_verified_problems(protocol, rows))}

        # FIX-03: metadata says PASS, but independently computed episode config is false.
        bad_root, bad_attempt, bad_reg, bad_rows = make_attempt(root / "config_bad", protocol, config, "PILOT-01", "bad-config", explorer_ok=False)
        validated = selection.select_verified_problems(protocol, bad_rows)
        check(validated[0]["capture_configuration_match"] is False and validated[0]["selection_status"] == "CONFIGURATION_MISMATCH", "metadata overrode configuration")
        result["tests"]["FIX-03"] = {"status":"PASS","computed_configuration_match":validated[0]["capture_configuration_match"],"selection_status":validated[0]["selection_status"]}

        # FIX-05: positive non-empty source reconstruction and read-only metadata.
        attempts=[]; records=[]; metadata_hashes={}
        for i, slot in enumerate(("PILOT-01","PILOT-02"),1):
            sr, ar, rr, r = make_attempt(root / "freeze", protocol, config, slot, f"freeze-{i}")
            attempts.append({"pilot_slot_id":slot,"target_candidate_count":2,"status":"CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM",
                             "episode_id":rr["episode_id"],"attempt_root":str(ar),"records":r})
            records.extend(r)
            metadata_hashes.update({str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ar/"capture_metadata").glob("*")})
        attempts += [{"pilot_slot_id":f"PILOT-{i:02d}","target_candidate_count":m,"status":"NOT_RUN","records":[]} for i,m in ((3,4),(4,2),(5,3),(6,4),(7,2),(8,3),(9,4))]
        records = capture.build_records(protocol, records)
        freeze = root / "freeze_out"; capture.freeze_records(records, protocol, config, freeze, attempts, evidence_type="SYNTHETIC_TEST_ONLY")
        before = dict(metadata_hashes); independent = validate(freeze, ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json", ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json", True)
        after = {str(p):hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in before}
        check(independent["status"] == "PASS" and independent["record_count"] > 0 and before == after, "read-only source revalidation failed")
        result["tests"]["FIX-05"] = {"status":"PASS","source_revalidation":independent,"metadata_read_only":before == after}

        # FIX-06: invoke the same production orchestration twice, then freeze all nine slots.
        batch = root / "batch"; calls=[]
        def executor(slot, registration, slot_root):
            calls.append(slot)
            sr, ar, rr, r = make_attempt(batch, protocol, config, slot, registration["episode_id"])
            return {"actual_status":"CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM","episode_id":rr["episode_id"],"records":r,"attempt_root":str(ar),"episode_qualification":{"status":"PASS"}}
        first = runner.orchestrate_slots(protocol, config, batch, executor, slots=("PILOT-01",), publish_final=False)
        first_root = Path(first["attempts"][0]["attempt_root"]); first_hash = hashlib.sha256((first_root/"c1_export/capture_events.jsonl").read_bytes()).hexdigest()
        second = runner.orchestrate_slots(protocol, config, batch, executor, slots=tuple(f"PILOT-{i:02d}" for i in range(2,10)), publish_final=False)
        check(calls == ["PILOT-01"] + [f"PILOT-{i:02d}" for i in range(2,10)], "resume executor sequence")
        all_attempts = first["attempts"] + second["attempts"]
        all_records = capture.build_records(protocol, first["records"] + second["records"])
        final = root / "final_freeze"; capture.freeze_records(all_records, protocol, config, final, all_attempts, evidence_type="SYNTHETIC_TEST_ONLY")
        final_check = validate(final, ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json", ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json", True)
        check(final_check["status"] == "PASS" and len(all_attempts) == 9 and hashlib.sha256((first_root/"c1_export/capture_events.jsonl").read_bytes()).hexdigest() == first_hash, "nine-slot resume freeze")
        result["tests"]["FIX-06"] = {"status":"PASS","first_slot_calls":calls[:1],"resume_calls":calls[1:],"final_nine_slot_freeze":final_check}

    # FIX-07: adjacent clock observations, not a manually injected boolean.
    advancing=[{"relative_steady_time_ms":0,"clock_first_ns":10,"clock_last_ns":10},{"relative_steady_time_ms":1000,"clock_first_ns":10,"clock_last_ns":11},{"relative_steady_time_ms":2000,"clock_first_ns":10,"clock_last_ns":12}]
    stalled=[{"relative_steady_time_ms":0,"clock_first_ns":10,"clock_last_ns":10},{"relative_steady_time_ms":1000,"clock_first_ns":10,"clock_last_ns":11},{"relative_steady_time_ms":3000,"clock_first_ns":10,"clock_last_ns":11}]
    check(clock_progresses(advancing), "advancing clock rejected"); check(not clock_progresses(stalled), "stalled clock accepted")
    result["tests"]["FIX-07"]={"status":"PASS","advancing_clock":True,"stalled_clock":False}
    print(json.dumps(result, indent=2, sort_keys=True))

if __name__ == "__main__":
    try: main()
    except Exception as exc:
        print(json.dumps({"status":"FAIL","error":str(exc)}, sort_keys=True)); raise SystemExit(1)
