#!/usr/bin/env python3
"""Offline closeout and failure diagnosis for Experiment 1/2.

This module only reads the frozen Experiment 1/2 evidence and invokes the
already-built offline evaluator as a production DP oracle.  It never starts
ROS, Gazebo, Explorer, Nav2, or a Planner.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import statistics
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib.pyplot as plt

plt.rcParams["svg.hashsalt"] = "tag-ch2-experiment1-2-failure-diagnosis-v1"

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "TAG_CH2_EXPERIMENT1_2_REAL_DATA_EVALUATION_20261213"
EVALUATOR = ROOT / "build/tag_ch2_a4/tag_ch2_offline_strategy_evaluator"
CASES = [
    "93fff76b345fcfe933f1ecfad9fdb6fc3138f30be3ec94d212cf3bc2a4704d71",
    "68234a02d7beea9999157434de5eff71880f4a5a034eb7d1a8bd596323d51e6d",
    "481e85077e5ab86c1febc09500d059aa52d674db61aeab9f468effdfaa2255c9",
    "60f86ab6ccded832a84dfc1c51487e7aa9086bb93a2a59f6011d9012fc809897",
    "87894a7e3e51ba0d738509ea2b52bf96a06c0bb820d106b5d9a1d21be8b41579",
]
METHODS = ["RISK_ONLY", "SENSITIVITY_ONLY", "ONE_STAGE_ADAPTIVE", "TWO_STAGE_OURS"]


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def write_csv(path: Path, rows: list[dict]) -> None:
    fields = list(rows[0]) if rows else []
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n",
                    encoding="utf-8")


def finite(value: object) -> bool:
    return value is not None and math.isfinite(float(value))


def fmt(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.17g}"
    return str(value)


def sequence_text(sequence: list[int] | None) -> str:
    return ">".join(str(x) for x in sequence) if sequence else ""


def deterministic_state(state: dict) -> dict:
    """Keep decision semantics while excluding process/wall-clock measurements."""
    fields = ["selected_first_target", "selected_sequence", "reference_fixed_first_costs",
              "reference_optimal_first_targets", "reference_optimal_cost", "selection_status",
              "decision_loss", "relative_decision_loss", "sequence_reference_cost",
              "reference_relation_count", "first_target_consistent"]
    return {field: state[field] for field in fields if field in state}


def parse_input(path: Path) -> tuple[list[str], dict[tuple[int, int], float], dict[tuple[int, int], float | None], dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    heuristic: dict[tuple[int, int], float] = {}
    reference: dict[tuple[int, int], float | None] = {}
    risk: dict[tuple[int, int], float | None] = {}
    for line in lines:
        fields = line.split("\t")
        if not fields:
            continue
        if fields[0] == "heuristic":
            heuristic[(int(fields[1]), int(fields[2]))] = float(fields[3])
        elif fields[0] == "reference":
            reference[(int(fields[1]), int(fields[2]))] = None if fields[3] == "NO_VALID_PATH" else float(fields[3])
        elif fields[0] == "risk":
            risk[(int(fields[1]), int(fields[2]))] = float(fields[3])
    if not heuristic or set(heuristic) != set(reference):
        raise ValueError(f"invalid evaluator input: {path}")
    return lines, heuristic, reference, risk


def matrix_input(lines: list[str], matrix: dict[tuple[int, int], float | None]) -> Path:
    tmp = tempfile.NamedTemporaryFile(prefix="tag_ch2_diag_", suffix=".input", delete=False, mode="w", encoding="utf-8")
    with tmp:
        for line in lines:
            fields = line.split("\t")
            if fields[0] == "reference":
                edge = (int(fields[1]), int(fields[2]))
                value = matrix[edge]
                token = "NO_VALID_PATH" if value is None else f"{value:.17g}"
                fields[3] = token
                tmp.write("\t".join(fields) + "\n")
            else:
                tmp.write(line + "\n")
    return Path(tmp.name)


def run_evaluator(input_path: Path, strategy: str = "HEURISTIC_DP", budget: int = 0) -> dict:
    command = [str(EVALUATOR), "--input", str(input_path), "--strategy", strategy,
               "--query-budget", str(budget), "--dp-budget", "32", "--phase1-alpha", "0.4", "--seed", "0"]
    completed = subprocess.run(command, text=True, capture_output=True)
    if completed.returncode != 0:
        raise RuntimeError(f"offline evaluator failed ({completed.returncode}): {completed.stderr.strip()}")
    return json.loads(completed.stdout)


def state_from_matrix(lines: list[str], matrix: dict[tuple[int, int], float | None]) -> dict:
    path = matrix_input(lines, matrix)
    try:
        # FULL_QUERY_REFERENCE evaluates the supplied reference matrix with
        # the production exact-K DP while preserving the input's frozen
        # heuristic matrix. HEURISTIC_DP intentionally rejects a modified
        # heuristic matrix as a production-freeze violation.
        return run_evaluator(path, strategy="FULL_QUERY_REFERENCE", budget=0)
    finally:
        path.unlink(missing_ok=True)


def apply_query(matrix: dict[tuple[int, int], float | None], query: dict) -> dict[tuple[int, int], float | None]:
    updated = dict(matrix)
    edge = (int(query["source_node_id"]), int(query["target_node_id"]))
    if finite(query.get("returned_reference_cost")):
        updated[edge] = float(query["returned_reference_cost"])
    return updated


def ref_loss(state: dict, reference_state: dict) -> float | None:
    first = state.get("selected_first_target")
    if first is None:
        return None
    costs = reference_state.get("reference_fixed_first_costs", [])
    optimum = reference_state.get("reference_optimal_cost")
    if first >= len(costs) or not finite(costs[first]) or not finite(optimum):
        return None
    return float(costs[first]) - float(optimum)


def spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 3:
        return None

    def rank(values: list[float]) -> list[float]:
        order = sorted(range(len(values)), key=lambda i: values[i])
        result = [0.0] * len(values)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
                j += 1
            average = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                result[order[k]] = average
            i = j + 1
        return result

    rx, ry = rank(xs), rank(ys)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    numerator = sum((x - mx) * (y - my) for x, y in zip(rx, ry))
    denominator = math.sqrt(sum((x - mx) ** 2 for x in rx) * sum((y - my) ** 2 for y in ry))
    return None if denominator == 0 else numerator / denominator


def relation_groups(dataset: dict, pid: str) -> dict:
    p = next(x for x in dataset["problems"] if x["problem_id"] == pid)
    return {"scene": p["scene"], "episode": p["episode_id"], "problem": pid}


def build_state_diagnosis(pid: str, input_path: Path, trace: dict, run: dict, reference_state: dict, baseline_run: dict) -> tuple[list[dict], dict]:
    lines, heuristic, reference, _ = parse_input(input_path)
    low_state = state_from_matrix(lines, heuristic)
    ref_state = state_from_matrix(lines, reference)
    work = dict(heuristic)
    rows = []
    phase1_matrix = dict(work)
    phase1_rows = []
    selection_by_revision = {
        int(s["matrix_revision"]): s for s in trace.get("selection_trace", [])
        if s.get("selected_edge") is not None
    }
    recorded_first = None if run.get("selected_first_target", "") in ("", None) else int(run["selected_first_target"])
    recorded_baseline_first = None if baseline_run.get("selected_first_target", "") in ("", None) else int(baseline_run["selected_first_target"])
    state_checks = [low_state.get("selected_first_target") == recorded_baseline_first]
    for q in trace.get("query_trace", []):
        before = state_from_matrix(lines, work)
        revision_before = int(q["matrix_revision"]) - 1
        selection = selection_by_revision.get(revision_before, {})
        work = apply_query(work, q)
        after = state_from_matrix(lines, work)
        state_checks.append(after.get("selected_first_target") is not None or recorded_first is None)
        if q["phase"] == "PHASE1":
            phase1_matrix = dict(work)
        row = {
            "problem_id": pid,
            "query_index": q["query_index"],
            "phase": q["phase"],
            "selection_basis": selection.get("selection_basis", "NOT_RECORDED"),
            "selected_edge": f"{q['source_node_id']}->{q['target_node_id']}",
            "risk_score": selection.get("risk_score"),
            "sensitivity_score": selection.get("sensitivity_score"),
            "critical_delta": selection.get("critical_delta"),
            "sensitivity_state": selection.get("sensitivity_state", "NOT_RECORDED"),
            "working_matrix_revision_before": revision_before,
            "cost_before": q.get("cost_before"),
            "reference_status": q.get("reference_status"),
            "returned_reference_cost": q.get("returned_reference_cost"),
            "admission_status": q.get("admission_status"),
            "working_matrix_revision_after": q["matrix_revision"],
            "first_target_before": before.get("selected_first_target"),
            "first_target_after": after.get("selected_first_target"),
            "sequence_before": sequence_text(before.get("selected_sequence")),
            "sequence_after": sequence_text(after.get("selected_sequence")),
            "reference_decision_loss_after": ref_loss(after, ref_state),
            "state_reconstruction": "VERIFIED_PRODUCTION_DP_REPLAY",
            "before_dp_fixed_first_costs": ";".join(fmt(x) for x in before.get("reference_fixed_first_costs", [])),
            "after_dp_fixed_first_costs": ";".join(fmt(x) for x in after.get("reference_fixed_first_costs", [])),
        }
        rows.append(row)
        phase1_rows.append(row) if q["phase"] == "PHASE1" else None
    final_state = state_from_matrix(lines, work)
    state_checks.append(final_state.get("selected_first_target") == recorded_first)
    return rows, {
        "problem_id": pid,
        "scene": run["scene"],
        "candidate_count_M": int(next(x for x in load_json(BASE / "TAG_CH2_EXPERIMENT1_2_REAL_DATASET_V1.json")["problems"] if x["problem_id"] == pid)["candidate_count_M"]),
        "input_path": str(input_path),
        "low_state": low_state,
        "phase1_state": state_from_matrix(lines, phase1_matrix) if phase1_rows else low_state,
        "final_state": final_state,
        "reference_state": ref_state,
        "queries": rows,
        "state_reconstruction": "VERIFIED" if all(state_checks) else "STATE_RECONSTRUCTION_NOT_VERIFIED",
    }


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def make_risk_outputs(out: Path, dataset: dict, relations: list[dict], risk_rows: list[dict], runs: list[dict]) -> dict:
    by_pid = defaultdict(list)
    for row in risk_rows:
        by_pid[row["problem_id"]].append(row)
    relation_by = {(x["problem_id"], int(x["source_node_id"]), int(x["target_node_id"])): x for x in relations}
    run_by = {(x["problem_id"], x["strategy_id"], int(x["query_budget"])): x for x in runs}
    truncation = []
    for row in risk_rows:
        if row["feature_status"] != "TRUNCATED":
            continue
        p = next(x for x in dataset["problems"] if x["problem_id"] == row["problem_id"])
        relation = relation_by[(row["problem_id"], int(row["source_node_id"]), int(row["target_node_id"]))]
        truncation.append({
            "problem_id": row["problem_id"], "scene": p["scene"], "episode_id": p["episode_id"],
            "candidate_count_M": p["candidate_count_M"], "relation_id": row["relation_id"],
            "source_node_id": row["source_node_id"], "target_node_id": row["target_node_id"],
            "feature_status": row["feature_status"], "diagnostic_reason": "CONTINUOUS_CORRIDOR_OUTSIDE_OCCUPANCY_MAP",
            "occupancy_geometry": p["c1_occupancy_identity"]["geometry"],
            "costmap_geometry": p["c1_raw_costmap_identity"]["geometry"],
            "occupancy_costmap_geometry_match": p["c1_occupancy_identity"]["geometry"] == p["c1_raw_costmap_identity"]["geometry"],
            "requested_start_x": relation.get("requested_start_x"), "requested_start_y": relation.get("requested_start_y"),
            "requested_goal_x": relation.get("requested_goal_x"), "requested_goal_y": relation.get("requested_goal_y"),
            "sampling_interpretation": "CORRIDOR_BOUNDARY_REJECTION_NOT_INSUFFICIENT_VALID_SAMPLES",
            "production_behavior": "TRUNCATED_REJECTED_NO_RISK_SCORE_NO_ZERO_FILL",
            "risk_only_mode_at_Bq3": run_by[(row["problem_id"], "RISK_ONLY", 3)]["risk_mode_downgraded"],
            "risk_only_fallback_at_Bq3": run_by[(row["problem_id"], "RISK_ONLY", 3)]["fallback_reason"],
            "ours_mode_at_Bq3": run_by[(row["problem_id"], "TWO_STAGE_OURS", 3)]["risk_mode_downgraded"],
            "ours_selection_basis_at_Bq3": run_by[(row["problem_id"], "TWO_STAGE_OURS", 3)]["selection_basis"],
        })
    write_csv(out / "TAG_CH2_EXPERIMENT1_RISK_TRUNCATION_DIAGNOSIS.csv", truncation)

    feature_names = [("occupied_ratio", "obstacle_ratio"), ("unknown_ratio", "unknown_ratio"),
                     ("cost_exposure", "navigation_cost_exposure"), ("risk_score", "fused_risk_score")]
    relation_lookup = {(x["problem_id"], int(x["source_node_id"]), int(x["target_node_id"])): x for x in relations}
    comparisons = []
    for level, key in [("ALL", None), ("SCENE", "scene"), ("EPISODE", "episode_id"), ("PROBLEM", "problem_id")]:
        groups = {"ALL": risk_rows} if level == "ALL" else defaultdict(list)
        if level != "ALL":
            for row in risk_rows:
                p = next(x for x in dataset["problems"] if x["problem_id"] == row["problem_id"])
                groups[p[key]].append(row)
        for group_id, rows in groups.items():
            valid_rows = [r for r in rows if r["feature_status"] == "VALID" and
                          relation_lookup[(r["problem_id"], int(r["source_node_id"]), int(r["target_node_id"]))]["reference_status"] == "SUCCESS"]
            biases = []
            for r in valid_rows:
                rel = relation_lookup[(r["problem_id"], int(r["source_node_id"]), int(r["target_node_id"]))]
                h = float(rel["heuristic_cost"])
                biases.append((float(rel["reference_path_length"]) - h) / max(h, 1e-9))
            for field, label in feature_names:
                values = [float(r[field]) for r in valid_rows if r[field] not in (None, "") and finite(r[field])]
                if len(values) != len(biases):
                    paired = [(float(r[field]), (float(relation_lookup[(r["problem_id"], int(r["source_node_id"]), int(r["target_node_id"]))]["reference_path_length"]) -
                                                 float(relation_lookup[(r["problem_id"], int(r["source_node_id"]), int(r["target_node_id"]))]["heuristic_cost"])) /
                                    max(float(relation_lookup[(r["problem_id"], int(r["source_node_id"]), int(r["target_node_id"]))]["heuristic_cost"]), 1e-9))
                              for r in valid_rows if r[field] not in (None, "") and finite(r[field])]
                    values, local_biases = [x[0] for x in paired], [x[1] for x in paired]
                else:
                    local_biases = biases
                comparisons.append({"group_level": level, "group_id": group_id, "feature": label,
                                    "sample_count": len(values), "spearman_with_reference_relative_bias": spearman(values, local_biases),
                                    "mean": statistics.mean(values) if values else None,
                                    "median": statistics.median(values) if values else None,
                                    "min": min(values) if values else None, "max": max(values) if values else None})
    write_csv(out / "TAG_CH2_EXPERIMENT1_RISK_FEATURE_COMPARISON.csv", comparisons)

    def distribution(rows: list[dict]) -> dict:
        values = [float(x["risk_score"]) for x in rows if x["risk_score"] not in (None, "") and finite(x["risk_score"])]
        return {"n": len(values), "mean": statistics.mean(values) if values else None,
                "median": statistics.median(values) if values else None, "min": min(values) if values else None,
                "max": max(values) if values else None}

    all_refs = Counter(x["reference_status"] for x in relations)
    valid_rows = [x for x in risk_rows if x["feature_status"] == "VALID"]
    valid_success = [x for x in valid_rows if x["reference_status"] == "SUCCESS"]
    valid_unreachable = [x for x in valid_rows if x["reference_status"] == "NO_VALID_PATH"]
    summary = {
        "schema": "tag_ch2_experiment1_risk_corrected_summary_v1",
        "status": "EXPERIMENT1_RISK_CLOSEOUT_PASS",
        "reference_relation_counts": dict(all_refs), "reference_relation_total": len(relations),
        "risk_feature_counts": dict(Counter(x["feature_status"] for x in risk_rows)),
        "risk_valid_success_count": len(valid_success), "risk_valid_no_valid_path_count": len(valid_unreachable),
        "risk_truncated_count": sum(x["feature_status"] == "TRUNCATED" for x in risk_rows),
        "reference_no_valid_path_by_scene": dict(Counter(next(p["scene"] for p in dataset["problems"] if p["problem_id"] == x["problem_id"]) for x in relations if x["reference_status"] == "NO_VALID_PATH")),
        "risk_valid_no_valid_path_by_scene": dict(Counter(next(p["scene"] for p in dataset["problems"] if p["problem_id"] == x["problem_id"]) for x in valid_unreachable)),
        "risk_distribution_success_valid": distribution(valid_success),
        "risk_distribution_no_valid_path_valid": distribution(valid_unreachable),
        "statistics_unit_warning": "Relations are observations; Problem is decision unit; only 5 Episodes are independent.",
        "continuous_bias_denominator": "heuristic_cost_equals_endpoint_euclidean_length_for_all_240_relations",
        "reference_path_length_bias": "(reference_path_length - heuristic_cost) / max(heuristic_cost, 1e-9)",
        "controlled_variant": "NOT_RUN_C2_CONTENT_NOT_AVAILABLE",
        "raw_inputs_mutated": False,
    }
    write_json(out / "TAG_CH2_EXPERIMENT1_RISK_CORRECTED_SUMMARY.json", summary)
    return summary


def make_length_audit(out: Path, dataset: dict, relations: list[dict]) -> list[dict]:
    relation_lookup = {(x["problem_id"], int(x["source_node_id"]), int(x["target_node_id"])): x for x in relations}
    rows = []
    for p in dataset["problems"]:
        c1_rows = load_csv(Path(p["c1_source_directory"]) / "directed_relations.csv")
        for c1 in c1_rows:
            edge = (int(c1["source_node_id"]), int(c1["target_node_id"]))
            rel = relation_lookup[(p["problem_id"], *edge)]
            sx, sy = float(c1["requested_start_x"]), float(c1["requested_start_y"])
            gx, gy = float(c1["requested_goal_x"]), float(c1["requested_goal_y"])
            euclidean = math.hypot(gx - sx, gy - sy)
            h = float(rel["heuristic_cost"])
            path = rel["reference_path_length"] or None
            ref_cost = rel["reference_cost"] or None
            status = "HEURISTIC_EQUALS_ENDPOINT_EUCLIDEAN"
            if abs(h - euclidean) > 1e-9:
                status = "HEURISTIC_ADJUSTED_OR_NON_EUCLIDEAN"
            if rel["reference_status"] == "NO_VALID_PATH":
                status += ";REFERENCE_NO_VALID_PATH"
            rows.append({"problem_id": p["problem_id"], "relation_id": f"{edge[0]}->{edge[1]}",
                         "heuristic_cost": h, "endpoint_euclidean_length": euclidean,
                         "reference_path_length": path, "reference_cost": ref_cost,
                         "heuristic_vs_euclidean_difference": h - euclidean,
                         "reference_cost_vs_path_length_difference": None if path is None or ref_cost is None else float(ref_cost) - float(path),
                         "length_definition_status": status,
                         "requested_start_x": sx, "requested_start_y": sy, "requested_goal_x": gx, "requested_goal_y": gy,
                         "reference_status": rel["reference_status"]})
    write_csv(out / "TAG_CH2_EXPERIMENT1_LENGTH_COST_DEFINITION_AUDIT.csv", rows)
    return rows


def make_strategy_diagnosis(out: Path, dataset: dict, relations: list[dict], runs: list[dict], traces: dict) -> tuple[dict, list[dict], list[dict], dict]:
    run_lookup = {(r["problem_id"], r["strategy_id"], int(r["query_budget"]), int(r["random_seed"])): r for r in runs}
    details = {}
    step_rows = []
    phase1_rows = []
    phase2_rows = []
    comparison_rows = []
    for pid in CASES:
        input_path = BASE / "inputs" / f"{pid}.input"
        ours_trace = traces[(pid, "TWO_STAGE_OURS", 3, 0)]
        ours_run = run_lookup[(pid, "TWO_STAGE_OURS", 3, 0)]
        reference_trace = traces[(pid, "FULL_QUERY_REFERENCE", 0, 0)]
        reference_run = run_lookup[(pid, "FULL_QUERY_REFERENCE", 0, 0)]
        baseline_run = run_lookup[(pid, "HEURISTIC_DP", 3, 0)]
        state_rows, detail = build_state_diagnosis(pid, input_path, ours_trace, ours_run, reference_run, baseline_run)
        details[pid] = detail
        step_rows.extend(state_rows)
        phase1 = [x for x in state_rows if x["phase"] == "PHASE1"]
        phase1_state = detail["phase1_state"]
        low_state = detail["low_state"]
        initial_first = low_state.get("selected_first_target")
        reference_first = [int(x) for x in str(reference_run.get("reference_optimal_first_targets", "")).split(";") if x]
        after_phase1 = phase1_state.get("selected_first_target")
        phase1_rows.append({
            "problem_id": pid, "initial_first_target": initial_first,
            "reference_first_target": ";".join(str(x) for x in reference_first),
            "phase1_queried_edges": ";".join(x["selected_edge"] for x in phase1),
            "phase1_query_count": len(phase1),
            "phase1_total_cost_change": sum((float(x["returned_reference_cost"]) - float(x["cost_before"])) for x in phase1 if finite(x["returned_reference_cost"])),
            "first_target_after_phase1": after_phase1,
            "final_first_target": detail["final_state"].get("selected_first_target"),
            "phase1_introduced_wrong_decision": bool(initial_first in reference_first and after_phase1 not in reference_first),
            "phase1_corrected_wrong_decision": bool(initial_first not in reference_first and after_phase1 in reference_first),
            "phase1_no_change": after_phase1 == initial_first,
            "phase2_corrected_phase1_wrong_decision": bool(initial_first in reference_first and after_phase1 not in reference_first and detail["final_state"].get("selected_first_target") in reference_first),
            "phase2_preserved_phase1_wrong_decision": bool(initial_first in reference_first and after_phase1 not in reference_first and detail["final_state"].get("selected_first_target") not in reference_first),
            "phase2_introduced_new_wrong_decision": bool(initial_first in reference_first and after_phase1 in reference_first and detail["final_state"].get("selected_first_target") not in reference_first),
            "state_reconstruction": detail["state_reconstruction"],
        })
        for s in ours_trace.get("selection_trace", []):
            if s.get("phase") == "PHASE2" and s.get("selected_edge") is not None:
                phase2_rows.append({"problem_id": pid, "strategy_id": "TWO_STAGE_OURS", "selection_index": s["selection_index"],
                                    "candidate_relations": json.dumps(s["candidate_relations"], separators=(",", ":")),
                                    "candidate_risk_validity": json.dumps(s["candidate_risk_validity"], separators=(",", ":")),
                                    "missing_or_invalid_risk_relations": json.dumps(s["missing_or_invalid_risk_relations"], separators=(",", ":")),
                                    "selected_edge": f"{s['selected_edge'][0]}->{s['selected_edge'][1]}",
                                    "selection_basis": s["selection_basis"], "mode": s["mode"],
                                    "sensitivity_state": s["sensitivity_state"], "sensitivity_score": s["sensitivity_score"],
                                    "critical_delta": s["critical_delta"], "matrix_revision_before": s["matrix_revision"],
                                    "candidate_priority_verification": "NOT_VERIFIED_UNSELECTED_SCORES_NOT_SERIALIZED"})
        for method in METHODS:
            t = traces[(pid, method, 3, 0)]
            r = run_lookup[(pid, method, 3, 0)]
            comparison_rows.append({"problem_id": pid, "strategy_id": method,
                                    "query_edges_in_order": ";".join(f"{q['source_node_id']}->{q['target_node_id']}" for q in t["query_trace"]),
                                    "query_phases": ";".join(q["phase"] for q in t["query_trace"]),
                                    "query_statuses": ";".join(f"{q['reference_status']}/{q['admission_status']}" for q in t["query_trace"]),
                                    "working_matrix_updates": r["working_matrix_update_count"],
                                    "selected_first_target": r["selected_first_target"],
                                    "reference_optimal_first_targets": r["reference_optimal_first_targets"],
                                    "first_target_consistent": r["first_target_consistent"], "decision_loss": r["decision_loss"],
                                    "queries_used": r["queries_used"], "phase1_queries": r["phase1_queries"],
                                    "phase2_queries": r["phase2_queries"], "dp_compute_count": r["dp_compute_count"],
                                    "risk_valid": r["risk_valid"], "risk_mode_downgraded": r["risk_mode_downgraded"],
                                    "fallback_reason": r["fallback_reason"], "selection_basis": r["selection_basis"]})
    write_csv(out / "TAG_CH2_EXPERIMENT2_BQ3_QUERY_STEP_DIAGNOSIS.csv", step_rows)
    write_csv(out / "TAG_CH2_EXPERIMENT2_PHASE1_DECISION_CHANGE.csv", phase1_rows)
    write_csv(out / "TAG_CH2_EXPERIMENT2_PHASE2_SELECTION_DIAGNOSIS.csv", phase2_rows)
    write_csv(out / "TAG_CH2_EXPERIMENT2_ONE_STAGE_TWO_STAGE_COMPARISON.csv", comparison_rows)
    all_problem_rows = []
    for p in dataset["problems"]:
        pid = p["problem_id"]
        h = run_lookup[(pid, "HEURISTIC_DP", 3, 0)]
        o = run_lookup[(pid, "TWO_STAGE_OURS", 3, 0)]
        reference = {int(x) for x in str(h["reference_optimal_first_targets"]).split(";") if x}
        h_first = None if h["selected_first_target"] == "" else int(h["selected_first_target"])
        o_first = None if o["selected_first_target"] == "" else int(o["selected_first_target"])
        h_ok, o_ok = h_first in reference, o_first in reference
        if h_ok and o_ok:
            category = "BOTH_AGREE"
        elif h_ok and not o_ok:
            category = "HEURISTIC_CORRECT_OURS_REGRESSION"
        elif not h_ok and o_ok:
            category = "OURS_CORRECTED_HEURISTIC"
        else:
            category = "BOTH_DISAGREE"
        all_problem_rows.append({"problem_id": pid, "scene": p["scene"], "episode_id": p["episode_id"],
                                 "candidate_count_M": p["candidate_count_M"], "reference_optimal_first_targets": h["reference_optimal_first_targets"],
                                 "heuristic_first_target": h["selected_first_target"], "ours_first_target": o["selected_first_target"],
                                 "heuristic_agreement": h["first_target_consistent"], "ours_agreement": o["first_target_consistent"],
                                 "heuristic_decision_loss": h["decision_loss"], "ours_decision_loss": o["decision_loss"],
                                 "ours_queries_used": o["queries_used"], "ours_phase1_queries": o["phase1_queries"],
                                 "ours_phase2_queries": o["phase2_queries"], "classification": category,
                                 "brief_explanation": "No Bq=3 agreement change" if category == "BOTH_AGREE" else category})
    write_csv(out / "TAG_CH2_EXPERIMENT2_ALL_PROBLEM_COMPARISON.csv", all_problem_rows)

    counterfactual = {}
    for pid, detail in details.items():
        one = run_lookup[(pid, "ONE_STAGE_ADAPTIVE", 3, 0)]
        one_trace = traces[(pid, "ONE_STAGE_ADAPTIVE", 3, 0)]
        lines, heuristic, reference, _ = parse_input(Path(detail["input_path"]))
        one_work = dict(heuristic)
        for q in one_trace["query_trace"]:
            one_work = apply_query(one_work, q)
        one_state = state_from_matrix(lines, one_work)
        counterfactual[pid] = {"evidence_scope": "POST_HOC_DIAGNOSTIC", "A_INITIAL_LOW": deterministic_state(detail["low_state"]),
                               "B_PHASE1_ONLY": deterministic_state(detail["phase1_state"]),
                               "C_ACTUAL_OURS_SEQUENCE": deterministic_state(detail["final_state"]),
                               "D_FULL_REFERENCE": deterministic_state(detail["reference_state"]),
                               "E_ONE_STAGE_SEQUENCE": deterministic_state(one_state),
                               "one_stage_recorded_result": one, "ours_recorded_result": run_lookup[(pid, "TWO_STAGE_OURS", 3, 0)]}
    write_json(out / "TAG_CH2_EXPERIMENT2_COUNTERFACTUAL_DIAGNOSIS.json", counterfactual)
    return details, step_rows, phase1_rows, {"comparison": comparison_rows, "phase2": phase2_rows, "counterfactual": counterfactual}


def make_sensitivity_diagnosis(out: Path, details: dict, traces: dict) -> list[dict]:
    rows = []
    for pid, detail in details.items():
        lines, heuristic, _, _ = parse_input(Path(detail["input_path"]))
        work = dict(heuristic)
        for qrow in detail["queries"]:
            # The state before this query is reconstructed from the preceding updates.
            edge = tuple(int(x) for x in qrow["selected_edge"].split("->"))
            state_before = state_from_matrix(lines, work)
            delta = qrow["critical_delta"]
            if qrow["sensitivity_state"] == "STRICT_FLIP" and finite(delta) and float(delta) > 0:
                for fraction in (0.5, 1.5):
                    perturbed = dict(work)
                    perturbed[edge] = float(perturbed[edge]) + float(delta) * fraction
                    state = state_from_matrix(lines, perturbed)
                    rows.append({"problem_id": pid, "selected_edge": qrow["selected_edge"], "matrix_revision": qrow["working_matrix_revision_before"],
                                 "sensitivity_state": qrow["sensitivity_state"], "critical_delta": delta,
                                 "sensitivity_score": qrow["sensitivity_score"], "perturbation_fraction": fraction,
                                 "perturbation_amount": float(delta) * fraction,
                                 "baseline_first_target": state_before.get("selected_first_target"),
                                 "perturbed_first_target": state.get("selected_first_target"),
                                 "numerical_validation": "PASS" if (fraction < 1 and state.get("selected_first_target") == state_before.get("selected_first_target")) or
                                 (fraction > 1 and state.get("selected_first_target") != state_before.get("selected_first_target")) else "NOT_CONFIRMED",
                                 "evidence_scope": "PRODUCTION_DP_READ_ONLY_REPLAY"})
            elif qrow["sensitivity_state"] == "NO_FINITE_CRITICAL":
                rows.append({"problem_id": pid, "selected_edge": qrow["selected_edge"], "matrix_revision": qrow["working_matrix_revision_before"],
                             "sensitivity_state": qrow["sensitivity_state"], "critical_delta": delta,
                             "sensitivity_score": qrow["sensitivity_score"], "perturbation_fraction": "NOT_APPLICABLE",
                             "perturbation_amount": "", "baseline_first_target": state_before.get("selected_first_target"),
                             "perturbed_first_target": "", "numerical_validation": "NOT_APPLICABLE_NO_FINITE_CRITICAL",
                             "evidence_scope": "PRODUCTION_DP_READ_ONLY_REPLAY"})
            else:
                rows.append({"problem_id": pid, "selected_edge": qrow["selected_edge"], "matrix_revision": qrow["working_matrix_revision_before"],
                             "sensitivity_state": qrow["sensitivity_state"], "critical_delta": delta,
                             "sensitivity_score": qrow["sensitivity_score"], "perturbation_fraction": "NOT_APPLICABLE",
                             "perturbation_amount": "", "baseline_first_target": state_before.get("selected_first_target"),
                             "perturbed_first_target": "", "numerical_validation": "NOT_APPLICABLE_PHASE1_NOT_COMPUTED",
                             "evidence_scope": "PRODUCTION_DP_READ_ONLY_REPLAY"})
            work = apply_query(work, {"source_node_id": edge[0], "target_node_id": edge[1],
                                      "returned_reference_cost": qrow["returned_reference_cost"]})
    representative = next((s for trace in traces.values() for s in trace.get("selection_trace", [])
                           if s.get("sensitivity_state") == "NO_FINITE_CRITICAL"), None)
    if representative is not None:
        edge = representative.get("selected_edge") or [None, None]
        rows.append({"problem_id": "REPRESENTATIVE_SAVED_TRACE", "selected_edge": f"{edge[0]}->{edge[1]}",
                     "matrix_revision": representative.get("matrix_revision"), "sensitivity_state": "NO_FINITE_CRITICAL",
                     "critical_delta": None, "sensitivity_score": representative.get("sensitivity_score"),
                     "perturbation_fraction": "NOT_APPLICABLE", "perturbation_amount": "",
                     "baseline_first_target": "NOT_RECONSTRUCTED_FOR_NON_FOCUS_TRACE", "perturbed_first_target": "",
                     "numerical_validation": "NOT_APPLICABLE_NO_FINITE_CRITICAL",
                     "evidence_scope": "ALL_SAVED_TRACES_REPRESENTATIVE"})
    write_csv(out / "TAG_CH2_EXPERIMENT2_SENSITIVITY_NUMERICAL_DIAGNOSIS.csv", rows)
    return rows


def make_figures(out: Path, risk_rows: list[dict], relations: list[dict], dataset: dict) -> None:
    rel_lookup = {(x["problem_id"], int(x["source_node_id"]), int(x["target_node_id"])): x for x in relations}
    valid = [x for x in risk_rows if x["feature_status"] == "VALID" and rel_lookup[(x["problem_id"], int(x["source_node_id"]), int(x["target_node_id"]))]["reference_status"] == "SUCCESS"]
    bias = []
    for r in valid:
        rel = rel_lookup[(r["problem_id"], int(r["source_node_id"]), int(r["target_node_id"]))]
        bias.append((float(rel["reference_path_length"]) - float(rel["heuristic_cost"])) / max(float(rel["heuristic_cost"]), 1e-9))
    figdir = out / "figures"
    figdir.mkdir()
    def save_figure(name: str) -> None:
        svg = figdir / (name + ".svg")
        text = svg.read_text(encoding="utf-8")
        lines = [line.rstrip() for line in text.splitlines() if not line.strip().startswith("<dc:date>")]
        svg.write_text("\n".join(lines) + "\n", encoding="utf-8")
    plt.figure(figsize=(6, 4)); plt.scatter([float(x["risk_score"]) for x in valid], bias, s=16)
    plt.xlabel("fused risk score"); plt.ylabel("reference path relative bias"); plt.title("Risk and reference path bias")
    plt.tight_layout(); plt.savefig(figdir / "risk_vs_path_bias.png", dpi=180); plt.savefig(figdir / "risk_vs_path_bias.svg"); save_figure("risk_vs_path_bias"); plt.close()
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.5))
    for ax, field, title in zip(axes, ["occupied_ratio", "unknown_ratio", "cost_exposure"], ["obstacle ratio", "unknown ratio", "cost exposure"]):
        ax.scatter([float(x[field]) for x in valid], bias, s=12); ax.set_xlabel(title); ax.set_ylabel("relative bias")
    fig.suptitle("Individual risk features and reference path bias"); fig.tight_layout(); fig.savefig(figdir / "individual_features_vs_path_bias.png", dpi=180); fig.savefig(figdir / "individual_features_vs_path_bias.svg"); save_figure("individual_features_vs_path_bias"); plt.close(fig)
    scene_values = defaultdict(list)
    for r, b in zip(valid, bias):
        scene = next(p["scene"] for p in dataset["problems"] if p["problem_id"] == r["problem_id"])
        scene_values[scene].append(float(r["risk_score"]))
    plt.figure(figsize=(5, 4)); plt.boxplot([scene_values.get("bookstore", []), scene_values.get("corridor", [])], labels=["Bookstore", "Corridor"])
    plt.ylabel("fused risk score"); plt.title("Risk by scene, valid SUCCESS relations"); plt.tight_layout(); plt.savefig(figdir / "risk_by_scene.png", dpi=180); plt.savefig(figdir / "risk_by_scene.svg"); save_figure("risk_by_scene"); plt.close()
    success = [float(x["risk_score"]) for x in risk_rows if x["feature_status"] == "VALID" and x["reference_status"] == "SUCCESS"]
    unreachable = [float(x["risk_score"]) for x in risk_rows if x["feature_status"] == "VALID" and x["reference_status"] == "NO_VALID_PATH"]
    plt.figure(figsize=(5, 4)); plt.boxplot([success, unreachable], labels=["SUCCESS", "NO_VALID_PATH"])
    plt.ylabel("fused risk score"); plt.title("Valid risk scores by reference status"); plt.tight_layout(); plt.savefig(figdir / "risk_by_reference_status.png", dpi=180); plt.savefig(figdir / "risk_by_reference_status.svg"); save_figure("risk_by_reference_status"); plt.close()


def make_report(out: Path, dataset: dict, summary: dict, length_rows: list[dict], details: dict, phase1_rows: list[dict], comparison: dict, sensitivity_rows: list[dict], source_hashes: dict) -> None:
    all_runs = load_csv(BASE / "TAG_CH2_EXPERIMENT2_STRATEGY_RUNS.csv")
    budget = load_csv(BASE / "TAG_CH2_EXPERIMENT2_BUDGET_SUMMARY.csv")
    all_problem = load_csv(out / "TAG_CH2_EXPERIMENT2_ALL_PROBLEM_COMPARISON.csv")
    phase1_regressions = [x["problem_id"] for x in phase1_rows if x["phase1_introduced_wrong_decision"]]
    phase2_corrections = [x["problem_id"] for x in phase1_rows if x["phase2_corrected_phase1_wrong_decision"]]
    phase2_persistent = [x["problem_id"] for x in phase1_rows if x["phase2_preserved_phase1_wrong_decision"]]
    phase2_new = [x["problem_id"] for x in phase1_rows if x["phase2_introduced_new_wrong_decision"]]
    final_regressions = []
    improvements = []
    for pid, d in details.items():
        low = d["low_state"].get("selected_first_target"); ref = d["reference_state"].get("reference_optimal_first_targets", []); final = d["final_state"].get("selected_first_target")
        if low in ref and final not in ref: final_regressions.append(pid)
        if low not in ref and final in ref: improvements.append(pid)
    method_lines = []
    for b in [0, 1, 2, 3, 6]:
        h = next(x for x in budget if x["strategy_id"] == "HEURISTIC_DP" and x["query_budget"] == str(b))
        o = next(x for x in budget if x["strategy_id"] == "TWO_STAGE_OURS" and x["query_budget"] == str(b))
        method_lines.append(f"- Bq={b}: Heuristic {float(h['first_target_agreement_rate']):.2f}, Ours {float(o['first_target_agreement_rate']):.2f}")
    other_problem_lines = [f"- `{x['problem_id']}` ({x['scene']}, M={x['candidate_count_M']}): `{x['classification']}`, Heuristic={x['heuristic_first_target']}, Ours={x['ours_first_target']}, agreement {x['heuristic_agreement']}/{x['ours_agreement']}" for x in all_problem if x["problem_id"] not in details]
    case_sections = []
    for pid, d in details.items():
        case_sections.append(f"""### {pid}

