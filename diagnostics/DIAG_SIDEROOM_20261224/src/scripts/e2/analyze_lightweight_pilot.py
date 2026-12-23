#!/usr/bin/env python3
"""Read original per-decision evidence; never grant quality or paper admission."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re


def read(path, default=None):
    return json.loads(path.read_text()) if path.is_file() else default


def analyze(root):
    episode = root / "episode"
    traces = [read(p) for p in sorted(episode.glob("decision_*_traces.json"))]
    audits = [read(p) for p in sorted(episode.glob("decision_*.json")) if re.fullmatch(r"decision_\d+\.json", p.name)]
    queries = [q for t in traces for q in t.get("query_trace", [])]
    selections = [s for t in traces for s in t.get("selection_trace", [])]
    currency = [c for t in traces for c in t.get("currency_diagnostics", [])]
    accepted = [q for q in queries if q.get("admission_accepted")]
    updates = [u for t in traces for u in t.get("cost_update_trace", [])]
    phase2 = [s for s in selections if s.get("phase") == "PHASE2" and s.get("status") == "SELECTED"]
    products = []
    for selection in phase2:
        for candidate in selection.get("phase2_candidates", []):
            risk, sensitivity, priority = (candidate.get(k) for k in ("risk_score", "sensitivity_score", "priority_score"))
            if candidate.get("selected") and candidate.get("risk_valid") and all(
                    isinstance(v, (int, float)) and math.isfinite(v) for v in (risk, sensitivity, priority)):
                products.append({"decision_id": selection.get("decision_id"),
                    "source": candidate["source"], "target": candidate["target"],
                    "risk": risk, "sensitivity": sensitivity, "priority": priority,
                    "consistent_with_product_after_log_rounding": math.isclose(
                        risk * sensitivity, priority, rel_tol=1e-4, abs_tol=1e-6)})
    closure = read(episode / "decision_navigation_closure_summary.json", {})
    completion = closure.get("episode_completion", {})
    trigger = read(episode / "runtime_stop_trigger.json", {})
    outer = read(root / "outer_capture/runner_exit_status.json", {})
    log_path = episode / "frontier_explorer.log"
    log = log_path.read_text() if log_path.is_file() else ""
    terminals = [{"wall_epoch_s": float(t), "dispatch_id": int(d), "status": int(s)}
                 for t, d, s in re.findall(
                     r"\[(\d+\.\d+)\].*TAG_CH2 dispatch_id=(\d+) NavigateToPose terminal_status=(\d+)", log)]
    result = {
        "schema": "tag_ch2_lightweight_pilot_observations_v1",
        "evidence_scope": "REAL_ROS_ORIGINAL_ARTIFACT_ANALYSIS",
        "evidence_root": str(root),
        "decision_audit_count": len(audits), "decision_trace_count": len(traces),
        "lightweight_mode_observed": any(a.get("lightweight_raw_cost_currency_enabled") for a in audits),
        "lightweight_output_count": sum(bool(a.get("lightweight_noncertified_estimate")) for a in audits),
        "strict_final_currency_observation_count": sum(
            bool(t.get("currency_diagnostics")) and
            t["currency_diagnostics"][-1].get("full_currency_status") == "CURRENT" and
            not t["currency_diagnostics"][-1].get("decision_hard_invalid", True) for t in traces),
        "planner_submitted_count": sum(bool(q.get("submitted")) for q in queries),
        "planner_completed_terminal_statuses": dict(Counter(q.get("original_b3_status") for q in queries if q.get("submitted"))),
        "accepted_admission_counts": dict(Counter(q.get("admission_kind") for q in accepted)),
        "cost_update_record_count": len(updates),
        "matrix_value_changed_count": sum(u.get("cost_before") != u.get("cost_after") for u in updates),
        "navigation_terminals": terminals,
        "navigation_terminal_counts": dict(Counter(t["status"] for t in terminals)),
        "input_refresh_reentry_count": log.count("TAG_CH2 decision cancelled: RECOVERABLE_DECISION_FAILURE"),
        "interval_metrics": read(episode / "metrics/episode_interval_metrics.json"),
        "phase_query_counts": dict(Counter(q.get("phase") for q in queries if q.get("submitted"))),
        "phase2_selected_count": len(phase2),
        "phase2_modes": dict(Counter(s.get("mode") for s in phase2)),
        "phase2_priority_evidence": phase2,
        "phase2_selected_product_checks": products,
        "working_matrix_adopted_count": sum(t.get("final_adopted_dp_matrix_kind") == "WORKING" for t in traces),
        "final_dp_execution_counts": dict(Counter(t.get("final_dp_execution_status") for t in traces)),
        "raw_change_observation_count": sum(bool(c.get("raw_cost_changed")) for c in currency),
        "hard_invalidation_observation_count": sum(bool(c.get("decision_hard_invalid")) for c in currency),
        "currency_trace_truncated": any(t.get("currency_diagnostics_truncated") for t in traces),
        "input_refresh_results": [a for a in audits if a.get("recoverable_raw_cost_change")],
        "episode_completion": completion, "runtime_stop_trigger": trigger,
        "native_closure_statistics": closure.get("statistics", {}),
        "native_decision_navigation_closure": closure.get("decisions", []),
        "outer_exit_status": outer,
        "reference_decision": "REFERENCE_NOT_AVAILABLE",
        "decision_quality_verified": False,
        "paper_statistical_sample": False,
        "missing_evidence": [name for name in ("decision_navigation_closure_summary.json", "runtime_stop_trigger.json",
                                               "prestart_parameter_readback.json", "cleanup_stop.log")
                             if not (episode / name).is_file()],
    }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(analyze(args.evidence_root), indent=2, sort_keys=True) + "\n")
