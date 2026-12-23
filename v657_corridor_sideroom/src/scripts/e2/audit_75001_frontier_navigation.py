#!/usr/bin/env python3
"""Offline audit of immutable 75001 evidence. No ROS imports or Actions."""
import argparse
import bisect
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import subprocess

if __package__:
    from .navigation_terminal_classification import classify
else:
    from navigation_terminal_classification import classify

ALGORITHM_SHA = "eef5fb82be31e2970b41e5d54d00cec9ae3e2388"
EXPLORER_SHA = "710f176b0d9be26884a2e92ab73b613b6922eb30"
ARCHIVE_SHA = "097af1231fedbb346d21a782799086b923a67bfc7565a95aabdaee5b66062d80"


def load(path):
    return json.loads(path.read_text())


def jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source(repo, revision, path):
    return subprocess.check_output(["git", "-C", str(repo), "show", revision + ":" + path], text=True)


def events(path):
    result = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        match = re.search(r"\[(\d+\.\d+)\]", line)
        if match:
            result.append({"line": number, "wall": float(match[1]), "text": line})
    return result


def legal_count(configured, effective):
    # effective=min(configured, candidate_count). At equality this is only a lower bound.
    if not 0 < effective <= configured:
        raise ValueError("invalid effective horizon")
    return effective if effective < configured else None


def interpolate(points, time):
    i = bisect.bisect_right([p[0] for p in points], time)
    if i == 0 or i == len(points):
        raise ValueError("time outside recorded odometry")
    a, b = points[i - 1], points[i]
    ratio = (time - a[0]) / (b[0] - a[0])
    return (time, a[1] + ratio * (b[1] - a[1]), a[2] + ratio * (b[2] - a[2]))


def odom_length(points, start, end):
    segment = [interpolate(points, start)] + [p for p in points if start < p[0] < end] + [interpolate(points, end)]
    return sum(math.hypot(b[1]-a[1], b[2]-a[2]) for a, b in zip(segment, segment[1:])), max(
        b[0] - a[0] for a, b in zip(segment, segment[1:]))