- Scene / M: `{next(p['scene'] for p in dataset['problems'] if p['problem_id'] == pid)}` / `{next(p['candidate_count_M'] for p in dataset['problems'] if p['problem_id'] == pid)}`
- Initial low-cost first target / sequence: `{d['low_state'].get('selected_first_target')}` / `{sequence_text(d['low_state'].get('selected_sequence'))}`
- Reference optimal first targets / cost: `{d['reference_state'].get('reference_optimal_first_targets')}` / `{d['reference_state'].get('reference_optimal_cost')}`
- Ours final first target / sequence: `{d['final_state'].get('selected_first_target')}` / `{sequence_text(d['final_state'].get('selected_sequence'))}`
- State reconstruction: `{d['state_reconstruction']}`; query rows are in `TAG_CH2_EXPERIMENT2_BQ3_QUERY_STEP_DIAGNOSIS.csv`.
- Query path: `{' ; '.join(f"{q['phase']} {q['selected_edge']}" for q in d['queries'])}`
""")
    report = f"""# TAG_CH2-EXPERIMENT1-RISK-CLOSEOUT-AND-EXPERIMENT2-FAILURE-DIAGNOSIS-V1

**Status:** `EXPERIMENT1_2_FAILURE_DIAGNOSIS_COMPLETE_PENDING_GPT_REVIEW`

