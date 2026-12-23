"""Persistent offline block scheduler. Never accepts real run identities."""
from collections import Counter
import csv
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import time

from scripts.c4.check_and_reserve_run_identity import _load, _historical_run_ids
from scripts.e2.multistart_contract import (
    identity_contract_error, make_plan_key, resolve_scene_start, verify_episode_identity)
from scripts.e2.run_60_slot_batch import PLAN, ROOT, audit

EXPLORER = Path("/home/robot/frontier_exploration_ros2")
FAULTS = ("algorithm", "not_started", "uncertain", "timeout", "action", "oracle",
          "cleanup", "metrics", "exit")


def write_once(path, data):
    with path.open("x") as stream:
        json.dump(data, stream, sort_keys=True, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(path):
    if path.is_symlink():
        raise ValueError("UNSAFE_PATH")
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot():
    rows = audit(PLAN)
    if any(r["identity"] != "UNSET" for r in rows):
        raise ValueError("REHEARSAL_REQUIRES_EMPTY_TEMPLATE")
    with PLAN.open(encoding="utf-8-sig") as stream:
        for row, raw in zip(rows, csv.DictReader(stream)):
            start = resolve_scene_start(ROOT, raw["scene"], row["start"])
            seed = 6900 + row["block"]
            key = make_plan_key(start, raw["algorithm_id"], int(raw["repetition"]), seed)
            row.update(scene=raw["scene"], name=raw["start_name"], algorithm=raw["algorithm_id"],
                       repetition=int(raw["repetition"]), seed=seed, plan_key=key,
                       run_id=9631000+row["slot"])
    if len({r["plan_key"] for r in rows}) != 60:
        raise ValueError("DUPLICATE_KEY")
    def head(repo):
        return subprocess.check_output(["git","rev-parse","HEAD"],cwd=repo,text=True).strip()
    return dict(scope="OFFLINE_REHEARSAL_ONLY", plan=sha(PLAN), algorithm=head(ROOT),
                explorer=head(EXPLORER), rows=rows,
                sources={str(p.relative_to(ROOT)): sha(p) for p in (
                    Path(__file__).resolve(), ROOT/"scripts/e2/run_60_slot_batch.py",
                    ROOT/"scripts/e2/run_ch2_formal_bookstore.sh",
                    ROOT/"scripts/e2/multistart_contract.py", ROOT/"scripts/c4/check_and_reserve_run_identity.py")})


def registrations(root):
    historical = _historical_run_ids()
    rows = _load(root/"registry.json")["reservations"]
    if len({r["run_id"] for r in rows}) != len(rows):
        raise ValueError("DUPLICATE_REGISTRATION")
    result = []
    for entry in rows:
        if entry["status"] == "HISTORICAL" and str(entry["run_id"]) in historical:
            continue
        if entry["status"] != "RESERVED":
            raise ValueError("UNKNOWN_REGISTRATION")
        result.append(entry)
    return result


def preflight(root, folder, row):
    cmd = ["bash","scripts/e2/run_ch2_formal_bookstore.sh","--offline-preflight",
           "--algorithm",row["cli"],"--scene",row["scene"],"--start",row["start"],
           "--repetition",str(row["repetition"]),"--seed",str(row["seed"]),
           "--run-id",str(row["run_id"]),"--plan-key",row["plan_key"],
           "--identity-registry",str(root/"registry.json"),"--evidence",str(folder/"ev")]
    with (folder/"wrapper.log").open("xb") as log:
        return subprocess.run(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,
                              timeout=90,check=False).returncode


def simulate(folder, fault):
    # External boundary observations only. No ROS calls or metric admission.
    events = ["START_REQUEST","START_ACK","ACTION_SENT","ACTION_SUCCEEDED",
              "STOP_ACK","IDLE","ORACLE_IDLE","COLLECTOR_CLOSED","RETURNED"]
    if fault == "not_started":
        events = ["PRESTART_REJECTED"]
    elif fault == "uncertain":
        events = ["START_REQUEST"]
    elif fault == "algorithm":
        events[-1] = "FRONTIERS_UNREACHABLE"
    elif fault in ("action","oracle"):
        events.remove("ACTION_SUCCEEDED" if fault == "action" else "ORACLE_IDLE")
    elif fault == "timeout":
        write_once(folder/"ev.blocked", {"reason":"TIMEOUT"})
        events = events[:3]
    write_once(folder/"events.json",events)
    cid = "a"*64
    write_once(folder/"ev.attach.json",dict(container_id=cid,
               reason="TIMEOUT" if fault=="timeout" else "RETURNED"))
    with (folder/"ev.cleanup.txt").open("x") as stream:
        stream.write(f"run_exit=0 remove_exit={int(fault=='cleanup')} absent_exit=1\n"
                     f"id={cid} phase=finished inspect_exit=0 absent_verified=true\n")
    (folder/"ev.after_remove.txt").touch(exist_ok=False)
    if fault != "metrics":
        write_once(folder/"measurements.json",dict(elapsed_ms=1234, distance_mm=2000))
    write_once(folder/"exit.json",dict(code=17 if fault=="exit" else 0, end_ns=time.time_ns()))


def classify(folder):
    events = read(folder/"events.json")
    started = ("ACK" if "START_ACK" in events else
               "NOT_SENT" if events == ["PRESTART_REJECTED"] else "UNKNOWN")
    result = dict(start=started, outcome="HOLD", reason=None)
    attach = read(folder/"ev.attach.json")
    cleanup = re.fullmatch(
        r"run_exit=0 remove_exit=0 absent_exit=1\nid=([a-f0-9]{64}) "
        r"phase=finished inspect_exit=0 absent_verified=true\n",
        (folder/"ev.cleanup.txt").read_text())
    if (folder/"ev.blocked").exists():
        result["reason"] = "WRAPPER_BLOCKED"
    elif (not cleanup or attach["reason"] != "RETURNED" or attach["container_id"] != cleanup[1]
          or cleanup[1] in (folder/"ev.after_remove.txt").read_text()):
        result["reason"] = "CLEANUP_UNCONFIRMED"
    elif read(folder/"exit.json")["code"] != 0:
        result["reason"] = "RUNNER_FAILURE"
    elif started != "ACK":
        result["reason"] = "NOT_STARTED" if started=="NOT_SENT" else "DELIVERY_UNKNOWN"
    elif "ACTION_SUCCEEDED" not in events:
        result["reason"] = "ACTION_UNKNOWN"
    elif "ORACLE_IDLE" not in events:
        result["reason"] = "ORACLE_UNKNOWN"
    elif events[:-1] != ["START_REQUEST","START_ACK","ACTION_SENT","ACTION_SUCCEEDED",
                         "STOP_ACK","IDLE","ORACLE_IDLE","COLLECTOR_CLOSED"]:
        result["reason"] = "INCOMPLETE_CLOSURE"
    elif events[-1] == "FRONTIERS_UNREACHABLE":
        result.update(outcome="ALGORITHM_FAILURE",reason=events[-1])
    elif events[-1] != "RETURNED" or not (folder/"measurements.json").is_file():
        result["reason"] = "METRICS_MISSING"
    else:
        m = read(folder/"measurements.json")
        if not all(type(m.get(k)) is int and m[k]>=0 for k in ("elapsed_ms","distance_mm")):
            result["reason"] = "INVALID_METRICS"
        else:
            result["outcome"] = "SUCCESS"
    return result


def verify(folder, row, entry, plan):
    identity = read(folder/"ev.identity_manifest.json")
    gate = read(folder/"ev.static_gate.json")
    receipt = read(folder/"ev/offline_preflight_result.json")
    if (not verify_episode_identity(identity) or identity_contract_error(identity)
            or identity["plan_key"] != row["plan_key"] or identity["run_id"] != row["run_id"]
            or identity["evidence_path"] != str(folder/"ev")
            or dict(entry=entry,status="RESERVED") != read(folder/"ev.identity.json") or entry["status"] != "RESERVED"
            or entry["identity_sha256"] != identity["identity_sha256"]
            or entry["run_id"] != row["run_id"] or entry["plan_key"] != row["plan_key"]
            or entry["output"] != str(folder/"ev") or entry["episode_id"] != identity["episode_id"]
            or gate["status"] != "PASS_STATIC" or gate["plan_key"] != row["plan_key"]
            or gate["source_sha"] != plan["algorithm"] or gate["explorer_sha"] != plan["explorer"]
            or receipt["algorithm_source_sha"] != plan["algorithm"]
            or receipt["explorer_source_sha"] != plan["explorer"]
            or receipt["status"] != "STATIC_ONLY" or receipt["algorithm_id"] != row["algorithm"]
            or receipt["gazebo_started"] is not False or receipt["explorer_start_sent"] is not False
            or receipt["compute_path_to_pose_submissions"] or receipt["navigate_to_pose_submissions"]):
        raise ValueError("PREFLIGHT_BINDING_MISMATCH")


def digest(folder):
    records = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError("UNSAFE_PATH")
        if path.is_file() and path != folder/"seal.json":
            records[str(path.relative_to(folder))] = sha(path)
    return records


def dispatch(root, operation, limit=5, fault=None, review=None):
    root = root.resolve()
    if operation=="init":
        root.mkdir(mode=0o700)
    with (root/".lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        plan = snapshot()
        if operation=="init":
            write_once(root/"plan.json",plan)
            write_once(root/"registry.json",dict(schema="tag_ch2_run_identity_registry_v1",reservations=[]))
        if read(root/"plan.json") != plan:
            raise ValueError("PLAN_OR_SOURCE_CHANGED")
        if operation not in ("init","advance","status","review","reconcile") or not 1<=limit<=5:
            raise ValueError("INVALID_OPERATION")
        if fault is not None and (operation!="advance" or fault not in FAULTS):
            raise ValueError("INVALID_FAULT")
        if not (root/"registry.json").is_file() or (root/"registry.json").is_symlink():
            raise ValueError("MISSING_REGISTRY")
        entries = registrations(root)
        closed = []
        def report(state, reason=None, active=None):
            return dict(scope=plan["scope"],formal_runs=0,state=state,reason=reason,
                        sealed=len(closed),simulated_starts=sum(r["start"]=="ACK" for r in closed)
                        +int(active=="ACK"), active_start=active,
                        outcomes=dict(Counter(r["outcome"] for r in closed)),
                        next_slot=len(closed)+1 if state=="READY" else None)
        slots = sorted(p.name for p in root.glob("slot-*"))
        if len(slots)>60 or slots != [f"slot-{i+1:02d}" for i in range(len(slots))]:
            raise ValueError("SLOT_GAP")
        if len(entries)>len(slots):
            raise ValueError("ORPHAN_REGISTRATION")
        for i,row in enumerate(plan["rows"]):
            folder = root/f"slot-{i+1:02d}"
            if i>=len(slots):
                break
            if folder.is_symlink() or read(folder/"claim.json")["row"]!=row:
                raise ValueError("CLAIM_CONFLICT")
            if not (folder/"seal.json").exists():
                if i!=len(slots)-1:
                    raise ValueError("UNSEALED_GAP")
                if (operation!="reconcile" or i>=len(entries) or
                        not (folder/"exit.json").is_file()):
                    return report("HOLD","INTERRUPTED_NO_RELAUNCH","UNKNOWN")
                verify(folder,row,entries[i],plan)
                write_once(folder/"seal.json",dict(files=digest(folder),result=classify(folder)))
                operation="status"
            if i>=len(entries):
                raise ValueError("MISSING_REGISTRATION")
            verify(folder,row,entries[i],plan)
            seal = read(folder/"seal.json")
            if seal != dict(files=digest(folder),result=classify(folder)):
                raise ValueError("EVIDENCE_CHANGED")
            result = seal["result"]
            if result["outcome"]=="HOLD":
                if i+1 != len(slots):
                    raise ValueError("ADVANCE_AFTER_HOLD")
                return report("HOLD",result["reason"],result["start"])
            closed.append(result)
            if (i+1)%5==0:
                path = root/f"review-{i+1:02d}.json"
                summary = [sha(root/f"slot-{n:02d}"/"seal.json") for n in range(i-3,i+2)]
                if not path.exists():
                    if len(slots)!=i+1:
                        raise ValueError("UNREVIEWED_BLOCK")
                    if operation=="review" and review==i+1:
                        write_once(path,summary)
                        operation="status"
                    else:
                        return report("REVIEW",f"CHECK_THROUGH_{i+1}")
                if read(path)!=summary:
                    raise ValueError("REVIEW_CHANGED")
        if operation=="reconcile":
            raise ValueError("NO_PENDING_RECOVERY")
        if operation=="review":
            raise ValueError("NO_PENDING_REVIEW")
        if len(closed)==60:
            return report("FINISHED")
        if operation!="advance":
            return report("READY")
        for _ in range(min(limit,5-len(closed)%5)):
            if snapshot() != plan:
                raise ValueError("PLAN_OR_SOURCE_CHANGED")
            row=plan["rows"][len(closed)]
            folder=root/f"slot-{row['slot']:02d}"
            folder.mkdir()
            write_once(folder/"claim.json",dict(row=row,claim_ns=time.time_ns()))
            try:
                rc = preflight(root,folder,row)
            except subprocess.TimeoutExpired:
                write_once(folder/"ev.blocked",dict(reason="PREFLIGHT_TIMEOUT"))
                return report("HOLD","PREFLIGHT_TIMEOUT","UNKNOWN")
            if rc!=0:
                return report("HOLD","PREFLIGHT_FAILED","UNKNOWN")
            entries=registrations(root)
            if len(entries)!=row["slot"]:
                raise ValueError("REGISTRY_CONFLICT")
            verify(folder,row,entries[-1],plan)
            simulate(folder,fault)
            result=classify(folder)
            write_once(folder/"seal.json",dict(files=digest(folder),result=result))
            if result["outcome"]=="HOLD":
                return report("HOLD",result["reason"],result["start"])
            closed.append(result)
            if result["outcome"]=="ALGORITHM_FAILURE":
                break
        if len(closed)%5==0:
            return report("REVIEW",f"CHECK_THROUGH_{len(closed)}")
        return report("READY")
