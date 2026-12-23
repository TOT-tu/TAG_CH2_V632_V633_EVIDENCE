#!/usr/bin/env python3
"""Persist the outer E2 invocation and its actual process status."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time


def save(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def _owner_from_mount(root):
    """Use the pre-existing bind-mount owner, not the container-created run dir."""
    env_uid = os.environ.get("TAG_CH2_EVIDENCE_OWNER_UID")
    env_gid = os.environ.get("TAG_CH2_EVIDENCE_OWNER_GID")
    if env_uid is not None or env_gid is not None:
        try:
            if env_uid is None or env_gid is None:
                raise ValueError("both owner uid and gid are required")
            return int(env_uid), int(env_gid), "explicit_environment"
        except ValueError:
            return None, None, "INVALID_ENVIRONMENT"
    try:
        stat = root.parent.stat()
        return stat.st_uid, stat.st_gid, "evidence_parent_stat"
    except OSError:
        return None, None, "NOT_VERIFIED"


def _export_tree_ownership(root, uid, gid):
    """Make this run's evidence readable by its authorized host collector only."""
    if uid is None or gid is None:
        return {"status": "NOT_VERIFIED", "reason": "owner identity unavailable"}
    changed = 0
    try:
        paths = [root] + sorted(root.rglob("*"), key=lambda p: len(p.parts))
        for path in paths:
            info = path.lstat()
            if path.is_symlink():
                return {"status": "FAIL", "reason": f"symlink refused: {path}"}
            if info.st_uid != uid or info.st_gid != gid:
                os.chown(path, uid, gid)
                changed += 1
            if path.is_file() and not (info.st_mode & 0o400):
                os.chmod(path, info.st_mode & 0o777 | 0o400)
        return {"status": "PASS", "uid": uid, "gid": gid, "paths_changed": changed}
    except OSError as error:
        return {"status": "FAIL", "uid": uid, "gid": gid,
                "paths_changed": changed, "error_type": type(error).__name__,
                "error": str(error)}


def _runtime_fingerprint(run_id, root, uid, gid):
    value = {
        "schema": "tag_ch2_runtime_environment_fingerprint_v1",
        "run_id": run_id,
        "ros_distro": os.environ.get("ROS_DISTRO", "NOT_VERIFIED"),
        "ros_domain_id": os.environ.get("ROS_DOMAIN_ID", "NOT_VERIFIED"),
        "ros_localhost_only": os.environ.get("ROS_LOCALHOST_ONLY", "NOT_VERIFIED"),
        "rmw_implementation_env": os.environ.get("RMW_IMPLEMENTATION", "<unset>"),
        "image_id": os.environ.get("TAG_CH2_IMAGE_ID", "NOT_VERIFIED"),
        "algorithm_runtime_sha": os.environ.get("TAG_CH2_ALGORITHM_RUNTIME_SHA", "NOT_VERIFIED"),
        "explorer_runtime_sha": os.environ.get("TAG_CH2_EXPLORER_RUNTIME_SHA", "NOT_VERIFIED"),
        "container_uid": os.getuid(),
        "container_gid": os.getgid(),
        "evidence_host_uid": uid if uid is not None else "NOT_VERIFIED",
        "evidence_host_gid": gid if gid is not None else "NOT_VERIFIED",
        "output_directory": str(root),
    }
    try:
        from rclpy.utilities import get_rmw_implementation_identifier
        value["actual_rmw_implementation"] = str(get_rmw_implementation_identifier())
        value["fingerprint_capture_status"] = "PASS"
    except Exception as error:
        value["actual_rmw_implementation"] = "NOT_VERIFIED"
        value["fingerprint_capture_status"] = "RMW_QUERY_FAILED"
        value["rmw_query_error_type"] = type(error).__name__
        value["rmw_query_error"] = str(error)
    return value