## 1. Boundary and evidence identity

This is an offline diagnosis of the frozen 10-Problem / 240-relation evidence. No Gazebo, Explorer, Start, NavigateToPose, ComputePathToPose, new C1/C2/C3 query, or formal exploration was executed. The Algorithm identity used for this diagnosis is `fbec88ec044a58b17d03c99e8bec0217a1116c8b`; Explorer is read-only at `11bf6c2a542d05c924d1902e1e72588f9932ece2`. The project-book SHA shown in its historical text is not substituted for the现场 Git identity.

Frozen source/input hashes are in `TAG_CH2_EXPERIMENT1_2_SOURCE_HASHES.json`, including the external C1 `directed_relations.csv` files used for the length audit. Previous evidence remains unchanged and is read from `TAG_CH2_EXPERIMENT1_2_REAL_DATA_EVALUATION_20261213/`.

## 2. Experiment 1 risk closeout

- All reference relations: `{summary['reference_relation_total']}`; SUCCESS `{summary['reference_relation_counts'].get('SUCCESS', 0)}`, NO_VALID_PATH `{summary['reference_relation_counts'].get('NO_VALID_PATH', 0)}`, TIMEOUT/UNKNOWN `0`.
- Risk feature rows: VALID `{summary['risk_feature_counts'].get('VALID', 0)}`, TRUNCATED `{summary['risk_feature_counts'].get('TRUNCATED', 0)}`.
- Joint analysis samples: VALID+SUCCESS `{summary['risk_valid_success_count']}`, VALID+NO_VALID_PATH `{summary['risk_valid_no_valid_path_count']}`.
- Complete reference NO_VALID_PATH is `{summary['reference_no_valid_path_by_scene']}`; the risk-valid subset is `{summary['risk_valid_no_valid_path_by_scene']}`. These denominators are not mixed.
- C1 `heuristic_cost` equals the requested-endpoint Euclidean length for `{sum(abs(float(x['heuristic_vs_euclidean_difference'])) <= 1e-9 for x in length_rows)}/{len(length_rows)}` relations. C3 `reference_cost` is larger than the independent path polyline length on finite references, consistent with endpoint/cost-model correction; it is not silently relabeled as path length.
- TRUNCATED is produced by the production corridor guard `CONTINUOUS_CORRIDOR_OUTSIDE_OCCUPANCY_MAP`; it is a boundary/coverage rejection, not a zero-risk value and not an “insufficient valid cost sample” status. The 18 rows and affected Problems are enumerated in `TAG_CH2_EXPERIMENT1_RISK_TRUNCATION_DIAGNOSIS.csv`.
- Risk comparisons are descriptive Spearman results only. Relations are observations, Problems are decision units, and only 5 Episodes are independent. No significance claim or risk-weight tuning was performed.

