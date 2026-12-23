#!/usr/bin/env python3
"""Experiment 1 production-path runner with an offline-only task gate.

This runner owns the wiring to the existing C1 capture program.  In this task
the final real-execution gate remains closed, so normal execution can only
perform preflight or emit the exact delegated command.  No ROS import or
process start occurs in either offline mode.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiment1_capture_chain import (  # noqa: E402
    BATCH_CONFIG_PATH, load_config, offline_preflight, scene_preflight,
)
from experiment1_c1_adapter import AdapterError, adapt_real_c1_problem  # noqa: E402
from experiment1_deployment_identity import validate_deployment_identity  # noqa: E402
from experiment1_problem_selector import select_problems  # noqa: E402
from s1_staged_capture import (  # noqa: E402
    S1_CONFIGURATION_FAMILY,
    event_stage,
    select_staged_problems,
    stage_boundaries,
    validate_s1_config,
)


C1_RUNNER = ROOT / "scripts/c3/run_c4_1_c1_real_capture.py"
RUN_IDENTITY_HELPER = ROOT / "scripts/c4/check_and_reserve_run_identity.py"
VALIDATOR = ROOT / "scripts/verification/validate_c1_problem.py"
EXPORTER_LAUNCH = ROOT / "src/tag_ch2_ros_adapter/launch/tag_ch2_fixed_problem_exporter.launch.py"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _resolve_existing(path: str | Path, field: str) -> Path:
    value = Path(path).expanduser().resolve()
    if not value.is_file():
        raise ValueError(f"{field}_NOT_FOUND:{value}")
    return value


def production_entrypoint_review(config: dict[str, Any]) -> dict[str, Any]:
    entrypoints = config["production_entrypoints"]
    checks: dict[str, Any] = {}
    for name, relative in entrypoints.items():
        path = ROOT / relative
        checks[name] = {"path": str(path), "exists": path.is_file(),
                        "git_tracked": False,
                        "sha256": sha256_file(path) if path.is_file() else None}
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", relative],
                                 cwd=ROOT, capture_output=True, text=True, check=False)
        checks[name]["git_tracked"] = tracked.returncode == 0
    return {"status": "PASS" if all(x["exists"] and x["git_tracked"] for x in checks.values()) else "FAIL",
            "checks": checks}


def runtime_identity_preflight(args: argparse.Namespace, config: dict[str, Any]) -> dict[str, Any]:
    """Check the identity inputs needed before the delegated C1 runner starts."""
    required = {
        "c1_runner": C1_RUNNER,
        "run_identity_helper": RUN_IDENTITY_HELPER,
        "validator": VALIDATOR,
        "exporter_launch": EXPORTER_LAUNCH,
    }
    for name, path in required.items():
        if not path.is_file():
            raise ValueError(f"{name}_NOT_FOUND:{path}")
    checks: dict[str, Any] = {
        "configuration_id": config["configuration_id"],
        "algorithm_source_revision": config["algorithm_source_revision"],
        "explorer_source_revision": config["explorer_source_revision"],
        "c1_runner_source_sha256": sha256_file(C1_RUNNER),
        "c1_loader_source_sha256": sha256_file(VALIDATOR),
        "c1_exporter_launch_sha256": sha256_file(EXPORTER_LAUNCH),
        "production_entrypoints": production_entrypoint_review(config),
        "required_runtime_inputs": {},
    }
    names = ("explorer_executable", "control_executable", "exporter_binary",
             "explorer_params_file", "benchmark_launch_script", "world_file")
    all_inputs = True
    for name in names:
        value = getattr(args, name)
        if value is None:
            checks["required_runtime_inputs"][name] = {"status": "NOT_PROVIDED"}
            all_inputs = False
        else:
            path = Path(value).expanduser().resolve()
            item = {"path": str(path), "exists": path.is_file(),
                    "sha256": sha256_file(path) if path.is_file() else None}
            checks["required_runtime_inputs"][name] = item
            all_inputs = all_inputs and item["exists"]
    checks["deployment_validation"] = validate_deployment_identity(args, config)
    checks["overall_configuration_match"] = checks["deployment_validation"]["overall_configuration_match"]
    # Compatibility adapter for the old C1 runner.  These are copied from
    # the independently computed result; no PASS field is synthesized here.
    checks["checks"] = checks["deployment_validation"]["checks"]
    checks["explorer_parameter_validation"] = checks["deployment_validation"]["explorer_parameter_validation"]
    checks["failure_reasons"] = checks["deployment_validation"]["failure_reasons"]
    checks["run_identity"] = {
        "run_id": args.run_id,
        "episode_id": args.episode_id,
        "registry": str(Path(args.run_identity_registry).resolve()),
        "helper": str(RUN_IDENTITY_HELPER),
    }
    checks["status"] = ("PASS" if all_inputs and
                         checks["deployment_validation"]["status"] == "PASS" else
                         checks["deployment_validation"]["status"])
    return checks


def build_delegated_c1_command(args: argparse.Namespace, identity_path: Path,
                               attempt_root: Path) -> list[str]:
    configured_path = getattr(args, "config", None)
    config_path = Path(configured_path or BATCH_CONFIG_PATH)
    config = load_config(config_path)
    s1_mode = config.get("configuration_family") == S1_CONFIGURATION_FAMILY
    command = [sys.executable, str(C1_RUNNER),
               "--experiment1-mode",
               "--attempt-root", str(attempt_root),
               "--run-id", str(args.run_id),
               "--episode-id", args.episode_id,
               "--scene", getattr(args, "scene", "bookstore"),
               "--explorer-executable", str(_resolve_existing(args.explorer_executable, "explorer_executable")),
               "--control-executable", str(_resolve_existing(args.control_executable, "control_executable")),
               "--explorer-params-file", str(_resolve_existing(args.explorer_params_file, "explorer_params_file")),
               "--validator", str(VALIDATOR),
               "--benchmark-launch-script", str(_resolve_existing(args.benchmark_launch_script, "benchmark_launch_script")),
               "--capture-duration-s", str(config["capture_limits"]["capture_duration_limit_s"]),
               "--max-navigate-goals", str(config["capture_limits"]["max_navigate_goals"]),
               "--max-exported-problems", str(config["capture_limits"]["max_exported_problems"]),
               "--max-candidates", str(config["planning"]["max_candidates"]),
               "--configured-planning-horizon", str(config["planning"]["configured_planning_horizon"]),
               "--capture-configuration", str(config_path.resolve()),
               "--capture-configuration-id", config["configuration_id"],
               "--experiment1-runtime-identity", str(identity_path),
               "--expected-explorer-revision", config["explorer_source_revision"],
               "--selection-protocol-id", config["selection"]["selection_policy"]]
    if s1_mode:
        command.append("--s1-staged-mode")
        if config.get("readiness_only_baseline") is True:
            command.append("--prestart-recovery-only")
    else:
        command.append("--engineering-verification")
    if getattr(args, "scene", "bookstore") == "bookstore":
        command.extend(["--readiness-timeout-s", "180"])
    return command


def reserve_run_identity(args: argparse.Namespace, reservation_output: Path) -> None:
    registry = Path(args.run_identity_registry).expanduser().resolve()
    command = [sys.executable, str(RUN_IDENTITY_HELPER), "--run-id", str(args.run_id),
               "--episode-id", args.episode_id, "--output", str(reservation_output),
               "--registry", str(registry)]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise RuntimeError(f"RUN_IDENTITY_RESERVATION_FAILED:{completed.stdout}{completed.stderr}")


def execute_real_capture(args: argparse.Namespace, config: dict[str, Any],
                         command_runner=subprocess.run) -> dict[str, Any]:
    """Execute the delegated production C1 path after all runtime gates pass.

    The current task never calls this function: ``main`` keeps the task-level
    real-execution gate closed.  Keeping the complete path here makes the
    future authorized invocation explicit and prevents a later caller from
    bypassing identity reservation or strict post-capture reload.
    """
    if not args.real_execution_authorized:
        raise RuntimeError("REAL_EXECUTION_FLAG_REQUIRED")
    if config.get("real_execution", {}).get("enabled_in_this_task") is not True:
        raise RuntimeError("REAL_EXECUTION_DISABLED_BY_CONFIGURATION")
    if args.attempt_root is None:
        raise RuntimeError("REAL_EXECUTION_REQUIRES_ATTEMPT_ROOT")
    attempt_root = Path(args.attempt_root).resolve()
    if attempt_root.exists():
        raise RuntimeError("ATTEMPT_ROOT_ALREADY_EXISTS")
    identity = runtime_identity_preflight(args, config)
    if identity["status"] != "PASS":
        raise RuntimeError("RUNTIME_IDENTITY_NOT_VERIFIED")
    reservation_root = (Path(args.reservation_root).resolve() if args.reservation_root else
                        attempt_root.parent / ".experiment1_identity_reservations" /
                        f"{args.run_id}_{args.episode_id}")
    if reservation_root.exists():
        raise RuntimeError("IDENTITY_RESERVATION_ROOT_ALREADY_EXISTS")
    reserve_run_identity(args, reservation_root)
    reservation_root.mkdir(parents=True, exist_ok=False)
    identity_path = reservation_root / "experiment1_runtime_identity.json"
    identity_path.write_text(json.dumps(identity, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    command = build_delegated_c1_command(args, identity_path, attempt_root)
    completed = command_runner(command, cwd=ROOT, text=True, check=False)
    counts = execution_counts_from_evidence(attempt_root)
    if completed.returncode != 0:
        return {"status": "C1_RUNNER_FAILED", "returncode": completed.returncode,
                "command": command, **counts, "compute_path_submissions": 0}
    if config.get("readiness_only_baseline") is True:
        start_id = config["scenes"][args.scene]["start_id"]
        return {"status": "BOOKSTORE_S0_BASELINE_READINESS_PASS" if start_id == "BOOKSTORE_S0"
                else "BOOKSTORE_S1_BASELINE_READINESS_PASS" if start_id == "BOOKSTORE_S1"
                else "BOOKSTORE_S1_R1_BASELINE_READINESS_PASS" if start_id == "BOOKSTORE_S1_R1"
                else "BOOKSTORE_HISTORICAL_S1_READINESS_PASS", "command": command,
                **counts, "compute_path_submissions": 0,
                "formal_explorer_start": False, "formal_episode": False}
    finalized = (finalize_staged_capture(attempt_root, args.scene, config)
                 if config.get("configuration_family") == S1_CONFIGURATION_FAMILY
                 else finalize_capture(attempt_root, args.scene, config))
    return {"status": finalized["status"], "command": command,
            "records": finalized.get("strict_loader_records", len(finalized.get("records", []))),
            "selected_records": finalized.get("selected_records", finalized.get("selected_count", 0)),
            **counts, "compute_path_submissions": 0}


def _load_decision_events(attempt_root: Path) -> list[dict[str, Any]]:
    root = Path(attempt_root)
    # The C1 exporter is the sampling authority.  The runtime JSON is only a
    # pre-shutdown convenience copy and must not silently override it.
    jsonl = root / "c1_export/decision_event_index.jsonl"
    if jsonl.is_file():
        return [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()
                if line.strip()]
    path = root / "c1_export/decision_event_index.json"
    if path.is_file():
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, list) else []
    path = root / "runtime/decision_event_index.json"
    if path.is_file():
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, list) else []
    return []


def _load_authoritative_pool_manifest(attempt_root: Path,
                                      decision_events: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read and semantically verify the post-export C1 pool manifest.

    ``runtime/snapshot_pool_manifest.json`` can be a pre-shutdown placeholder;
    only the exporter manifest is authoritative for V2 selection and reporting.
    """
    path = Path(attempt_root) / "c1_export/snapshot_pool_manifest.json"
    if not path.is_file():
        raise ValueError("SNAPSHOT_POOL_MANIFEST_NOT_VERIFIED")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("SNAPSHOT_POOL_MANIFEST_INVALID")
    event_count = len(decision_events)
    retained = manifest.get("retained_event_indices")
    if (manifest.get("event_count") != event_count or not isinstance(retained, list)
            or len(retained) != len(set(retained))
            or any(type(i) is not int or not 1 <= i <= event_count for i in retained)):
        raise ValueError("SNAPSHOT_POOL_MANIFEST_EVENT_BINDING_INVALID")
    if manifest.get("retained_count", len(retained)) != len(retained):
        raise ValueError("SNAPSHOT_POOL_MANIFEST_COUNT_INVALID")
    return manifest, {
        "status": "PASS",
        "source": str(path),
        "sha256": sha256_file(path),
        "event_count": event_count,
        "retained_event_indices": sorted(retained),
        "retained_count": len(retained),
    }