def _file_record(path):
    if path.is_dir():
        try:
            children = sorted(p for p in path.iterdir() if p.is_file())
            return {
                "status": "DIRECTORY_PRESENT_AND_READABLE",
                "file_count": len(children),
                "files": [p.name for p in children[:64]],
                "truncated_listing": len(children) > 64,
            }
        except OSError as error:
            return {"status": "INACCESSIBLE", "error_type": type(error).__name__,
                    "error": str(error)}
    if not path.is_file():
        return {"status": "NOT_PRODUCED"}
    try:
        data = path.read_bytes()
        return {"status": "PRESENT_AND_READABLE", "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data)}
    except OSError as error:
        info = path.stat()
        return {"status": "INACCESSIBLE", "bytes": info.st_size,
                "error_type": type(error).__name__, "error": str(error)}


def _critical_evidence_index(root, run_id):
    """Index final critical evidence without copying or hashing this index itself."""
    categories = {
        "runner_exit": ["outer_capture/runner_exit_status.json", "episode/runner_invocation_status.json"],
        "episode_identity": ["episode/episode_request.json", "runtime_environment_fingerprint.json"],
        "persistent_readiness": [
            "episode/persistent_lifecycle_gate_validation.json",
            "episode/environment_readiness.json",
            "episode/environment_readiness_stable.json",
            "episode/nav2_lifecycle_summary.json",
        ],
        "decision_topics": [
            "episode/prestart_topic_checks.jsonl",
            "episode/prestart_topic_decision_request_stdout.txt",
            "episode/prestart_topic_decision_request_stderr.txt",
            "episode/prestart_topic_decision_result_stdout.txt",
            "episode/prestart_topic_decision_result_stderr.txt",
        ],
        "parameter_and_start_gate": [
            "episode/prestart_parameter_readback.json",
            "episode/prestart_parameter_gate.log",
            "episode/prestart_start_gate_audit.json",
        ],
        "deployment_and_process_identity": [
            "episode/explorer_process_identity.json",
            "episode/tag_ch2_process_identity.json",
            "episode/explorer_launch_identity.json",
            "episode/tag_ch2_launch_identity.json",
            "episode/control_service_identity.json",
            "episode/metrics_collector_identity.json",
        ],
        "decision_currency_trace": [
            "episode/tag_ch2_online.log",
            "episode/frontier_explorer.log",
            "episode/decision_navigation_closure_summary.json",
            "episode/decision_currency_trace.jsonl",
            "episode/currency_trace.jsonl",
            "episode/selection_trace.jsonl",
            "episode/working_matrix_trace.jsonl",
        ],
        "raw_costmap_observer": [
            "episode/raw_costmap_pairs",
            "episode/nav_diagnostic/observer_ready.json",
            "episode/nav_diagnostic/observer_status.json",
            "episode/nav_diagnostic/observer_shutdown.json",
            "episode/nav_diagnostic/observer_performance.json",
            "episode/nav_diagnostic/observer_runtime_parameters.json",
            "episode/nav_diagnostic/observer_clock_anchors.jsonl",
            "episode/nav_diagnostic/costmap_snapshots/snapshot.jsonl",
        ],
        "planner_and_navigation": [
            "episode/metrics/episode_timeseries.csv",
            "episode/metrics/episode_boundary_events.jsonl",
            "episode/metrics/episode_boundary_associations.json",
            "episode/metrics/collector_ready.json",
            "episode/metrics/collector_status.json",
            "episode/goal_dispatch_records.jsonl",
            "episode/navigate_status.jsonl",
            "episode/navigate_feedback.jsonl",
        ],
        "stop_oracle_cleanup": [
            "episode/readiness_only_result.json",
            "episode/runtime_stop_trigger.json",
            "episode/oracle_cleanup_status.json",
            "episode/process_cleanup_summary.txt",
            "episode/cleanup_stop.log",
            "episode/metric_finalization_status.json",
        ],
    }
    files = {}
    for category, relatives in categories.items():
        for relative in relatives:
            if relative in files:
                continue
            files[relative] = {"category": category, **_file_record(root / relative)}
    return {
        "schema": "tag_ch2_critical_evidence_index_v1",
        "run_id": run_id,
        "generated_after_runner_exit_and_cleanup": True,
        "index_self_excluded": True,
        "files": files,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--evidence-root", required=True, type=Path)
    # E2's default wall-time safety limit is 1800 s. Leave enough margin for
    # E1's bounded STOP/idle confirmation and process cleanup before the outer
    # capture supervisor terminates the child.
    parser.add_argument("--timeout-s", type=float, default=1950)
    parser.add_argument("--require-runtime-fingerprint", action="store_true")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.command or args.command[0] != "--" or len(args.command) < 2:
        parser.error("provide -- followed by the E2 command")
    command = args.command[1:]
    root = args.evidence_root
    root.mkdir(parents=True, exist_ok=False)
    owner_uid, owner_gid, owner_source = _owner_from_mount(root)
    if owner_uid is not None and owner_gid is not None:
        os.environ.setdefault("TAG_CH2_EVIDENCE_OWNER_UID", str(owner_uid))
        os.environ.setdefault("TAG_CH2_EVIDENCE_OWNER_GID", str(owner_gid))
    outer = root / "outer_capture"
    outer.mkdir()
    fingerprint = _runtime_fingerprint(args.run_id, root, owner_uid, owner_gid)
    save(root / "runtime_environment_fingerprint.json", fingerprint)
    save(root / "evidence_owner_identity.json", {
        "schema": "tag_ch2_evidence_owner_identity_v1",
        "host_uid": owner_uid if owner_uid is not None else "NOT_VERIFIED",
        "host_gid": owner_gid if owner_gid is not None else "NOT_VERIFIED",
        "owner_source": owner_source,
        "container_uid": os.getuid(),
        "container_gid": os.getgid(),
    })
    if args.require_runtime_fingerprint and fingerprint["fingerprint_capture_status"] != "PASS":
        save(root / "runtime_fingerprint_gate_failure.json", {
            "status": "FAIL",
            "reason": "ACTUAL_RMW_NOT_VERIFIED",
            "fingerprint": fingerprint,
        })
        _export_tree_ownership(root, owner_uid, owner_gid)
        return 78
    stdout = outer / "runner_stdout.log"
    stderr = outer / "runner_stderr.log"
    save(outer / "invocation_manifest.json", {"run_id": args.run_id, "command": command, "timeout_s": args.timeout_s})
    started = time.time()
    status = {"schema": "tag_ch2_runner_exit_capture_v1", "run_id": args.run_id,
              "invocation_started": False, "start_wall_time": started, "end_wall_time": None,
              "outer_exit_code": None, "e2_exit_code": None, "runner_exit_code": None,
              "runner_exit_code_reason": "E1 is invoked through E2 timeout; no independent E1 status channel",
              "timeout_triggered": False, "stdout_file": str(stdout), "stderr_file": str(stderr)}
    process = None
    with stdout.open("wb") as out, stderr.open("wb") as err:
        try:
            process = subprocess.Popen(command, stdout=out, stderr=err, start_new_session=True,
                                       env=os.environ.copy())
            status["invocation_started"] = True
            try:
                status["e2_exit_code"] = process.wait(timeout=args.timeout_s)
                status["outer_exit_code"] = status["e2_exit_code"]
            except subprocess.TimeoutExpired:
                status["timeout_triggered"] = True
                os.killpg(process.pid, 15)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, 9)
                    process.wait()
                status["e2_exit_code"] = process.returncode
                status["outer_exit_code"] = 124
        except OSError as error:
            status["outer_exit_code"] = 127
            status["error"] = str(error)
        finally:
            status["end_wall_time"] = time.time()
            export_status = _export_tree_ownership(root, owner_uid, owner_gid)
            save(root / "evidence_export_status.json", export_status)
            # The status file itself was created after the first pass; export once more.
            final_export_status = _export_tree_ownership(root, owner_uid, owner_gid)
            if final_export_status["status"] != "PASS":
                export_status = final_export_status
            status["evidence_capture_status"] = export_status["status"]
            if status["evidence_capture_status"] != "PASS" and status["outer_exit_code"] == 0:
                status["outer_exit_code"] = 78
                status["evidence_capture_exit_code"] = 78
            save(outer / "runner_exit_status.json", status)
            files = {}
            for path in (stdout, stderr, root / "episode" / "runner_exit_diagnostics.jsonl",
                         root / "episode" / "runner_invocation_status.json",
                         root / "episode" / "benchmark.log", root / "episode" / "process_cleanup_summary.txt",
                         root / "episode" / "persistent_lifecycle_probe.jsonl",
                         root / "episode" / "persistent_probe_status.json",
                         root / "episode" / "persistent_probe_identity.json"):
                files[str(path.relative_to(root))] = _file_record(path)
            save(root / "evidence_manifest.json", {"run_id": args.run_id, "files": files})
            status_path = root / "episode" / "runner_invocation_status.json"
            if status_path.is_file():
                try:
                    status["runner_exit_code"] = json.loads(status_path.read_text())["runner_exit_code"]
                    status["runner_exit_code_source"] = str(status_path.relative_to(root))
                    save(outer / "runner_exit_status.json", status)
                except (OSError, ValueError, KeyError):
                    pass
            save(root / "critical_evidence_index.json", _critical_evidence_index(root, args.run_id))
            # All final manifest/status writes are complete; export once more so
            # the host collector can read every file created by this run.
            _export_tree_ownership(root, owner_uid, owner_gid)
    return status["outer_exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
