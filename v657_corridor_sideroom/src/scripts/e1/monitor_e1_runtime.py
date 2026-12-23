#!/usr/bin/env python3
"""Bounded monitor for production E1 decision evidence."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from analyze_e1_runtime import analyze, atomic_json


def run_monitor(
    *,
    evidence_root: Path,
    duration_s: float,
    pid: int,
    output: Path,
    run_id: str,
    max_decisions: int = 15,
    max_planner_submissions: int = 45,
    max_navigate_submissions: int = 10,
    mode: str = "E1_VALIDATION_MODE",
    poll_interval_s: float = 0.5,
    monotonic_fn=time.monotonic,
    monotonic_ns_fn=time.monotonic_ns,
    sleep_fn=time.sleep,
    process_alive_fn=None,
) -> dict:
    if process_alive_fn is None:
        process_alive_fn = lambda p: Path(f"/proc/{p}").exists()
    deadline = monotonic_fn() + duration_s
    reason = "TIME_LIMIT_REACHED"
    explorer_stop_reason = None
    explorer_stop_event_observed = False
    explorer_stop_confidence = None
    parse_errors = 0
    evidence_error_keys = set()
    evidence_state = "EVIDENCE_COMPLETE"
    latest_summary = {}
    while monotonic_fn() < deadline:
        if not process_alive_fn(pid):
            reason = "EXPLORER_PROCESS_EXITED"
            break
        try:
            summary = analyze(evidence_root, expected_run_id=run_id)
            latest_summary = summary
            atomic_json(output, summary)
            quality = summary.get("evidence_quality", {})
            if quality.get("state") == "EVIDENCE_DEGRADED":
                evidence_state = "EVIDENCE_DEGRADED"
                for item in quality.get("errors", []):
                    evidence_error_keys.add(json.dumps(item, sort_keys=True))
            stats = summary["statistics"]
            if mode == "E1_VALIDATION_MODE" and stats["longest_consecutive_strict_successes"] >= 3 and stats["refined_navigation_success_count"] >= 1:
                reason = "ACCEPTANCE_TARGET"
                break
            if mode in {"EXPERIMENT_MODE", "CALIBRATION_MODE"} and summary.get("episode_completion", {}).get("episode_complete") is True:
                reason = summary["episode_completion"]["termination_reason"]
                break
            if stats.get("recovery_exhausted_observed"):
                reason = "EXPLORATION_RECOVERY_EXHAUSTED"
                explorer_stop_reason = summary.get("episode_completion", {}).get(
                    "explorer_stop_reason") or "EXPLORATION_RECOVERY_EXHAUSTED"
                explorer_stop_event_observed = bool(stats.get("explorer_stop_event_observed"))
                explorer_stop_confidence = summary.get("episode_completion", {}).get(
                    "explorer_stop_confidence") or "LEGACY_LOG_EVIDENCE"
                break
            if stats.get("redecision_exhausted_observed"):
                reason = "REDECISION_EXHAUSTED"
                break
            if stats.get("explorer_stop_event_observed"):
                category = stats.get("explorer_stop_category")
                if category not in {"USER_OR_CONTROL_STOP", "INITIALIZATION", "NATURAL_EXPLORATION_COMPLETION"}:
                    explorer_stop_reason = stats.get("explorer_stop_reason")
                    explorer_stop_event_observed = True
                    explorer_stop_confidence = stats.get("explorer_stop_confidence")
                    reason = explorer_stop_reason or "EXPLORER_STOP_REQUESTED"
                    if category == "GLOBAL_BUDGET_EXHAUSTED" and explorer_stop_reason == "PLANNER_RESOURCE_EXHAUSTED":
                        reason = "GLOBAL_BUDGET"
                    break
            if stats["formal_decision_request_count"] >= max_decisions or stats["planner_submission_count"] >= max_planner_submissions or stats["navigate_submission_count"] >= max_navigate_submissions:
                reason = "GLOBAL_BUDGET"
                break
        except (FileNotFoundError, json.JSONDecodeError, KeyError, ValueError, OSError) as error:
            parse_errors += 1
            # A monitor/analyzer read failure is evidence degradation, not a
            # reason to stop a healthy Explorer/Nav2 runtime.  Safety and
            # resource-stop paths are handled by their own runtime signals.
            evidence_state = "EVIDENCE_DEGRADED"
            evidence_error_keys.add(json.dumps({"status": "MONITOR_READ_ERROR", "error": str(error)}, sort_keys=True))
        sleep_fn(poll_interval_s)
    validation_target_met = reason == "ACCEPTANCE_TARGET"
    episode_summary = None
    try:
        latest_summary = analyze(evidence_root, expected_run_id=run_id)
        episode_summary = latest_summary.get("episode_completion", {})
        quality = latest_summary.get("evidence_quality", {})
        if quality.get("state") == "EVIDENCE_DEGRADED":
            evidence_state = "EVIDENCE_DEGRADED"
            for item in quality.get("errors", []):
                evidence_error_keys.add(json.dumps(item, sort_keys=True))
    except (FileNotFoundError, json.JSONDecodeError, KeyError, ValueError):
        episode_summary = {}
    if explorer_stop_reason is None and episode_summary.get("explorer_stop_category") != "INITIALIZATION":
        explorer_stop_reason = episode_summary.get("explorer_stop_reason")
    if not explorer_stop_event_observed and episode_summary.get("explorer_stop_category") != "INITIALIZATION":
        explorer_stop_event_observed = bool(episode_summary.get("explorer_stop_event_observed"))
    if explorer_stop_confidence is None and episode_summary.get("explorer_stop_category") != "INITIALIZATION":
        explorer_stop_confidence = episode_summary.get("explorer_stop_confidence")
    complete = bool(
        mode in {"EXPERIMENT_MODE", "CALIBRATION_MODE"} and reason in {"FRONTIER_EXHAUSTED", "OURS_SATISFICING_STOP"} and
        episode_summary.get("episode_complete") is True)
    confidence = "CONFIRMED" if complete else "NOT_CONFIRMED"
    trigger = {
        "reason": reason, "termination_event": reason,
        "episode_complete": complete, "termination_confidence": confidence,
        "validation_target_met": validation_target_met,
        "exploration_phase_complete": episode_summary.get("exploration_phase_complete", False),
        "explorer_stop_reason": explorer_stop_reason,
        "explorer_stop_event_observed": explorer_stop_event_observed,
        "explorer_stop_confidence": explorer_stop_confidence,
        "explorer_stop_event_evidence_path": episode_summary.get("explorer_stop_evidence_path"),
        "expected_run_id": run_id,
        "observed_run_id": episode_summary.get("observed_run_id"),
        "run_identity_verified": episode_summary.get("run_identity_verified", False),
        "evidence_state": evidence_state,
        "scientific_metrics_admission": "NOT_GRANTED" if evidence_state == "EVIDENCE_DEGRADED" else "ELIGIBLE_FOR_REVIEW",
        "monitor_parse_error_count": parse_errors,
        "unique_evidence_error_count": len(evidence_error_keys),
        "monotonic_ns": monotonic_ns_fn(),
    }
    atomic_json(evidence_root / "runtime_stop_trigger.json", trigger)
    return trigger


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--duration-s", required=True, type=float)
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--max-decisions", type=int, default=15)
    parser.add_argument("--max-planner-submissions", type=int, default=45)
    parser.add_argument("--max-navigate-submissions", type=int, default=10)
    parser.add_argument("--mode", choices=("E1_VALIDATION_MODE", "EXPERIMENT_MODE", "CALIBRATION_MODE"), default="E1_VALIDATION_MODE")
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    trigger = run_monitor(
        evidence_root=args.evidence_root,
        duration_s=args.duration_s,
        pid=args.pid,
        output=args.output,
        run_id=args.run_id,
        max_decisions=args.max_decisions,
        max_planner_submissions=args.max_planner_submissions,
        max_navigate_submissions=args.max_navigate_submissions,
        mode=args.mode,
    )
    print(trigger["reason"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
