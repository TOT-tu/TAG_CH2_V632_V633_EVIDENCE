#!/usr/bin/env python3
"""Run the nine-slot C4-3-A pilot capture and freeze one selection directory."""
from __future__ import annotations
import argparse, csv, hashlib, json, os, shutil, subprocess, time, uuid, re
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c3"),str(ROOT/"scripts/c4")]
import c4_3_pilot_capture as capture
import c4_3_selection_protocol as selection
from c4_3_validate_pilot_freeze import validate as validate_pilot_freeze
from c4_3_configuration import validate_deployment

IMAGE="autonomous-exploration-benchmark:jazzy-harmonic"
IMAGE_ID="sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59"
FRONTIER_SHA="37db975e0ec26cba504a194b0d5dad2a22d6d012"

def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,value):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    Path(path).write_text(json.dumps(value,indent=2,sort_keys=True,allow_nan=False)+"\n")
def require(v,m):
    if not v: raise RuntimeError(m)

def batch_manifest(batch_id, protocol, config, algorithm_sha, frontier_development_sha,
                   frozen_source_sha, deployment_identity):
    run_base = 1_000_000 + (int(batch_id.split("-")[-1][:8], 16) % 800_000_000)
    return {"schema":"tag_ch2_c4_3_pilot_batch_manifest_v1", "pilot_batch_id":batch_id,
            "selection_protocol_id":protocol["selection_protocol_id"],
            "capture_configuration_id":config["capture_configuration_id"],
            "algorithm_sha":algorithm_sha,
            "frontier_development_repository_head":frontier_development_sha,
            "frontier_frozen_source_revision":frozen_source_sha,
            "deployment_identity":deployment_identity,
            "run_ids":{f"PILOT-{i:02d}":run_base+i for i in range(1,10)},
            "slots":[x["pilot_slot_id"] for x in protocol["identity_payload"]["episode_plan"]]}

def validate_resume_authorization(batch_root, review_anchor):
    root=Path(batch_root); manifest=json.loads((root/"pilot_batch_manifest.json").read_text())
    checkpoint=root/"checkpoints/first_slot/first_slot_evidence_summary.json"
    auth=root/"checkpoints/first_slot/gpt_review_authorization.json"
    require(re.fullmatch(r"[0-9a-f]{64}",review_anchor or "") is not None,"REVIEW_ANCHOR_INVALID")
    require(checkpoint.is_file() and sha(checkpoint)==review_anchor,"FIRST_SLOT_ANCHOR_MISMATCH")
    require(auth.is_file(),"GPT_REVIEW_AUTHORIZATION_MISSING")
    authorization=json.loads(auth.read_text())
    require(authorization.get("status")=="APPROVED","GPT_REVIEW_NOT_APPROVED")
    require(authorization.get("pilot_batch_id")==manifest["pilot_batch_id"],"REVIEW_BATCH_MISMATCH")
    require(authorization.get("review_anchor")==review_anchor,"REVIEW_AUTHORIZATION_ANCHOR_MISMATCH")
    return manifest

def qualify_attempt(attempt_root, container_cleanup, expected_source_revision=FRONTIER_SHA):
    """Read the production runtime evidence layout before qualifying an episode."""
    attempt_root = Path(attempt_root)
    summary_path = attempt_root / "runtime/real_execution_summary.json"
    cleanup_path = attempt_root / "runtime/process_cleanup.json"
    require(summary_path.is_file(), "REAL_EXECUTION_SUMMARY_MISSING")
    require(cleanup_path.is_file(), "PROCESS_CLEANUP_MISSING")
    summary = json.loads(summary_path.read_text())
    cleanup = json.loads(cleanup_path.read_text())
    return capture.qualify_episode(summary, cleanup,
                                   container_removed=container_cleanup.get("container_absent") is True,
                                   container_cleanup=container_cleanup,
                                   expected_source_revision=expected_source_revision)

def classify_exporter_exit(summary_path):
    """Classify an exited exporter from its production summary, never by exit code alone."""
    try:
        summary=json.loads(Path(summary_path).read_text())
    except (OSError, json.JSONDecodeError):
        return "UNEXPECTED_EXPORTER_EXIT"
    reason=summary.get("terminal_reason")
    return reason if reason in {"CAPTURE_DEADLINE_REACHED","EXPORT_LIMIT_REACHED","REQUESTED_STOP","EXPORTER_INTERNAL_ERROR"} else "UNEXPECTED_EXPORTER_EXIT"