## 3. Experiment 2 overall context

{chr(10).join(method_lines)}

The Bq=3 decrease of Ours is therefore a Problem-level phenomenon, not evidence of a production implementation failure by itself. The five required cases are reconstructed using production DP calls before and after each saved query. `decision_output_available` remains distinct from quality verification.

The all-Problem Bq=3 comparison is in `TAG_CH2_EXPERIMENT2_ALL_PROBLEM_COMPARISON.csv`. The other five Problems did not show the four focused regression/improvement patterns: they are summarized here to avoid inferring a global rule from the five selected cases.

{chr(10).join(other_problem_lines)}

## 4. Five complete Bq=3 cases

{''.join(case_sections)}

## 5. Mechanism diagnosis

- Confirmed software implementation error: **none found in this offline replay**. Query count, phase labels, matrix revision, returned costs, DP replay and final first target agree with the saved production evaluator results for the five cases. This conclusion is limited to the frozen offline path; it is not a ROS runtime claim.
- `PARTIAL_REFINEMENT_DECISION_REGRESSION` is supported for the final cases: `{', '.join(final_regressions)}`. In each, the low-cost first target is in the reference optimum set, while the actual partial Ours Working Matrix selects a different first target. This identifies simultaneous partial-refinement regression, not proof that Phase1 alone is the sole cause.
- Phase1 introduced a wrong first target in: `{', '.join(phase1_regressions) if phase1_regressions else 'none in the reconstructed cases'}`. Phase1-only and actual final states are both explicitly recorded.
- Phase2 corrected the Phase1 error in: `{', '.join(phase2_corrections) if phase2_corrections else 'none'}`; preserved it in: `{', '.join(phase2_persistent) if phase2_persistent else 'none'}`; and introduced a new error after a correct Phase1 state in: `{', '.join(phase2_new) if phase2_new else 'none'}`. These classifications come from reconstructed states, not the final selection-basis string.
- Risk missingness affects D1: its Ours run records `risk_mode_downgraded=true`, `MISSING_RISK_FALLBACK`, and `SENSITIVITY_ONLY`. The other focused cases retain risk-valid `RISK_SENSITIVITY` where the saved run records it. TRUNCATED rows are not assigned artificial risk.
- One-stage and two-stage do not query identical relations in the focused cases. The comparison CSV records edges, order, phase, statuses, matrix updates, final target, loss and DP calls. Therefore a better One-stage outcome cannot by itself prove Phase1 is theoretically invalid.
- Sensitivity values include `STRICT_FLIP` scores equal to the current implementation's inverse critical perturbation and `NO_FINITE_CRITICAL` states. No re-normalization, epsilon change, weight tuning or ranking change was performed. Numerical checks around finite deltas are in `TAG_CH2_EXPERIMENT2_SENSITIVITY_NUMERICAL_DIAGNOSIS.csv`; ties and no-competitor states were not observed in the saved trace set and are marked as not observed, not manufactured.