def finalize_staged_capture(attempt_root: Path, scene: str,
                           config: dict[str, Any], output_directory: Path | None = None) -> dict[str, Any]:
    """Reload retained C1 snapshots and select Early/Middle/Late records."""
    validate_s1_config(config)
    events = attempt_root / "c1_export" / "capture_events.jsonl"
    runtime_config = attempt_root / "runtime" / "capture_configuration.json"
    decision_events = _load_decision_events(attempt_root)
    event_count = len(decision_events)
    records: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    if events.is_file() and runtime_config.is_file():
        for line_number, line in enumerate(events.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("export_status") != "C1_FIXED_PROBLEM_CAPTURED":
                continue
            problem = _problem_path(attempt_root, event.get("directory", ""))
            try:
                record = adapt_real_c1_problem(problem, events, runtime_config, scene, config)
                key = (str(record.get("candidate_session_id")),
                       str(record.get("candidate_batch_id")))
                matching = next((item for item in decision_events
                                 if (str(item.get("candidate_session_id")),
                                     str(item.get("candidate_batch_id"))) == key), None)
                if matching is None:
                    raise AdapterError("DECISION_EVENT_BINDING_NOT_FOUND")
                record["decision_event_index"] = matching["decision_event_index"]
                record["strict_loader_status"] = "PASS"
                record["capture_event_line"] = line_number
                records.append(record)
            except (AdapterError, OSError, ValueError, json.JSONDecodeError) as error:
                failures.append({"line": line_number, "problem": str(problem), "status": "FAIL",
                                 "reason": str(error)})
    selected = select_staged_problems(
        records, event_count,
        per_stage_limit=config["stage_definition"]["per_stage_limit"],
        min_candidate_count=config["selection"]["min_candidate_count"],
        max_candidate_count=config["selection"]["max_candidate_count"],
    ) if event_count else []
    selection_result: dict[str, Any] | None = None
    pool_manifest: dict[str, Any] | None = None
    pool_verification: dict[str, Any] = {"status": "NOT_APPLICABLE"}
    if config.get("configuration_version") in {"V2", "V3"}:
        from s1_staged_capture import select_staged_v2
        try:
            pool_manifest, pool_verification = _load_authoritative_pool_manifest(
                attempt_root, decision_events)
            selection_result = select_staged_v2(
                records, decision_events, pool_manifest["retained_event_indices"])
            selected = selection_result["records"]
        except (OSError, ValueError, json.JSONDecodeError) as error:
            # Missing or mismatched production evidence is a failed admission,
            # not an exception that can be mistaken for a successful run.
            pool_manifest = None
            pool_verification = {"status": "FAIL", "reason": str(error)}
            selection_result = {
                "nonempty_event_count": sum(
                    1 for item in decision_events
                    if item.get("candidate_count", item.get("candidate_count_M", 0)) >= 1),
                "stage_boundaries": stage_boundaries(sum(
                    1 for item in decision_events
                    if item.get("candidate_count", item.get("candidate_count_M", 0)) >= 1)),
            }
            selected = []
    output = output_directory or attempt_root / "experiment1_s1_adapter"
    if output.exists():
        raise FileExistsError("S1_ADAPTER_OUTPUT_ALREADY_EXISTS")
    output.mkdir(parents=True, exist_ok=False)
    (output / "real_c1_records.json").write_text(
        json.dumps(records, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "selection_manifest.json").write_text(
        json.dumps(selected, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary_path = attempt_root / "runtime/real_execution_summary.json"
    cleanup_path = attempt_root / "runtime/process_cleanup.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    cleanup = json.loads(cleanup_path.read_text(encoding="utf-8")) if cleanup_path.is_file() else []
    cleanup_ok = _credible_process_cleanup(cleanup)
    readiness_ok = False
    try:
        readiness_ok = json.loads(
            (attempt_root / "runtime/environment_ready.json").read_text(encoding="utf-8")
        ).get("status") == "PASS"
    except (OSError, json.JSONDecodeError):
        pass
    stop_ok = summary.get("stop_status") == "PASS"
    actions_ok = isinstance(summary.get("active_nonterminal_goals_after_stop"), dict) and not summary["active_nonterminal_goals_after_stop"]
    from s1_return_contract import terminal_contract
    terminal = terminal_contract(summary, cleanup_ok, (attempt_root / "runtime/explorer.log").read_text()
                                 if (attempt_root / "runtime/explorer.log").is_file() else "")
    full_ok = terminal["status"] == "FULL_EXPLORATION_RETURN_COMPLETED"
    config_ok = _runtime_configuration_matches_s1(attempt_root, config, scene)
    engineering = bool(cleanup_ok and readiness_ok and stop_ok and actions_ok and config_ok
                       and pool_verification.get("status") in {"PASS", "NOT_APPLICABLE"})
    selected_count = sum(item.get("selection_status") == "SELECTED" for item in selected)
    stages = {stage: sum(item.get("selection_status") == "SELECTED" and item.get("stage") == stage
                         for item in selected) for stage in ("Early", "Middle", "Late")}
    if engineering and full_ok:
        status = "S1_FULL_EXPLORATION_ENGINEERING_PASS"
    elif engineering:
        status = "PARTIAL_S1_PILOT"
    else:
        status = "INCOMPLETE_S1_PILOT"
    return {
        "status": status,
        "engineering_success": engineering,
        "full_exploration_success": full_ok,
        "terminal_contract": terminal,
        "records": records,
        "selected": selected,
        "strict_loader_failures": failures,
        "decision_event_count": event_count,
        "total_candidate_event_count": event_count,
        "nonempty_candidate_event_count": (selection_result or {}).get("nonempty_event_count", sum(
            1 for item in decision_events if item.get("candidate_count", item.get("candidate_count_M", 0)) >= 1)),
        "eligible_candidate_event_count": sum(
            1 for item in decision_events if item.get("candidate_count", item.get("candidate_count_M", 0)) >= 2),
        "successful_c1_snapshot_count": len(records),
        "strict_loader_pass_count": sum(item.get("strict_loader_status") == "PASS" for item in records),
        "stage_boundaries": (selection_result or {}).get("stage_boundaries", stage_boundaries(event_count)),
        "selected_count": selected_count,
        "selected_by_stage": stages,
        "stage_shortage": [stage for stage, count in stages.items() if count < 2],
        "snapshot_pool_manifest": pool_manifest if pool_manifest is not None else
            _read_json_if_present(attempt_root / "runtime/snapshot_pool_manifest.json"),
        "snapshot_pool_manifest_verification": pool_verification,
        "snapshot_pool_manifest_sha256": pool_verification.get("sha256"),
        "c2c3_formal_queries": 0,
        "compute_path_submissions": 0,
        "cleanup_success": cleanup_ok,
        "stop_success": stop_ok,
        "navigation_terminality_success": actions_ok,
        "readiness_success": readiness_ok,
        "runtime_configuration_success": config_ok,
    }


def _read_json_if_present(path: Path) -> dict[str, Any] | list[Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _runtime_configuration_matches_s1(attempt_root: Path, config: dict[str, Any], scene: str) -> bool:
    observed = _read_json_if_present(Path(attempt_root) / "runtime/capture_configuration.json")
    if not isinstance(observed, dict):
        return False
    entry = config["scenes"].get(scene, {})
    return all([
        observed.get("s1_staged_mode") is True,
        observed.get("capture_sampling_mode") == "FULL_EXPLORATION_STAGED_C1",
        observed.get("planning_horizon") == 8,
        observed.get("max_candidates") == 12,
        observed.get("max_navigate_goals") == 30,
        observed.get("max_exported_problems") == 24,
        observed.get("capture_configuration_id") == config["configuration_id"],
        observed.get("requested_scene") == scene,
        observed.get("runtime_scene") == scene,
        observed.get("start_id") == entry.get("start_id"),
        observed.get("start_pose") == entry.get("start_pose"),
        observed.get("benchmark_launch_sha256") == entry.get("benchmark_launch_sha256"),
    ])


def execution_counts_from_evidence(attempt_root: Path) -> dict[str, Any]:
    """Never infer a Start from calling the child process."""
    summary_path = Path(attempt_root) / "runtime/real_execution_summary.json"
    if not Path(attempt_root).exists():
        return {"gazebo_starts": 0, "explorer_starts": 0,
                "navigate_to_pose_submissions": 0, "counter_evidence": "CHILD_DID_NOT_CREATE_ATTEMPT_ROOT"}
    if not summary_path.is_file():
        return {"gazebo_starts": "NOT_VERIFIED", "explorer_starts": "NOT_VERIFIED",
                "navigate_to_pose_submissions": "NOT_VERIFIED", "counter_evidence": "EXECUTION_SUMMARY_MISSING"}
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"gazebo_starts": "NOT_VERIFIED", "explorer_starts": "NOT_VERIFIED",
                "navigate_to_pose_submissions": "NOT_VERIFIED", "counter_evidence": "EXECUTION_SUMMARY_INVALID"}
    cleanup_path = Path(attempt_root) / "runtime/process_cleanup.json"
    try:
        cleanup = json.loads(cleanup_path.read_text(encoding="utf-8")) if cleanup_path.is_file() else None
    except (OSError, json.JSONDecodeError):
        cleanup = None
    if not isinstance(cleanup, list):
        return {"gazebo_starts": "NOT_VERIFIED", "explorer_starts": "NOT_VERIFIED",
                "navigate_to_pose_submissions": "NOT_VERIFIED", "counter_evidence": "PROCESS_CLEANUP_MISSING"}
    process_names = {item.get("name") for item in cleanup if isinstance(item, dict)}
    dispatch = summary.get("navigate_to_pose_dispatch_counts", {})
    return {"gazebo_starts": 1 if "benchmark" in process_names else 0,
            "explorer_starts": 1 if "explorer" in process_names else 0,
            "navigate_to_pose_submissions": summary.get("navigate_to_pose_unique_server_goals",
                                                        dispatch.get("dispatch_requests", "NOT_VERIFIED")),
            "counter_evidence": str(summary_path)}


def _problem_path(attempt_root: Path, event_directory: str) -> Path:
    if event_directory.startswith("/episode/"):
        # The exporter records the container-visible absolute path.  With a
        # host evidence root such as ``.../EP04/attempt``, that path may
        # include the episode directory again (``/episode/EP04/attempt``).
        # Anchor at the immutable C1 export directory instead of blindly
        # appending the whole container suffix to the host attempt root.
        normalized = event_directory.replace("\\", "/")
        marker = "/c1_export/"
        if marker in normalized:
            return attempt_root / "c1_export" / normalized.split(marker, 1)[1]
        return attempt_root / normalized.removeprefix("/episode/")
    path = Path(event_directory)
    return path if path.is_absolute() else attempt_root / path


def finalize_capture(attempt_root: Path, scene: str, config: dict[str, Any]) -> dict[str, Any]:
    """Strictly reload exported C1 records and freeze selection evidence."""
    events = attempt_root / "c1_export" / "capture_events.jsonl"
    runtime_config = attempt_root / "runtime" / "capture_configuration.json"
    records: list[dict[str, Any]] = []
    adaptation_failures: list[dict[str, Any]] = []
    if not events.is_file() or not runtime_config.is_file():
        return {"status": "C1_CAPTURE_OUTPUT_UNAVAILABLE", "records": [], "selected": []}
    for line in events.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("export_status") != "C1_FIXED_PROBLEM_CAPTURED":
            continue
        problem = _problem_path(attempt_root, event["directory"])
        try:
            records.append(adapt_real_c1_problem(problem, events, runtime_config, scene, config))
        except (AdapterError, OSError, ValueError) as error:
            adaptation_failures.append({"problem": str(problem), "status": "FAIL",
                                        "reason": str(error)})
    selected = select_problems(records, config)
    output = attempt_root / "experiment1_adapter"
    output.mkdir(parents=True, exist_ok=False)
    (output / "real_c1_records.json").write_text(json.dumps(records, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "selection_manifest.json").write_text(json.dumps(selected, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary_path = attempt_root / "runtime/real_execution_summary.json"
    cleanup_path = attempt_root / "runtime/process_cleanup.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    cleanup = json.loads(cleanup_path.read_text(encoding="utf-8")) if cleanup_path.is_file() else []
    cleanup_ok = _credible_process_cleanup(cleanup)
    required_summary = {
        "start_requested", "stop_status", "active_nonterminal_goals_after_stop",
        "navigate_to_pose_dispatch_counts", "capture_window_start_monotonic_ns",
        "capture_window_end_monotonic_ns", "successful_export_count",
    }
    summary_complete = required_summary.issubset(summary)
    readiness_ok = False
    try:
        readiness_ok = json.loads(
            (attempt_root / "runtime/environment_ready.json").read_text(encoding="utf-8")
        ).get("status") == "PASS"
    except (OSError, json.JSONDecodeError):
        pass
    runtime_config_ok = _runtime_configuration_matches(attempt_root, config, scene)
    stop_ok = summary_complete and summary.get("stop_status") == "PASS"
    actions_ok = (summary_complete and
                  isinstance(summary.get("active_nonterminal_goals_after_stop"), dict) and
                  not summary["active_nonterminal_goals_after_stop"])
    dispatch = summary.get("navigate_to_pose_dispatch_counts", {})
    limits_ok = (summary_complete and summary.get("start_requested") is True and
                 isinstance(dispatch, dict) and
                 isinstance(dispatch.get("dispatch_requests"), int) and
                 dispatch["dispatch_requests"] <= config["capture_limits"]["max_navigate_goals"] and
                 summary.get("successful_export_count") <= config["capture_limits"]["max_exported_problems"])
    engineering_ok = (summary_complete and cleanup_ok and stop_ok and actions_ok and
                      readiness_ok and
                      (attempt_root / "runtime/pre_start_gate.json").is_file() and
                      runtime_config_ok and limits_ok)
    problem_ok = any(item.get("selection_status") == "SELECTED" for item in selected)
    if engineering_ok and problem_ok:
        status = "CAPTURE_ENGINEERING_PASS / PROBLEM_DATA_PASS"
    elif engineering_ok:
        status = "CAPTURE_ENGINEERING_PASS / NO_ELIGIBLE_PROBLEM"
    elif records:
        status = "PROBLEM_DATA_PRESENT / ENGINEERING_INCOMPLETE"
    else:
        status = "CAPTURE_ENGINEERING_INCOMPLETE"
    return {"status": status, "records": records, "selected": selected,
            "adaptation_failures": adaptation_failures,
            "engineering_success": engineering_ok, "problem_data_success": problem_ok,
            "stop_success": stop_ok, "navigation_terminality_success": actions_ok,
            "cleanup_success": cleanup_ok,
            "readiness_success": readiness_ok,
            "runtime_configuration_success": runtime_config_ok,
            "summary_complete": summary_complete,
            "strict_loader_records": len(records),
            "selected_records": sum(item.get("selection_status") == "SELECTED" for item in selected)}


def _credible_process_cleanup(cleanup: Any) -> bool:
    """Require identities for every owned C1 process and a non-fatal exit."""
    if not isinstance(cleanup, list) or len(cleanup) != 3:
        return False
    expected = {"benchmark", "explorer", "c1_exporter"}
    observed = set()
    accepted = {0, 130, 143, -2, -15}
    for item in cleanup:
        if not isinstance(item, dict) or item.get("name") not in expected:
            return False
        if item["name"] in observed or type(item.get("pid")) is not int or item["pid"] <= 0:
            return False
        if item.get("returncode") not in accepted:
            return False
        observed.add(item["name"])
    return observed == expected


def _runtime_configuration_matches(attempt_root: Path, config: dict[str, Any],
                                   scene: str) -> bool:
    try:
        observed = json.loads(
            (Path(attempt_root) / "runtime/capture_configuration.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        return False
    entry = config["scenes"].get(scene, {})
    base_match = (
        observed.get("experiment1_mode") is True and
        observed.get("capture_sampling_mode") == "DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS" and
        observed.get("planning_horizon") == config["planning"]["configured_planning_horizon"] and
        observed.get("max_candidates") == config["planning"]["max_candidates"] and
        observed.get("max_navigate_goals") == config["capture_limits"]["max_navigate_goals"] and
        observed.get("max_exported_problems") == config["capture_limits"]["max_exported_problems"] and
        observed.get("capture_configuration_id") == config["configuration_id"]
    )
    if config.get("configuration_family") != "TAG_CH2_EXPERIMENT1_BATCH_C1_CAPTURE_V1":
        return base_match and scene == "bookstore"
    return base_match and all([
        observed.get("requested_scene") == scene,
        observed.get("runtime_scene") == scene,
        observed.get("start_id") == entry.get("start_id"),
        observed.get("world_sha256") == entry.get("world_sha256"),
        observed.get("benchmark_launch_sha256") == entry.get("benchmark_launch_sha256"),
        observed.get("configuration_family") == config.get("configuration_family"),
    ])


def offline_runner_preflight(scene: str, output: Path | None, config_path: Path) -> dict[str, Any]:
    config = load_config(config_path)
    result = offline_preflight(scene, None, config)
    result["runner_integration"] = production_entrypoint_review(config)
    result["real_execution_path"] = {
        "delegated_c1_runner": str(C1_RUNNER),
        "experiment1_mode_flag": "--experiment1-mode",
        "configured_planning_horizon_forwarded": config["planning"]["configured_planning_horizon"],
        "capture_sampling_mode_forwarded": "DISTINCT_CANDIDATE_BATCH_FIRST_SUCCESS",
        "reference_queries": 0,
        "status": "WIRED_BUT_NOT_EXECUTED",
    }
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=BATCH_CONFIG_PATH)
    parser.add_argument("--scene", choices=("bookstore", "corridor"), required=True)
    parser.add_argument("--offline-preflight", action="store_true")
    parser.add_argument("--real-execution-authorized", action="store_true")
    parser.add_argument("--plan-real-execution", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--attempt-root", type=Path)
    parser.add_argument("--reservation-root", type=Path)
    parser.add_argument("--run-id", type=int, default=1)
    parser.add_argument("--episode-id", default="experiment1-bookstore-preflight")
    parser.add_argument("--run-identity-registry", type=Path, default=ROOT / "run_identity_registry.json")
    parser.add_argument("--explorer-executable", type=Path)
    parser.add_argument("--control-executable", type=Path)
    parser.add_argument("--exporter-binary", type=Path)
    parser.add_argument("--explorer-source-root", type=Path)
    parser.add_argument("--explorer-params-file", type=Path)
    parser.add_argument("--benchmark-launch-script", type=Path)
    parser.add_argument("--world-file", type=Path)
    parser.add_argument("--image-id")
    parser.add_argument("--actual-rmw")
    parser.add_argument("--explorer-binary-sha")
    parser.add_argument("--control-binary-sha")
    parser.add_argument("--exporter-binary-sha")
    parser.add_argument("--deployment-probe", type=Path)
    parser.add_argument("--expected-algorithm-git-sha")
    parser.add_argument("--expected-image-id")
    parser.add_argument("--expected-actual-rmw")
    parser.add_argument("--expected-explorer-binary-sha")
    parser.add_argument("--expected-control-binary-sha")
    parser.add_argument("--expected-exporter-binary-sha")
    parser.add_argument("--expected-explorer-params-sha")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    config = load_config(args.config)
    if args.offline_preflight:
        result = offline_runner_preflight(args.scene, args.output, args.config)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] in {"PASS", "PARTIAL"} else 2
    if args.plan_real_execution:
        identity = runtime_identity_preflight(args, config)
        with tempfile.TemporaryDirectory(prefix="tag-ch2-experiment1-plan-") as plan_dir:
            identity_path = Path(plan_dir) / "experiment1_runtime_identity.json"
            identity["configuration_id"] = config["configuration_id"]
            identity_path.write_text(json.dumps(identity, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            command = build_delegated_c1_command(
                args, Path("<PLAN_ONLY_RUNTIME_IDENTITY>"),
                Path("<UNRESERVED_ATTEMPT_ROOT>"))
        result = {"status": "PLAN_ONLY", "identity": identity,
                  "identity_path": "<TEMPORARY_PLAN_IDENTITY_DELETED>",
                  "run_identity_helper": str(RUN_IDENTITY_HELPER), "delegated_c1_command": command,
                  "reservation_status": "NOT_RESERVED",
                  "attempt_root_status": "NOT_CREATED",
                  "gazebo_starts": 0, "explorer_starts": 0,
                  "navigate_to_pose_submissions": 0, "compute_path_submissions": 0}
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(result, sort_keys=True))
        return 0
    if args.real_execution_authorized:
        result = execute_real_capture(args, config)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] in {
            "CAPTURE_ENGINEERING_PASS / PROBLEM_DATA_PASS",
            "CAPTURE_ENGINEERING_PASS / NO_ELIGIBLE_PROBLEM",
            "S1_FULL_EXPLORATION_ENGINEERING_PASS",
            "BOOKSTORE_S0_BASELINE_READINESS_PASS",
            "BOOKSTORE_S1_BASELINE_READINESS_PASS",
            "BOOKSTORE_S1_R1_BASELINE_READINESS_PASS",
            "BOOKSTORE_HISTORICAL_S1_READINESS_PASS",
        } else 2
    raise SystemExit("OFFLINE_PREFLIGHT_OR_PLAN_REQUIRED")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (AdapterError, ValueError, RuntimeError) as error:
        print(json.dumps({"status": "FAIL", "reason": str(error)}, sort_keys=True), file=sys.stderr)
        raise SystemExit(1)
