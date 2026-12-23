#!/usr/bin/env python3
"""Close out a conditional multi-start Pilot from original run evidence."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
import pathlib
import re

from scripts.e2.analyze_ours_endgame_pilot import summarize


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bind_reset_maps(episode):
    resets = [json.loads(s) for s in (episode / "ours_endgame_progress_resets.jsonl").read_text().splitlines()]
    records = []
    for event in resets:
        name = event.get("map_file", "")
        if not re.fullmatch(r"ours_endgame_reset_map_\d+\.json", name):
            records.append({"map_file": name, "status": "FAIL", "reason": "INVALID_FILE_IDENTITY"})
            continue
        path = episode / name
        if not path.is_file():
            records.append({"map_file": name, "status": "FAIL", "reason": "MISSING_MAP"})
            continue
        state = read(path)
        expected_name = f"ours_endgame_reset_map_{event['map_generation']}.json"
        valid = (name == expected_name and state["stamp_ns"] == event["map_stamp_ns"] and
                 state["frame_id"] == event["frame"] and
                 state["width"] == event["width"] and state["height"] == event["height"] and
                 len(state["data"]) == state["width"] * state["height"] and
                 abs(state["resolution"] - event["resolution_m"]) < 1e-8 and
                 abs(state["origin_x"] - event["origin_x"]) < 1e-6 and
                 abs(state["origin_y"] - event["origin_y"]) < 1e-6)
        records.append({"map_file": name, "status": "PASS" if valid else "FAIL",
                        "sha256": digest(path), "reason": None if valid else "MAP_EVENT_BINDING_MISMATCH"})
    return resets, records


def parameter_value(readback, node, name):
    rows = [r for r in readback["parameter_results"][node] if r["name"] == name]
    if len(rows) != 1 or rows[0]["status"] != "PASS":
        raise ValueError("missing or invalid actual parameter: " + name)
    return rows[0]["actual_value"]


def write_rows(path, rows):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)


def map_cost(snapshot, x, y):
    if x is None or y is None:
        return None
    mx = math.floor((x - snapshot["origin_x"]) / snapshot["resolution"])
    my = math.floor((y - snapshot["origin_y"]) / snapshot["resolution"])
    if mx < 0 or my < 0 or mx >= snapshot["width"] or my >= snapshot["height"]:
        return None
    return snapshot["data"][my * snapshot["width"] + mx]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--attempt", type=pathlib.Path, required=True)
    parser.add_argument("--preflight", type=pathlib.Path, required=True)
    parser.add_argument("--failed-preflight", type=pathlib.Path, required=True)
    parser.add_argument("--manifest", type=pathlib.Path, required=True)
    parser.add_argument("--clearance", type=pathlib.Path, required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    episode = args.attempt / "episode"
    frozen = summarize(args.attempt, args.output / "analysis_77002", args.manifest)
    resets, bindings = bind_reset_maps(episode)
    evaluations = [json.loads(s) for s in (episode / "ours_endgame_evaluations.jsonl").read_text().splitlines()]
    config_path = pathlib.Path(__file__).with_name("config") / "bookstore_multistart_starts.json"
    config = read(config_path)
    spawn_path = args.attempt.parent / (args.attempt.name + ".spawn_override_manifest.json")
    spawn = read(spawn_path)
    clearance = read(args.clearance)
    benchmark = (episode / "benchmark.log").read_text()
    match = re.search(r"spawn_robot\.launch\.py started .*world=bookstore, x=([-+\d.eE]+), y=([-+\d.eE]+), z=([-+\d.eE]+), yaw=([-+\d.eE]+)", benchmark)
    actual = list(map(float, match.groups())) if match else None
    intended = [config["starts"]["S1"][k] for k in
                ("world_x_m", "world_y_m", "world_z_m", "world_yaw_rad")]
    start_ok = bool(actual and all(abs(a - b) < 1e-9 for a, b in zip(actual, intended)) and
                    "Entity creation successful." in benchmark and
                    spawn["start_name"] == "S1" and spawn["configuration_sha256"] == digest(config_path) and
                    spawn["start"] == config["starts"]["S1"] and clearance["starts"]["S1"]["pass"])
    readback = read(episode / "prestart_parameter_readback.json")
    audit = read(episode / "prestart_start_gate_audit.json")
    fingerprint = read(args.attempt / "runtime_environment_fingerprint.json")
    deployment = read(args.manifest)
    normal = frozen["episode_completion"]["termination_reason"] == "FRONTIER_EXHAUSTED"
    cleanup = frozen["application_cleanup"] and frozen["navigation_all_terminal"]
    active_start = [e for e in read(episode / "runtime_stop_timeline.json")["events"]
                    if e["kind"] == "START_RESPONSE" and e.get("accepted") is True]
    gates = {
        "start_model_clearance_and_spawn": start_ok,
        "readiness_initial": read(episode / "environment_readiness.json")["status"] == "PASS",
        "readiness_stable": read(episode / "environment_readiness_stable.json")["status"] == "PASS",
        "persistent_lifecycle": read(episode / "persistent_lifecycle_gate_validation.json")["status"] == "PASS",
        "prestart_parameter_gate": readback["status"] == "PASS" and audit["gate_status"] == "PASS" and
          audit["readback_preceded_start"] and audit["authorization_preceded_start"],
        "mode_shadow": parameter_value(readback, "/frontier_explorer", "ours_endgame_policy_mode") == "shadow",
        "ours_strategy": parameter_value(readback, "/frontier_explorer", "tag_ch2_selection_strategy") == "two_stage_ours",
        "lightweight_enabled": parameter_value(readback, "/tag_ch2_online_decision_node", "lightweight_raw_cost_currency_enabled") is True,
        "budget_frozen": all([
          parameter_value(readback, "/tag_ch2_online_decision_node", "max_candidates") == 12,
          parameter_value(readback, "/tag_ch2_online_decision_node", "planning_horizon") == 8,
          parameter_value(readback, "/tag_ch2_online_decision_node", "query_budget") == 3,
          parameter_value(readback, "/tag_ch2_online_decision_node", "dp_budget") == 32,
          parameter_value(readback, "/tag_ch2_online_decision_node", "phase1_alpha") == 0.4,
          parameter_value(readback, "/frontier_explorer", "ours_endgame_progress_window_s") == 30.0]),
        "identity": fingerprint["algorithm_runtime_sha"] == deployment["algorithm_source_sha"] and
          fingerprint["explorer_runtime_sha"] == deployment["explorer_source_sha"] and
          fingerprint["fingerprint_capture_status"] == "PASS",
        "one_start": len(active_start) == 1,
        "natural_completion": normal and frozen["episode_completion"]["episode_complete"] and
          frozen["episode_completion"]["return_success"],
        "metric_admission": read(episode / "metrics/episode_metric_admission.json")["metric_admission_status"] == "PASS",
        "all_action_terminals_and_cleanup": cleanup,
        "evaluation_map_binding": bool(frozen["frozen_map_bindings"]) and
          all(x["status"] == "PASS" for x in frozen["frozen_map_bindings"]),
        "reset_map_binding": bool(bindings) and all(x["status"] == "PASS" for x in bindings),
        "preflight_77006": read(args.preflight / "episode/preflight_result.json")["preflight"] == "PASS" and
          "run_exit=0 remove_exit=0 absent_exit=1" in pathlib.Path(str(args.preflight) + ".cleanup.txt").read_text(),
    }
    if not all(gates.values()):
        raise SystemExit("MULTISTART_S1_A_EVIDENCE_GATE_FAILED: " +
                         ",".join(k for k, v in gates.items() if not v))
    reset_rows = [{"map_generation": r["map_generation"], "map_stamp_ns": r["map_stamp_ns"],
                   "reason": r["reason"], "dt_s": r["dt_s"],
                   "origin_delta_cells_x": r["origin_delta_cells_x"],
                   "origin_delta_cells_y": r["origin_delta_cells_y"],
                   "previous_window_s": r["previous_window_s"],
                   "previous_samples": r["previous_samples"],
                   "map_file": r["map_file"], "binding_status": b["status"],
                   "map_sha256": b["sha256"]} for r, b in zip(resets, bindings)]
    write_rows(args.output / "TAG_CH2_E2_ENDGAME_MULTI_START_RESETS.csv", reset_rows)
    gain_rows = []
    for evaluation in evaluations:
        if not evaluation["A"]:
            continue
        snapshot = read(episode / evaluation["frozen_map_file"])
        for candidate in evaluation["candidates"]:
            gain_rows.append({"decision_id": evaluation["prospective_decision_id"],
                              "map_generation": evaluation["map_generation"],
                              "source_index": candidate["source_index"],
                              "goal_x": candidate["x"], "goal_y": candidate["y"],
                              "goal_raw_occupancy": map_cost(snapshot, candidate["x"], candidate["y"]),
                              "goal_global_cost": candidate["global_endpoint_cost"],
                              "observation_x": candidate["gain_observation_x"],
                              "observation_y": candidate["gain_observation_y"],
                              "observation_raw_occupancy": map_cost(
                                  snapshot, candidate["gain_observation_x"],
                                  candidate["gain_observation_y"]),
                              "gain_m": candidate["predicted_visible_reveal_m"],
                              "gain_status": candidate["gain_status"],
                              "distance_m": candidate["euclidean_distance_m"],
                              "unknown_status": candidate["unknown_status"]})
    write_rows(args.output / "TAG_CH2_E2_ENDGAME_MULTI_START_CANDIDATE_GAIN.csv", gain_rows)
    metrics = frozen["metrics"]
    max_window = max(e["window_s"] for e in evaluations)
    max_pre_reset_window = max(r["previous_window_s"] for r in resets)
    reset_counts = dict(Counter(r["reason"] for r in resets))
    gain_valid = sum(c["predicted_visible_reveal_m"] is not None
                     for e in evaluations for c in e["candidates"])
    alternative_gain = sum(c["gain_status"] == "ALTERNATE_KNOWN_FREE_OBSERVATION_ESTIMATE"
                           for e in evaluations for c in e["candidates"])
    few = [e for e in evaluations if e["A"]]
    stop_gate = (max_window < 30 and max_pre_reset_window < 30 and
                 reset_counts.get("MAP_ORIGIN_NON_CELL_SHIFT", 0) > 0)
    if not stop_gate:
        raise SystemExit("S1_A_STOP_GATE_NEEDS_INDEPENDENT_REVIEW")
    run = {
        "run": "S1-A", "run_id": "77002", "start": "S1", "policy_mode": "shadow",
        "status": "COMPLETE_NATURAL_NO_SHADOW_STOP_ADVICE",
        "evidence_root": str(args.attempt), "gates": gates,
        "actual_spawn": actual, "start_clearance_m": clearance["starts"]["S1"]["nearest_collision_box_distance_m"],
        "start_confirmed_count": len(active_start), "explorer_evaluations": len(evaluations),
        "few_candidate_evaluations": len(few), "A_to_E_true_counts": frozen["conditions_true_counts"],
        "eligible_recommendations": sum(e["eligible"] for e in evaluations),
        "gain_available_candidate_count": gain_valid,
        "alternate_known_free_gain_count": alternative_gain,
        "progress_reset_count": len(resets), "progress_reset_reasons": reset_counts,
        "max_evaluated_window_s": max_window, "max_pre_reset_window_s": max_pre_reset_window,
        "phase1_queries": frozen["query_phases"].get("PHASE1", 0),
        "phase2_queries": frozen["query_phases"].get("PHASE2", 0),
        "risk_sensitivity_selected_edges": frozen["phase2_risk_sensitivity_selected_edges"],
        "decision_count": frozen["decision_count"], "lightweight_outputs": frozen["lightweight_outputs"],
        "matrix_updates": sum(x["matrix_update_count"] for x in read(episode / "decision_navigation_closure_summary.json")["decisions"]),
        "working_matrix_final_decisions": sum(x["final_adopted_dp_matrix_kind"] == "WORKING"
                                              for x in read(episode / "decision_navigation_closure_summary.json")["decisions"]),
        "frontier_nav_goals": len(frozen["navigation_terminal_counts"]) and sum(
          int(count) for status, count in frozen["navigation_terminal_counts"].items() if status != "4"),
        "nav_terminal_counts": frozen["navigation_terminal_counts"],
        "explore_time_s": metrics["explore_time_s"], "return_time_s": metrics["return_time_s"],
        "total_time_s": metrics["total_time_s"],
        "explore_distance_m": metrics["explore_distance_m"],
        "return_distance_m": metrics["return_distance_m"],
        "total_distance_m": metrics["total_distance_m"],
        "return_succeeded": True, "stop_cleanup_confirmed": cleanup,
        "coverage_status": "COVERAGE_NOT_VERIFIED",
        "known_area_in_current_map_m2": frozen["map_state"]["known_area_m2"],
        "unknown_area_in_current_map_m2": frozen["map_state"]["unknown_within_current_map_m2"],
        "all_reset_maps_bound": all(x["status"] == "PASS" for x in bindings),
    }
    plans = [("S1-A", "S1", "shadow"), ("S1-B", "S1", "active"),
             ("S2-A", "S2", "shadow"), ("S2-B", "S2", "active")]
    rows = []
    for label, start, mode in plans:
        if label == "S1-A":
            rows.append({"run": label, "start": start, "mode": mode, "status": run["status"],
                         "time_s": run["total_time_s"], "distance_m": run["total_distance_m"],
                         "coverage": "COVERAGE_NOT_VERIFIED", "shadow_advice_count": 0,
                         "active_trigger_count": "NOT_APPLICABLE", "paired_delta_time_s": "NOT_AVAILABLE",
                         "paired_delta_distance_m": "NOT_AVAILABLE", "paired_delta_coverage": "NOT_AVAILABLE"})
        else:
            rows.append({"run": label, "start": start, "mode": mode, "status": "NOT_RUN_STOP_AFTER_S1_A_CORE_ISSUE",
                         "time_s": "NOT_RUN", "distance_m": "NOT_RUN", "coverage": "NOT_RUN",
                         "shadow_advice_count": "NOT_RUN", "active_trigger_count": "NOT_RUN",
                         "paired_delta_time_s": "NOT_AVAILABLE", "paired_delta_distance_m": "NOT_AVAILABLE",
                         "paired_delta_coverage": "NOT_AVAILABLE"})
    comparison = args.output / "TAG_CH2_E2_ENDGAME_MULTI_START_COMPARISON.csv"
    write_rows(comparison, rows)
    manifest = {
        "schema": "tag_ch2_endgame_multistart_episode_manifest_v1",
        "runtime_algorithm_sha": deployment["algorithm_source_sha"],
        "runtime_explorer_sha": deployment["explorer_source_sha"],
        "image_id": config["benchmark_image_id"],
        "start_config_sha256": digest(config_path),
        "preflight_failed_77001": {"status": "FAIL_CAPTURE_ROOT_PRECREATED", "evidence": str(args.failed_preflight),
                                   "benchmark_starts": 0, "explorer_starts": 0},
        "preflight_77006": {"status": "PASS", "evidence": str(args.preflight),
                            "benchmark_starts": 0, "explorer_starts": 0},
        "episodes": [run] + [{"run": label, "start": start, "policy_mode": mode,
                              "status": "NOT_RUN_STOP_AFTER_S1_A_CORE_ISSUE"}
                             for label, start, mode in plans[1:]],
        "reset_map_bindings": bindings,
        "evaluation_map_bindings": frozen["frozen_map_bindings"],
        "decision_evidence_dir": str(args.output / "analysis_77002"),
        "raw_reset_log_sha256": digest(episode / "ours_endgame_progress_resets.jsonl"),
        "raw_evaluation_log_sha256": digest(episode / "ours_endgame_evaluations.jsonl"),
    }
    result = {"schema": "tag_ch2_endgame_multistart_result_v1",
              "task": "TAG_CH2-E2-ENDGAME-MULTI-START-BOOKSTORE-VALIDATION",
              "delivery_scope": "CONDITIONAL_STOP_GATE_CLOSEOUT",
              "method_validation": "INCOMPLETE_PROGRESS_CONTINUITY_BLOCKED",
              "result_classification": "MULTISTART_VALIDATION_STOPPED_AFTER_S1_A",
              "bookstore_start_count": 1, "explorer_start_count": 1,
              "episode_count": 1, "active_episode_count": 0,
              "stop_remaining_reason": "S1_A_PROGRESS_WINDOW_SYSTEMATIC_NON_CELL_ORIGIN_RESET",
              "progress_window_s_frozen": 30.0, "s1_a": run,
              "S1_B": "NOT_RUN", "S2_A": "NOT_RUN", "S2_B": "NOT_RUN",
              "early_stop_observed": False, "paired_benefit_verified": False,
              "coverage_status": "COVERAGE_NOT_VERIFIED",
              "formal_experiment_admission": "NOT_GRANTED",
              "evidence_gate_status": "PASS",
              "historical_76002_reset_reason": "NOT_DETERMINABLE_PER_UPDATE_FROM_HISTORICAL_EVIDENCE",
              "new_77002_reset_reason": reset_counts}
    (args.output / "TAG_CH2_E2_ENDGAME_MULTI_START_EPISODE_MANIFEST.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    (args.output / "TAG_CH2_E2_ENDGAME_MULTI_START_RESULT.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"result": result["result_classification"], "reset_reasons": reset_counts,
                      "gates": gates}, indent=2))


if __name__ == "__main__":
    main()