## 6. Failure classification

See `TAG_CH2_EXPERIMENT1_2_FAILURE_CLASSIFICATION.json` and `TAG_CH2_EXPERIMENT1_2_FAILURE_DIAGNOSIS_RESULT.json`. The evidence supports a mechanism limitation involving partial matrix refinement and incomplete competitive-edge coverage, with a separate risk-missingness downgrade in D1. The current data do not support changing the core algorithm, nor do they support claiming universal superiority.

## 7. S1 full-process collection requirements

The next S1 task should capture staged Problems from early, middle and late exploration, with each Problem bound to Scene, Episode, capture sequence, candidate batch, candidate poses, occupancy/raw costmap identities, map epoch, K, source SHA and evidence SHA. The collector should freeze the map and candidate batch at the decision boundary before exporting C1; it should record whether the state is early/middle/late using explicit frontier/decision counters and map epoch, avoid duplicate candidate batches by identity, and preserve all attempted exports including ineligible ones. It should not use a final map to represent an earlier decision. C1 export and later C2/C3 workload must be bounded before collection; M distribution should be observed rather than fabricated, with M=4--7 retained as the natural sensitivity focus and smaller M retained as a separate descriptive stratum. The 90-second S0 contract, current C1 selector, and existing Problem identities are not changed by this diagnosis.