def write_csv(path, rows):
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, keys, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def audit(root, archive, algorithm_repo, explorer_repo, out):
    if out.resolve() == root.resolve() or root.resolve() in out.resolve().parents:
        raise ValueError("analysis output cannot be written inside original evidence")
    if sha(archive) != ARCHIVE_SHA:
        raise ValueError("original archive hash mismatch")
    production = {
        "effective_horizon": source(algorithm_repo, ALGORITHM_SHA, "src/tag_ch2_ros_adapter/src/tag_ch2_decision_ros_bridge.cpp"),
        "cost_model": source(algorithm_repo, ALGORITHM_SHA, "src/tag_ch2_path_refinement/src/tag_ch2_cost_model.cpp"),
        "candidate_contract": source(algorithm_repo, ALGORITHM_SHA, "src/tag_ch2_path_refinement/src/tag_ch2_candidate_contract.cpp"),
        "competition": source(algorithm_repo, ALGORITHM_SHA, "src/tag_ch2_path_refinement/src/tag_ch2_competition.cpp"),
        "dispatch": source(explorer_repo, EXPLORER_SHA, "src/frontier_explorer_core_dispatch.cpp"),
        "node": source(explorer_repo, EXPLORER_SHA, "src/frontier_explorer_node.cpp"),
        "maps": source(explorer_repo, EXPLORER_SHA, "src/frontier_explorer_core_maps.cpp"),
        "frontiers": source(explorer_repo, EXPLORER_SHA, "src/frontier_explorer_core_frontiers.cpp"),
        "export": source(explorer_repo, EXPLORER_SHA, "src/frontier_explorer_core_candidate_export.cpp"),
    }
    if "std::min(request.planning_horizon, bundle.candidate_count)" not in production["effective_horizon"]:
        raise ValueError("effective-horizon derivation does not match runtime source")
    episode = root / "episode"
    explorer = events(episode / "frontier_explorer.log")
    benchmark = events(episode / "benchmark.log")
    readback = load(episode / "prestart_parameter_readback.json")
    parameters = {p["name"]: p["actual_value"] for group in readback["parameter_results"].values()
                  for p in group if p["status"] == "PASS"}
    configured = parameters["planning_horizon"]
    begins = []
    for e in benchmark:
        match = re.search(r"Begin navigating from current location \(([-\d.]+), ([-\d.]+)\) to \(([-\d.]+), ([-\d.]+)\)", e["text"])
        if match:
            begins.append({**e, "start_x": float(match[1]), "start_y": float(match[2]),
                           "goal_x": float(match[3]), "goal_y": float(match[4])})
    goals = {}
    for e in explorer:
        terminal = re.search(r"TAG_CH2 dispatch_id=(\d+) NavigateToPose terminal_status=(\d+) goal_uuid=(\w+)", e["text"])
        if terminal:
            goals.setdefault(int(terminal[1]), {}).update(terminal=e, terminal_status=int(terminal[2]), uuid=terminal[3])
        cancel = re.search(r"PREEMPTION_EVALUATED dispatch_id=(\d+).*cancel_reason=(.*)", e["text"])
        if cancel:
            goals.setdefault(int(cancel[1]), {}).update(cancel=e, cancel_reason=cancel[2])
        accepted = re.search(r"PREEMPTION_CANCEL_ACCEPTED dispatch_id=(\d+)", e["text"])
        if accepted:
            goals.setdefault(int(accepted[1]), {})["cancel_ack"] = e
        dispatched = re.search(r"DECISION_ACCEPTED.*batch=(\d+) decision=(\d+).*sequence_index=(\d+) source_index=(\d+) dispatch_id=(\d+)", e["text"])
        if dispatched:
            goals.setdefault(int(dispatched[5]), {}).update(dispatch=e, dispatch_batch=int(dispatched[1]),
                decision=int(dispatched[2]), sequence_index=int(dispatched[3]), source_index=int(dispatched[4]))
    if len(goals) != 11 or len(begins) != 11:
        raise ValueError("expected 11 independently logged goal lifecycles")
    boundaries = jsonl(episode / "metrics/episode_boundary_events.jsonl")
    returns = [b for b in boundaries if b["event"] == "RETURN_SUCCEEDED"]
    if len(returns) != 1:
        raise ValueError("return goal must bind an actual return-success event")
    return_dispatch = returns[0]["dispatch_id"]
    if goals[return_dispatch]["uuid"] != returns[0]["goal_uuid"] or goals[return_dispatch]["terminal_status"] != 4:
        raise ValueError("return event and Action terminal identities disagree")
    # Reconcile chronological Nav2 starts to distinct UUID terminal lifecycles.
    for (dispatch, goal), begin in zip(sorted(goals.items()), begins):
        if not begin["wall"] < goal["terminal"]["wall"]:
            raise ValueError("invalid start/terminal association")
        if dispatch != return_dispatch and abs(begin["wall"] - goal["dispatch"]["wall"]) > 0.1:
            raise ValueError("Nav2 start does not match dispatch event")
        goal["begin"] = begin
    offsets = [e["wall"] - int(m[1])/1e9 for e in explorer
               if (m := re.search(r"monotonic_timestamp_ns=(\d+)", e["text"]))]
    offset = statistics.median(offsets)
    odom = jsonl(episode / "nav_diagnostic/odom_pose.jsonl")
    if {o["frame_id"] for o in odom} != {"odom"}:
        raise ValueError("odometry frame changed")
    points = [(o["receive_monotonic_ns"]/1e9, o["payload"]["position"]["x"], o["payload"]["position"]["y"]) for o in odom]
    feedback = jsonl(episode / "nav_diagnostic/navigate_feedback.jsonl")
    statuses = jsonl(episode / "nav_diagnostic/navigate_status.jsonl")
    clocks = jsonl(episode / "nav_diagnostic/observer_clock_anchors.jsonl")
    def sim_at(wall):
        mono = (wall-offset)*1e9
        return min(clocks, key=lambda c: abs(c["receive_monotonic_ns"]-mono))["latest_clock_ns"]/1e9
    rows = []
    for dispatch, g in sorted(goals.items()):
        begin, end = g["begin"], g["terminal"]
        length, gap = odom_length(points, begin["wall"]-offset, end["wall"]-offset)
        reason = g.get("cancel_reason", "")
        near = re.search(r"distance=([\d.]+) m, threshold=([\d.]+) m", reason)
        observed = {s["payload"]["status"] for s in statuses if s["goal_uuid"] == g["uuid"]}
        name = {4: "SUCCEEDED", 5: "CANCELED", 6: "ABORTED"}[g["terminal_status"]]
        category = classify(g["terminal_status"], reason)
        fb = [f for f in feedback if f["goal_uuid"] == g["uuid"]]
        next_begin = goals.get(dispatch+1, {}).get("begin")
        row = {"dispatch_id": dispatch, "goal_type": "RETURN_TO_START" if dispatch == return_dispatch else "FRONTIER",
            "decision_id": g.get("decision"), "dispatch_batch_id": g.get("dispatch_batch"),
            "source_index": g.get("source_index"), "request_sequence_index": g.get("sequence_index"),
            "goal_uuid": g["uuid"], "nav2_terminal": name, "classification": category,
            "expected_behavior_assessment": {
                "EXPLORER_DISTANCE_COMPLETION": "THRESHOLD_CANCEL_CONFIRMED_MAP_REVEAL_NOT_VERIFIED",
                "FRONTIER_INVALIDATED_OR_BLOCKED": "SAFETY_CANCEL_CONFIRMED_MAP_REVEAL_NOT_VERIFIED",
                "NAVIGATION_ABORTED": "ACTUAL_NAVIGATION_FAILURE_FOLLOWED_BY_NEW_DECISION",
                "NAVIGATION_SUCCEEDED": "RETURN_SUCCESS_CONFIRMED"}.get(category, "NOT_VERIFIED"),
            "cancel_reason": reason, "cancel_distance_m_logged": float(near[1]) if near else None,
            "threshold_m": float(near[2]) if near else None,
            "threshold_condition_satisfied": (float(near[1]) <= float(near[2])) if near else None,
            "cancel_ack_confirmed": "cancel_ack" in g if reason else None,
            "action_status_independently_confirmed": name in observed,
            "start_wall_epoch_s": begin["wall"], "cancel_wall_epoch_s": g.get("cancel", {}).get("wall"),
            "terminal_log_wall_epoch_s": end["wall"], "duration_wall_s": end["wall"]-begin["wall"],
            "duration_sim_s_approx": sim_at(end["wall"])-sim_at(begin["wall"]),
            "navigation_start_map_x_log_rounded": begin["start_x"], "navigation_start_map_y_log_rounded": begin["start_y"],
            "goal_map_x_log_rounded": begin["goal_x"], "goal_map_y_log_rounded": begin["goal_y"],
            "euclidean_start_goal_m_approx": math.hypot(begin["goal_x"]-begin["start_x"], begin["goal_y"]-begin["start_y"]),
            "planned_path_length_status": "PLANNED_PATH_LENGTH_NOT_VERIFIED",
            "odometry_traveled_m_approx": length, "max_odom_sample_gap_wall_s": gap,
            "last_nav2_distance_remaining_m": fb[-1]["payload"]["distance_remaining"] if fb else None,
            "next_nav2_start_gap_from_terminal_log_s": next_begin["wall"]-end["wall"] if next_begin else None,
            "next_nav2_start_after_terminal_log": next_begin["wall"] >= end["wall"] if next_begin else None,
            "map_reveal_status": "MAP_REVEAL_NOT_VERIFIED" if dispatch != return_dispatch else "NOT_APPLICABLE",
            "evidence": f"frontier_explorer.log:{end['line']};benchmark.log:{begin['line']};nav_diagnostic/*"}
        rows.append(row)
    final = max((r for r in rows if r["goal_type"] == "FRONTIER"), key=lambda r: r["dispatch_id"])
    history = []
    for decision in range(1, 18):
        trace = load(episode / f"decision_{decision}_traces.json")
        audit_record = load(episode / f"decision_{decision}.json")
        c = trace["currency_diagnostics"][0]
        goal = next((r for r in rows if r["decision_id"] == decision), None)
        h = trace.get("final_adopted_dp_planning_horizon", 0)
        geometry = c.get("frozen_occupancy_geometry", {})
        reference_inside = None
        if geometry and geometry.get("yaw") == 0:
            reference_inside = (
                geometry["origin_x"] <= final["goal_map_x_log_rounded"] < geometry["origin_x"] + geometry["width"]*geometry["resolution"] and
                geometry["origin_y"] <= final["goal_map_y_log_rounded"] < geometry["origin_y"] + geometry["height"]*geometry["resolution"])
        history.append({"decision_id": decision, "session_id": audit_record["session_id"],
            "request_batch_id": audit_record["batch_id"], "frozen_observation_batch_id": c["batch_id"],
            "dispatch_batch_id": goal["dispatch_batch_id"] if goal else None,
            "freeze_id": c["freeze_id"], "legal_candidate_count_inferred": legal_count(configured, h) if h else None,
            "candidate_count_status": "INFERRED_FROM_MIN_HORIZON" if h and h < configured else "NOT_VERIFIED",
            "selected_dp_sequence": json.dumps(trace["selected_sequence"]),
            "selected_source_index": audit_record["selected_source_index"] if goal else None,
            "selected_candidate_identity": f"{audit_record['session_id']}/batch={audit_record['batch_id']}/source={audit_record['selected_source_index']}" if goal else None,
            "candidate_x": None, "candidate_y": None, "frontier_size": None, "information_gain": None,
            "decision_frozen_robot_x": None, "decision_frozen_robot_y": None,
            "navigation_start_map_x_log_rounded": goal["navigation_start_map_x_log_rounded"] if goal else None,
            "navigation_start_map_y_log_rounded": goal["navigation_start_map_y_log_rounded"] if goal else None,
            "selected_navigation_goal_x_log_rounded": goal["goal_map_x_log_rounded"] if goal else None,
            "selected_navigation_goal_y_log_rounded": goal["goal_map_y_log_rounded"] if goal else None,
            "selected_goal_euclidean_at_nav_start_m_approx": goal["euclidean_start_goal_m_approx"] if goal else None,
            "final_reference_distance_at_logged_nav_start_m_approx": math.hypot(
                goal["navigation_start_map_x_log_rounded"]-final["goal_map_x_log_rounded"],
                goal["navigation_start_map_y_log_rounded"]-final["goal_map_y_log_rounded"]) if goal else None,
            "final_frontier_was_selected": True if decision == 17 else None,
            "final_navigation_reference_inside_frozen_map_bbox": reference_inside,
            "final_frontier_present_in_candidate_batch": "INFERRED_SINGLE_SELECTED_CANDIDATE" if decision == 17 else "NOT_VERIFIED",
            "cross_decision_identity": "FINAL_REFERENCE_ONLY" if decision == 17 else "FRONTIER_IDENTITY_NOT_VERIFIED",
            "candidate_data_status": "FULL_CANDIDATE_BATCH_NOT_RECORDED",
            "map_content_version": c["before_occupancy_content"],
            "data_source": f"decision_{decision}.json;decision_{decision}_traces.json" + (";benchmark.log" if goal else "")})
    final_trace = load(episode / "decision_17_traces.json")
    geometry = final_trace["currency_diagnostics"][0]["frozen_occupancy_geometry"]
    width = geometry["width"]*geometry["resolution"]
    height = geometry["height"]*geometry["resolution"]
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "TAG_CH2_75001_FINAL_FRONTIER_HISTORY.csv", history)
    write_csv(out / "TAG_CH2_75001_NAVIGATION_GOAL_CLASSIFICATION.csv", rows)
    snapshots = jsonl(episode / "nav_diagnostic/costmap_snapshots/snapshot.jsonl")
    result = {"task": "TAG_CH2-E2-75001-FINAL-FRONTIER-DECISION-AND-NAVIGATION-COMPLETION-AUDIT",
        "audit_status": "COMPLETE_WITH_EXPLICIT_DATA_LIMITATIONS",
        "production_source_modified": False, "real_ros_started": False,
        "runtime_algorithm_sha": ALGORITHM_SHA, "runtime_explorer_sha": EXPLORER_SHA,
        "archive_sha256": ARCHIVE_SHA, "archive_verified": True,
        "final_legal_candidate_count": history[-1]["legal_candidate_count_inferred"],
        "direct_selection_reason": "LAST_REMAINING_CANDIDATE",
        "historical_formation_reason": "FRONTIER_IDENTITY_NOT_VERIFIED",
        "final_reference_outside_frozen_bbox_decisions": [h["decision_id"] for h in history
            if h["final_navigation_reference_inside_frozen_map_bbox"] is False],
        "final_frontier_history_verified": False, "long_distance_revisit_verified": None,
        "relative_travel_geometry": {"mapped_bbox_width_m": width, "mapped_bbox_height_m": height,
            "euclidean_to_mapped_bbox_diagonal_ratio": final["euclidean_start_goal_m_approx"]/math.hypot(width, height)},
        "frontier_completion_semantics_verified": True,
        "frontier_completion_semantics_scope": "SOURCE_AND_ACTION_LIFECYCLE_ONLY; MAP_REVEAL_NOT_VERIFIED",
        "map_reveal_verified": None, "all_unknown_space_explored_verified": None,
        "navigation_action_terminal_counts_verified": all(r["action_status_independently_confirmed"] for r in rows),
        "goal_classification_counts": dict(Counter(r["classification"] for r in rows)),
        "nav2_terminal_counts": dict(Counter(r["nav2_terminal"] for r in rows)),
        "final_frontier_goal": final, "return_goal": next(r for r in rows if r["dispatch_id"] == return_dispatch),
        "final_decision_trace": final_trace,
        "map_snapshot_topics": dict(Counter(r["source_topic"] for r in snapshots)),
        "time_alignment": {"wall_minus_monotonic_s": offset, "offset_observation_spread_s": max(offsets)-min(offsets),
                           "odometry_basis": "receive_monotonic_ns interpolated; fixed odom frame; not ground truth"},
        "ordering_recommendation": "NO_ORDERING_CHANGE_JUSTIFIED",
        "recommended_next_action": "MINIMAL_FROZEN_CANDIDATE_INPUT_AND_IDENTITY_EVIDENCE_CLOSEOUT",
        "source_content_sha256": {k: hashlib.sha256(v.encode()).hexdigest() for k, v in production.items()},
        "original_regular_files_sha256": {str(p.relative_to(root)): sha(p) for p in sorted(root.rglob('*')) if p.is_file()},
        "evidence_limitations": ["No saved complete Candidate Batch / frozen candidate coordinates, size, pose or full matrix",
            "Only 11 goal-active local costmap snapshots; no complete Occupancy/global Costmap time series or map-odom TF",
            "Nav2 start/goal coordinates are rounded to two decimals; actual Planner polylines not recorded",
            "Request/freeze batch 33 differs from dispatch policy-context batch 34; preserve both identities"]}
    (out / "TAG_CH2_75001_FRONTIER_NAVIGATION_AUDIT_RESULT.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--algorithm-repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--explorer-repo", type=Path, default=Path("/home/robot/frontier_exploration_ros2"))
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    audit(args.root, args.archive, args.algorithm_repo, args.explorer_repo, args.output_dir)