def episode_id(slot): return f"c4-3-c2-a-{slot.lower()}-{uuid.uuid4().hex}"

def run_episode(*, slot, registration, run_root, deployment, algorithm_repo, frontier_repo,
                explorer_params, validator, algorithm_sha, launcher, config, run_id=None):
    slot_root=Path(run_root)/slot
    attempt=slot_root/"attempt"; output=slot_root/"slot_result.json"
    slot_root.mkdir(parents=True,exist_ok=False)
    slot_root.chmod(0o777)
    save(slot_root/"episode_registration.json",registration)
    explorer=str(Path(deployment)/"deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer")
    control=str(Path(deployment)/"deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_exploration_ctl")
    exporter=str(Path(deployment)/"deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_fixed_problem_exporter")
    for p in (explorer,control,exporter,validator,explorer_params): require(Path(p).is_file(),"DEPLOYMENT_FILE_MISSING:"+str(p))
    container=f"tag_ch2_c4_3_{slot.lower()}_{os.getpid()}_{int(time.time())}"
    command=["docker","create","--name",container,"--network","bridge","--shm-size","1g",
             "-e","ROS_DISTRO=jazzy","-e",f"ROS_DOMAIN_ID={190+int(slot[-2:])}","-e","ROS_LOCALHOST_ONLY=1","-e","DISPLAY=:0","-e","QT_X11_NO_MITSHM=1","-e","XAUTHORITY=/tmp/c1_xauth","-e","NVIDIA_DRIVER_CAPABILITIES=all","-e","LIBGL_ALWAYS_SOFTWARE=0",
             "-e",f"TAG_CH2_IMAGE_ID={IMAGE_ID}","-e",f"TAG_CH2_EXPLORER_BINARY_SHA={sha(explorer)}",
             "-e",f"TAG_CH2_CONTROL_BINARY_SHA={sha(control)}","-e",f"TAG_CH2_EXPORTER_BINARY_SHA={sha(exporter)}",
             "-e",f"GIT_CONFIG_COUNT=2","-e","GIT_CONFIG_KEY_0=safe.directory","-e","GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws",
             "-e","GIT_CONFIG_KEY_1=safe.directory","-e","GIT_CONFIG_VALUE_1=/workspace/frontier_exploration_ros2",
             "-v",f"{algorithm_repo}:/workspace/tag_ch2_ws:ro","-v",f"{frontier_repo}:/workspace/frontier_exploration_ros2:ro",
             "-v",f"{deployment}:/evidence:ro","-v",f"{slot_root}:{slot_root}","-v","/tmp/.X11-unix:/tmp/.X11-unix:rw","-v","/run/user/1000/gdm/Xauthority:/tmp/c1_xauth:ro",
             IMAGE,"bash","-lc",
             "set -eo pipefail; set +u; source /opt/ros/jazzy/setup.bash; source /evidence/deployment_ws/install/setup.bash; set -u; "
             "export PYTHONPATH=/workspace/tag_ch2_ws/scripts/c2:/workspace/tag_ch2_ws/scripts/c3:/workspace/tag_ch2_ws/scripts/c4:$PYTHONPATH; "
             'exec python3 /workspace/tag_ch2_ws/scripts/c4/c4_3_pilot_capture.py "$@"', "bash",
             "--protocol","/workspace/tag_ch2_ws/TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json",
             "--configuration","/workspace/tag_ch2_ws/TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",
             "--output",str(output),"--real","--real-execution-authorized",
             "--slot",slot,"--episode-id",registration["episode_id"],"--attempt-root",str(attempt),
             "--runner-command","python3","/workspace/tag_ch2_ws/scripts/c3/run_c4_1_c1_real_capture.py",
             "--run-id",str(run_id if run_id is not None else 3000+int(slot[-2:])),"--expected-explorer-revision",FRONTIER_SHA,
             "--explorer-executable","/evidence/deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer",
             "--control-executable","/evidence/deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_exploration_ctl",
             "--explorer-params-file","/workspace/frontier_exploration_ros2/config/params.yaml",
             "--validator","/workspace/tag_ch2_ws/scripts/verification/validate_c1_problem.py",
             "--benchmark-launch-script","/opt/benchmark_ws/launch.sh","--max-candidates","12",
             "--capture-configuration","/workspace/tag_ch2_ws/TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json"]
    subprocess.run(command,check=True,stdout=(slot_root/"container_create.txt").open("w"))
    exit_code = None
    try:
        with (slot_root/"container_id.txt").open("w") as out: out.write(container+"\n")
        completed=subprocess.run(["docker","start","-a",container],stdout=(slot_root/"container_output.log").open("w"),stderr=subprocess.STDOUT,check=False)
        exit_code=completed.returncode
        save(slot_root/"container_state.json",json.loads(subprocess.check_output(["docker","inspect",container])))
    finally:
        remove_returncode = None
        container_absent = False
        inspect_before_remove = subprocess.run(["docker", "inspect", container],
                                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                               text=True, check=False)
        subprocess.run(["docker", "exec", container, "chmod", "-R", "a+rwX", str(slot_root)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        removed_result = subprocess.run(["docker","rm","-f",container],stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, check=False)
        remove_returncode = removed_result.returncode
        inspect_after_remove = subprocess.run(["docker", "inspect", container],
                                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                              text=True, check=False)
        container_absent = inspect_after_remove.returncode != 0
    cleanup_evidence = {
        "container": container,
        "remove_returncode": remove_returncode,
        "container_absent": container_absent,
        "inspect_before_remove_returncode": inspect_before_remove.returncode if inspect_before_remove else None,
        "inspect_after_remove_returncode": inspect_after_remove.returncode,
        "remove_output": removed_result.stdout[-2000:],
    }
    save(slot_root/"container_cleanup.json", cleanup_evidence)
    removed=container_absent
    summary=slot_root/"attempt/runtime/real_execution_summary.json"
    if summary.is_file():
        actual=json.loads(summary.read_text())
    else: actual={"status":"SAFETY_BLOCKED","error":"REAL_EXECUTION_SUMMARY_MISSING"}
    try:
        qualification=qualify_attempt(attempt, cleanup_evidence, FRONTIER_SHA)
    except Exception as error:
        qualification={"schema":"tag_ch2_c4_episode_qualification_v1","status":"FAIL",
                       "checks":{"runtime_evidence":False},"evidence_scope":"POST_CLEANUP_RUNTIME_FACTS",
                       "failure_reasons":[str(error)]}
    save(attempt/"episode_qualification.json", qualification)
    records=capture.records_from_capture(registration,attempt,attempt/"capture_metadata",config,qualification) if attempt.is_dir() else []
    final_status = actual.get("status") if qualification["status"] == "PASS" else "EPISODE_QUALIFICATION_FAILED"
    result={"pilot_slot_id":slot,"episode_id":registration["episode_id"],"run_id":run_id if run_id is not None else 3000+int(slot[-2:]),"container_exit_code":exit_code,"container_removed":removed,"actual_status":final_status,"raw_actual_status":actual.get("status"),"records":records,"summary":actual,"episode_qualification":qualification,"container_cleanup":cleanup_evidence,"attempt_root":str(attempt),"formal_start_count":int(actual.get("start_requested",False))}
    save(output,result)
    return result

def orchestrate_slots(protocol, config, run_root, executor, *, continue_after_safety_failure=False,
                      slots=None, publish_final=True):
    """Run the production slot state machine with an injectable episode executor."""
    if continue_after_safety_failure:
        raise ValueError("FORMAL_CONTINUE_AFTER_SAFETY_FAILURE_FORBIDDEN")
    run_root = Path(run_root)
    run_root.mkdir(parents=True, exist_ok=True)
    all_records, attempts, results = [], [], []
    blocked = False
    plan=protocol["identity_payload"]["episode_plan"]
    if slots is not None:
        allowed=set(slots); plan=[x for x in plan if x["pilot_slot_id"] in allowed]
    for planned in plan:
        slot = planned["pilot_slot_id"]
        if blocked:
            attempts.append({"pilot_slot_id": slot, "target_candidate_count": planned["target_candidate_count"],
                             "status": "NOT_RUN", "reason": "PRIOR_SAFETY_BLOCK"})
            continue
        registration = capture.register_episode(protocol, config, slot, episode_id(slot))
        result = executor(slot, registration, run_root / slot)
        status = result.get("actual_status", result.get("status"))
        if status not in {"CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM", "NO_ELIGIBLE_CAPTURE",
                          "PRE_START_GATE_BLOCKED", "SAFETY_GATE_BLOCKED", "SAFETY_BLOCKED",
                          "CAPTURE_ABORTED", "EPISODE_QUALIFICATION_FAILED"}:
            raise ValueError("CAPTURE_STATUS_INVALID:" + str(status))
        result.setdefault("pilot_slot_id", slot)
        result.setdefault("episode_id", registration["episode_id"])
        results.append(result)
        if status not in {"SAFETY_GATE_BLOCKED", "PRE_START_GATE_BLOCKED", "SAFETY_BLOCKED",
                          "CAPTURE_ABORTED", "EPISODE_QUALIFICATION_FAILED"}:
            all_records.extend(result.get("records", []))
        attempts.append({"pilot_slot_id": slot, "target_candidate_count": planned["target_candidate_count"],
                         "episode_id": registration["episode_id"], "status": status,
                         "records": result.get("records", []), "attempt_root": result.get("attempt_root")})
        if status in {"SAFETY_GATE_BLOCKED", "PRE_START_GATE_BLOCKED", "SAFETY_BLOCKED",
                      "CAPTURE_ABORTED", "EPISODE_QUALIFICATION_FAILED"} \
                and not continue_after_safety_failure:
            blocked = True
    validated = capture.build_records(protocol, all_records)
    freeze_dir = run_root / "selection" if publish_final else None
    if publish_final:
        capture.freeze_records(validated, protocol, config, freeze_dir, attempts,
                               evidence_type="REAL_ROS_EVIDENCE")
    return {"results": results, "attempts": attempts, "records": validated,
            "freeze_dir": freeze_dir, "blocked": blocked}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--output",type=Path,required=True)
    ap.add_argument("--deployment",type=Path,required=True)
    ap.add_argument("--algorithm-repo",type=Path,default=ROOT)
    ap.add_argument("--frontier-repo",type=Path,default=Path("/home/robot/frontier_exploration_ros2"))
    ap.add_argument("--frontier-frozen-source",type=Path,default=Path("/home/robot/TAG_CH2_FRONTIER_FROZEN_SOURCE_37db975e"))
    ap.add_argument("--algorithm-sha",required=True)
    ap.add_argument("--validator",type=Path,default=ROOT/"scripts/verification/validate_c1_problem.py")
    ap.add_argument("--explorer-params",type=Path,default=Path("/home/robot/frontier_exploration_ros2/config/params.yaml"))
    ap.add_argument("--continue-after-safety-failure",action="store_true")
    ap.add_argument("--execution-mode",choices=("first-slot","resume-remaining"),required=True)
    ap.add_argument("--batch-root",type=Path)
    ap.add_argument("--review-anchor")
    a=ap.parse_args()
    protocol=selection.validate_protocol(ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json");config=capture.load_config(ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json",ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json")
    actual_algorithm_sha=subprocess.check_output(["git","-C",str(a.algorithm_repo),"rev-parse","HEAD"],text=True).strip()
    require(a.algorithm_sha==actual_algorithm_sha,"SOURCE_SHA_MISMATCH:"+actual_algorithm_sha)
    actual_image=subprocess.check_output(["docker","image","inspect",IMAGE,"--format","{{.Id}}"],text=True).strip();require(actual_image==IMAGE_ID,"IMAGE_ID_MISMATCH")
    require(a.frontier_repo.joinpath(".git").exists(),"FRONTIER_REPO_MISSING")
    require(a.frontier_frozen_source.joinpath(".git").exists(),"FRONTIER_FROZEN_SOURCE_MISSING")
    frozen_source_sha=subprocess.check_output(["git","-C",str(a.frontier_frozen_source),"rev-parse","--verify","HEAD"],text=True).strip()
    require(frozen_source_sha==FRONTIER_SHA,"FRONTIER_FROZEN_SOURCE_IDENTITY_MISMATCH")
    require(not subprocess.check_output(["git","-C",str(a.frontier_frozen_source),"status","--porcelain"],text=True).strip(),"FRONTIER_FROZEN_SOURCE_DIRTY")
    frozen_params=a.frontier_frozen_source/"config/params.yaml"
    run_root=a.batch_root if a.execution_mode=="resume-remaining" else a.output
    run_root.mkdir(parents=True,exist_ok=a.execution_mode=="resume-remaining")
    if a.execution_mode=="resume-remaining":
        manifest=validate_resume_authorization(run_root,a.review_anchor)
        require(manifest["algorithm_sha"]==a.algorithm_sha,"BATCH_ALGORITHM_SHA_MISMATCH")
        require(manifest["selection_protocol_id"]==protocol["selection_protocol_id"],"BATCH_PROTOCOL_MISMATCH")
        require(manifest["capture_configuration_id"]==config["capture_configuration_id"],"BATCH_CONFIGURATION_MISMATCH")
    else:
        batch_id=f"c4-3-c2-a-{uuid.uuid4().hex}"
        save(run_root/"pilot_batch_manifest.json",batch_manifest(batch_id,protocol,config,a.algorithm_sha,
             subprocess.check_output(["git","-C",str(a.frontier_repo),"rev-parse","HEAD"],text=True).strip(),frozen_source_sha,
             {"image_id":actual_image,"deployment_root":str(a.deployment)}))
        save(run_root/"pilot_run_manifest.json",{"schema":"tag_ch2_c4_3_c2_a_pilot_run_manifest_v2","status":"IN_PROGRESS","selection_protocol_id":protocol["selection_protocol_id"],"capture_configuration_id":config["capture_configuration_id"],"algorithm_sha":a.algorithm_sha,"frontier_sha":FRONTIER_SHA,"image_id":actual_image,"slots":[x["pilot_slot_id"] for x in protocol["identity_payload"]["episode_plan"]]})
    def execute(slot, registration, slot_root):
        try:
            run_id=json.loads((run_root/"pilot_batch_manifest.json").read_text())["run_ids"].get(slot)
            return run_episode(slot=slot, registration=registration, run_root=run_root,
                deployment=a.deployment, algorithm_repo=a.algorithm_repo, frontier_repo=a.frontier_frozen_source,
                explorer_params=frozen_params, validator=a.validator, algorithm_sha=a.algorithm_sha, launcher=None, config=config, run_id=run_id)
        except Exception as error:
            result={"pilot_slot_id":slot,"episode_id":registration["episode_id"],"actual_status":"SAFETY_BLOCKED",
                    "error":f"{type(error).__name__}: {error}","records":[]}
            save(Path(slot_root)/"slot_result.json", result)
            return result
    if a.execution_mode=="first-slot":
        state=orchestrate_slots(protocol, config, run_root, execute, slots=("PILOT-01",), publish_final=False)
        checkpoint=run_root/"checkpoints/first_slot"; checkpoint.mkdir(parents=True,exist_ok=True)
        result=state["results"][0] if state["results"] else {"status":"NOT_RUN"}
        selected_count=sum(x.get("selection_status")=="SELECTED_PRE_QUERY" for x in state["records"])
        first_status = "PAUSED_PENDING_GPT_REVIEW" if result.get("episode_qualification",{}).get("status") == "PASS" else "BLOCKED"
        source_revalidation = {"status":"NOT_RUN"}
        if first_status == "PAUSED_PENDING_GPT_REVIEW" and result.get("records") and result.get("attempt_root"):
            checkpoint_freeze = checkpoint / "source_revalidation"
            planned = [{"pilot_slot_id":"PILOT-01","target_candidate_count":2,
                        "episode_id":result.get("episode_id"),"status":result.get("actual_status"),
                        "records":result.get("records",[]),"attempt_root":result.get("attempt_root")}] + [
                {"pilot_slot_id":f"PILOT-{i:02d}","target_candidate_count":m,"status":"NOT_RUN","records":[]}
                for i,m in ((2,3),(3,4),(4,2),(5,3),(6,4),(7,2),(8,3),(9,4))]
            capture.freeze_records(state["records"], protocol, config, checkpoint_freeze, planned,
                                   evidence_type="REAL_ROS_EVIDENCE")
            source_revalidation = validate_pilot_freeze(
                checkpoint_freeze, ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json",
                ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json")
        save(checkpoint/"first_slot_evidence_summary.json",{"schema":"tag_ch2_c4_first_slot_evidence_summary_v1","pilot_batch_id":json.loads((run_root/"pilot_batch_manifest.json").read_text())["pilot_batch_id"],"pilot_slot_id":"PILOT-01","status":first_status,"episode_qualification":result.get("episode_qualification"),"selected_count":selected_count,"attempt_root":result.get("attempt_root"),"records":result.get("records",[])})
        save(checkpoint/"source_revalidation.json", source_revalidation)
        save(run_root/"batch_state.json",{"status":first_status,"completed_slots":["PILOT-01"],"pending_slots":[f"PILOT-{i:02d}" for i in range(2,10)]})
        print(json.dumps({"status":first_status,"output":str(run_root),"selected_count":selected_count},sort_keys=True)); return 0 if first_status == "PAUSED_PENDING_GPT_REVIEW" else 2
    if a.execution_mode=="resume-remaining":
        state=orchestrate_slots(protocol, config, run_root, execute, slots=tuple(f"PILOT-{i:02d}" for i in range(2,10)), publish_final=False)
        first_result=json.loads((run_root/"PILOT-01/slot_result.json").read_text())
        target_by_slot={x["pilot_slot_id"]:x["target_candidate_count"] for x in protocol["identity_payload"]["episode_plan"]}
        attempts=[{"pilot_slot_id":"PILOT-01","target_candidate_count":target_by_slot["PILOT-01"],"episode_id":first_result.get("episode_id"),"status":first_result.get("actual_status"),"records":first_result.get("records",[]),"attempt_root":first_result.get("attempt_root")}]+state["attempts"]
        all_records=first_result.get("records",[])+state["records"]
        validated=capture.build_records(protocol,all_records)
        freeze_dir=run_root/"selection"
        capture.freeze_records(validated,protocol,config,freeze_dir,attempts,evidence_type="REAL_ROS_EVIDENCE")
        state["attempts"]=attempts; state["records"]=validated; state["freeze_dir"]=freeze_dir
    else:
        state=orchestrate_slots(protocol, config, run_root, execute,
                                continue_after_safety_failure=a.continue_after_safety_failure, publish_final=True)
    attempts=state["attempts"]; results=state["results"]; validated=state["records"]; freeze_dir=state["freeze_dir"]
    independent = validate_pilot_freeze(
        freeze_dir, ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V2.json",
        ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json")
    save(run_root/"selection_independent_validation.json",{"status":independent["status"],"records":validated,**independent})
    save(run_root/"capture_attempts.json",{"schema":"tag_ch2_c4_capture_attempts_v1","evidence_type":"REAL_ROS_EVIDENCE","attempts":attempts})
    selected_count=sum(x.get("selection_status")=="SELECTED_PRE_QUERY" for x in validated)
    final_status="COMPLETED" if len(attempts)==9 and not state["blocked"] else "PARTIALLY_COMPLETED"
    save(run_root/"pilot_run_manifest.json",{"schema":"tag_ch2_c4_3_c2_a_pilot_run_manifest_v2","status":final_status,"selection_protocol_id":protocol["selection_protocol_id"],"capture_configuration_id":config["capture_configuration_id"],"algorithm_sha":a.algorithm_sha,"frontier_sha":FRONTIER_SHA,"image_id":actual_image,"slots":[x["pilot_slot_id"] for x in protocol["identity_payload"]["episode_plan"]]})
    save(run_root/"pilot_slot_summary.json",{"status":final_status,"slot_count":len(attempts),"results":results,"selected_count":selected_count})
    print(json.dumps({"status":final_status,"output":str(run_root),"selected_count":selected_count},sort_keys=True));return 0
if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as e: print(json.dumps({"status":"FAIL","error":f"{type(e).__name__}: {e}"}),file=sys.stderr);raise SystemExit(1)