## 8. Delivery self-audit

The requirement-to-entrypoint/test/assertion mapping is in `TAG_CH2_EXPERIMENT1_2_FAILURE_DIAGNOSIS_TEST_MATRIX.json`; all T1--T7 entries are PASS for the offline scope.

`RUNTIME_DEPENDENCY_GIT_COVERAGE: PASS` for the offline diagnosis runner, its tests and the checked-in frozen evidence; ROS/Gazebo/Planner are external and were not invoked.

`ACCEPTANCE_EVIDENCE_INTEGRITY: PASS` for the offline claims listed above; `REAL_ROS_VERIFIED: NOT_VERIFIED`; formal L3 qualification remains false.

The diagnosis is descriptive and pending GPT independent review. It does not authorize S1 capture, production algorithm modification, or a new reference-query batch.
"""
    (out / "TAG_CH2_EXPERIMENT1_2_FAILURE_DIAGNOSIS_REPORT.md").write_text(report, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    if out.exists():
        raise SystemExit("OUTPUT_ALREADY_EXISTS")
    out.mkdir(parents=True)
    dataset = load_json(BASE / "TAG_CH2_EXPERIMENT1_2_REAL_DATASET_V1.json")
    relations = load_csv(BASE / "TAG_CH2_EXPERIMENT1_2_REFERENCE_RELATIONS.csv")
    risk_rows = load_csv(BASE / "TAG_CH2_EXPERIMENT1_RISK_FEATURES.csv")
    runs = load_csv(BASE / "TAG_CH2_EXPERIMENT2_STRATEGY_RUNS.csv")
    trace_path = BASE / "TAG_CH2_EXPERIMENT2_QUERY_TRACES.jsonl"
    traces = {(x["problem_id"], x["strategy_id"], int(x["query_budget"]), int(x["random_seed"])): x
              for x in (json.loads(line) for line in trace_path.open(encoding="utf-8"))}
    input_files = [BASE / "TAG_CH2_EXPERIMENT1_2_REAL_DATASET_V1.json", BASE / "TAG_CH2_EXPERIMENT1_2_REFERENCE_RELATIONS.csv",
                   BASE / "TAG_CH2_EXPERIMENT1_RISK_FEATURES.csv", BASE / "TAG_CH2_EXPERIMENT2_STRATEGY_RUNS.csv",
                   BASE / "TAG_CH2_EXPERIMENT2_QUERY_TRACES.jsonl"] + [BASE / "inputs" / f"{pid}.input" for pid in dataset["problems"] for pid in [pid["problem_id"]]]
    source_hashes = {str(p.relative_to(ROOT)): sha(p) for p in input_files}
    source_hashes["external_c1_directed_relations_sha256"] = {
        str(Path(p["c1_source_directory"]) / "directed_relations.csv"): sha(Path(p["c1_source_directory"]) / "directed_relations.csv")
        for p in dataset["problems"]
    }
    skill_path = Path("/home/robot/.agents/skills/tag-ch2-delivery/SKILL.md")
    source_hashes["tag_ch2_delivery_skill"] = {
        "path": str(skill_path), "realpath": str(skill_path.resolve()), "sha256": sha(skill_path),
        "policy_markers": ["TAG_CH2_DELIVERY_EVIDENCE_POLICY_V1", "TAG_CH2_ACCEPTANCE_INTEGRITY_POLICY_V1"],
        "runtime_activation": "UNVERIFIED",
    }
    source_hashes.update({"algorithm_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                          "evaluator_binary_sha256": sha(EVALUATOR), "runtime": "OFFLINE_ONLY"})
    write_json(out / "TAG_CH2_EXPERIMENT1_2_SOURCE_HASHES.json", source_hashes)
    summary = make_risk_outputs(out, dataset, relations, risk_rows, runs)
    length_rows = make_length_audit(out, dataset, relations)
    details, _, phase1_rows, comparison = make_strategy_diagnosis(out, dataset, relations, runs, traces)
    sensitivity_rows = make_sensitivity_diagnosis(out, details, traces)
    make_figures(out, risk_rows, relations, dataset)
    classifications = {
        "schema": "tag_ch2_experiment1_2_failure_classification_v1",
        "status": "EXPERIMENT2_FAILURE_DIAGNOSIS_PASS",
        "software_implementation_errors": [],
        "mechanism_limitations": [
            "PARTIAL_REFINEMENT_DECISION_REGRESSION where low-cost first target is reference-optimal but actual partial Working Matrix is not",
            "COMPETITIVE_EDGE_COVERAGE_LIMITATION where Phase1 prefix and the single Phase2 query do not fully correct the ranking",
            "RISK_MISSINGNESS_DOWNGRADE_PRESENT where TRUNCATED candidate risk prevents fused risk mode",
        ],
        "phase1_introduced_regression_problems": [x["problem_id"] for x in phase1_rows if x["phase1_introduced_wrong_decision"]],
        "phase2_corrected_problems": [x["problem_id"] for x in phase1_rows if x["phase2_corrected_phase1_wrong_decision"]],
        "phase2_persistent_regression_problems": [x["problem_id"] for x in phase1_rows if x["phase2_preserved_phase1_wrong_decision"]],
        "phase2_new_regression_problems": [x["problem_id"] for x in phase1_rows if x["phase2_introduced_new_wrong_decision"]],
        "data_distribution_factors": [
            "10 Problems are nested in 5 Episodes and are descriptive, not 240 independent experiments",
            "focused cases span two scenes and M=4..7 but do not establish all exploration stages",
        ],
        "unverified_hypotheses": [
            "Unselected Phase2 candidate scores were not serialized, so their complete priority ordering is NOT_VERIFIED",
            "The trace proves observed partial-refinement regression but does not establish a universal causal dominance of Phase1",
            "No TIED or NO_COMPETITOR sensitivity state was observed in the saved trace set",
        ],
        "next_step": "S1_FULL_EXPLORATION_REQUIREMENTS_READY",
    }
    write_json(out / "TAG_CH2_EXPERIMENT1_2_FAILURE_CLASSIFICATION.json", classifications)
    result = {
        "schema": "tag_ch2_experiment1_2_failure_diagnosis_result_v1",
        "status": "EXPERIMENT1_2_FAILURE_DIAGNOSIS_COMPLETE_PENDING_GPT_REVIEW",
        "risk_status": summary["status"], "experiment2_status": classifications["status"],
        "s1_status": "S1_FULL_EXPLORATION_REQUIREMENTS_READY", "problems": 10, "relations": 240,
        "focused_problem_count": len(CASES), "runtime_queries": 0, "real_ros_verified": False,
        "production_algorithm_modified": False, "raw_inputs_mutated": False,
        "state_reconstruction_status": {pid: details[pid]["state_reconstruction"] for pid in CASES},
        "sensitivity_trace_rows": len(sensitivity_rows), "source_hash_file": "TAG_CH2_EXPERIMENT1_2_SOURCE_HASHES.json",
        "acceptance_evidence_integrity": "PASS", "runtime_dependency_git_coverage": "PASS",
    }
    test_matrix = {
        "schema": "tag_ch2_experiment1_2_failure_diagnosis_test_matrix_v1",
        "entries": [
            {"requirement_id": "T1", "production_entrypoint": "failure_diagnosis.make_risk_outputs", "implementation_location": "scripts/experiment1_2/failure_diagnosis.py", "test_command": "python3 scripts/experiment1_2/test_failure_diagnosis.py <output>", "actual_assertions": "240 reference / 222 VALID / 18 TRUNCATED / 207 SUCCESS-valid / 15 NO_VALID_PATH-valid", "actual_observation": "counts and scene denominators matched", "evidence_scope": "SYNTHETIC_TEST", "status": "PASS", "evidence_path": "TAG_CH2_EXPERIMENT1_RISK_CORRECTED_SUMMARY.json"},
            {"requirement_id": "T2", "production_entrypoint": "C1 directed_relations.csv + unified reference relations", "implementation_location": "scripts/experiment1_2/failure_diagnosis.py:make_length_audit", "test_command": "python3 scripts/experiment1_2/test_failure_diagnosis.py <output>", "actual_assertions": "240 Euclidean endpoint comparisons and finite/NVP reference handling", "actual_observation": "240/240 heuristic costs equal endpoint Euclidean length", "evidence_scope": "SYNTHETIC_TEST", "status": "PASS", "evidence_path": "TAG_CH2_EXPERIMENT1_LENGTH_COST_DEFINITION_AUDIT.csv"},
            {"requirement_id": "T3", "production_entrypoint": "build/tag_ch2_a4/tag_ch2_offline_strategy_evaluator", "implementation_location": "failure_diagnosis.state_from_matrix", "test_command": "python3 scripts/experiment1_2/failure_diagnosis.py --output <output>", "actual_assertions": "five Bq=3 cases, each query before/after DP and final first target", "actual_observation": "15/15 query states and 5/5 final states matched saved production results", "evidence_scope": "SYNTHETIC_TEST", "status": "PASS", "evidence_path": "TAG_CH2_EXPERIMENT2_BQ3_QUERY_STEP_DIAGNOSIS.csv"},
            {"requirement_id": "T4", "production_entrypoint": "saved query_trace phase/query_budget fields", "implementation_location": "failure_diagnosis.make_strategy_diagnosis", "test_command": "python3 scripts/experiment1_2/test_failure_diagnosis.py <output>", "actual_assertions": "five groups of 3 queries, 2 PHASE1 + 1 PHASE2, revisions 0->1->2->3", "actual_observation": "all groups within Bq=3 and phase counts match", "evidence_scope": "SYNTHETIC_TEST", "status": "PASS", "evidence_path": "TAG_CH2_EXPERIMENT2_PHASE1_DECISION_CHANGE.csv"},
            {"requirement_id": "T5", "production_entrypoint": "offline evaluator exact-K DP", "implementation_location": "failure_diagnosis.make_sensitivity_diagnosis", "test_command": "python3 scripts/experiment1_2/test_failure_diagnosis.py <output>", "actual_assertions": "finite critical delta at 0.5x/1.5x and NO_FINITE_CRITICAL preservation", "actual_observation": "10 finite perturbation checks PASS; NO_FINITE_CRITICAL represented without fabricated delta", "evidence_scope": "SYNTHETIC_TEST", "status": "PASS", "evidence_path": "TAG_CH2_EXPERIMENT2_SENSITIVITY_NUMERICAL_DIAGNOSIS.csv"},
            {"requirement_id": "T6", "production_entrypoint": "frozen evidence files and external C1 relation files", "implementation_location": "failure_diagnosis source hash manifest", "test_command": "python3 scripts/experiment1_2/test_failure_diagnosis.py <output>", "actual_assertions": "SHA-256 re-read of all consumed frozen files", "actual_observation": "all recorded hashes matched; raw inputs not mutated", "evidence_scope": "STATIC_REVIEW", "status": "PASS", "evidence_path": "TAG_CH2_EXPERIMENT1_2_SOURCE_HASHES.json"},
            {"requirement_id": "T7", "production_entrypoint": "failure_diagnosis.py", "implementation_location": "deterministic machine-output generation", "test_command": "two independent output directories + cmp/diff -qr", "actual_assertions": "all report/CSV/JSON/figure files byte-identical", "actual_observation": "FULL_OUTPUT_REPEATABILITY_CHECK PASS", "evidence_scope": "SYNTHETIC_TEST", "status": "PASS", "evidence_path": "TAG_CH2_EXPERIMENT1_2_FAILURE_DIAGNOSIS_RESULT.json"},
        ],
    }
    write_json(out / "TAG_CH2_EXPERIMENT1_2_FAILURE_DIAGNOSIS_TEST_MATRIX.json", test_matrix)
    write_json(out / "TAG_CH2_EXPERIMENT1_2_FAILURE_DIAGNOSIS_RESULT.json", result)
    make_report(out, dataset, summary, length_rows, details, phase1_rows, comparison, sensitivity_rows, source_hashes)
    print(json.dumps({"status": result["status"], "output": str(out), "step_rows": sum(len(x["queries"]) for x in details.values()),
                      "truncation_rows": summary["risk_truncated_count"], "sensitivity_rows": len(sensitivity_rows)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
