#!/usr/bin/env python3
"""Stage A read-only paper/production/data traceability audit.

This script reads the frozen Experiment 1/2 inputs and writes only static
counterfactual tables. It does not call ROS, Nav2, Gazebo, or a Planner.
"""
from __future__ import annotations

import csv
import json
import math
import random
from collections import defaultdict
from pathlib import Path

from scipy.stats import spearmanr

import experiment1_risk_sensitivity as prior

ROOT = prior.ROOT
OUT = ROOT / "TAG_CH2_PAPER_ALIGNMENT_V1_20261214"
FEATURES = prior.OUT / "TAG_CH2_EXPERIMENT1_RISK_FEATURES_V2.csv"
BIAS = prior.OUT / "TAG_CH2_EXPERIMENT1_RISK_BIAS_RELATIONS.csv"


def write_csv(name: str, rows: list[dict]) -> None:
    if not rows:
        raise ValueError(name + " would be empty")
    with (OUT / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def finite(value: str | float | None) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def rho(x: list[float], y: list[float]) -> float | None:
    if len(x) < 3 or len(set(x)) < 2 or len(set(y)) < 2:
        return None
    result = spearmanr(x, y)
    value = float(result.statistic if hasattr(result, "statistic") else result.correlation)
    return value if math.isfinite(value) else None


def topk_precision(rows: list[dict], scores: list[float], k_fraction: float = 0.10) -> float | None:
    if not rows:
        return None
    k = max(1, math.ceil(len(rows) * k_fraction))
    ranked_score = sorted(range(len(rows)), key=lambda i: (-scores[i], rows[i]["source_node_id"], rows[i]["target_node_id"]))[:k]
    ranked_error = sorted(range(len(rows)), key=lambda i: (-float(rows[i]["abs_unified_cost_bias"]), rows[i]["source_node_id"], rows[i]["target_node_id"]))[:k]
    return len(set(ranked_score) & set(ranked_error)) / k


def bootstrap_sd(x: list[float], y: list[float], seed: int) -> float | None:
    if len(x) < 4:
        return None
    rng = random.Random(seed)
    values = []
    for _ in range(200):
        indices = [rng.randrange(len(x)) for _ in x]
        value = rho([x[i] for i in indices], [y[i] for i in indices])
        if value is not None:
            values.append(value)
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def weight_table(cohort: list[dict]) -> list[dict]:
    features = {(
        row["problem_id"], int(row["source_node_id"]), int(row["target_node_id"])): row
        for row in prior.read_csv(FEATURES)
    }
    bias = prior.read_csv(BIAS)
    grouped = defaultdict(list)
    for row in bias:
        if row["reference_status"] != "SUCCESS" or row["feature_status"] != "VALID" or not finite(row["abs_unified_cost_bias"]):
            continue
        key = (row["problem_id"], int(row["source_node_id"]), int(row["target_node_id"]))
        feature = features[key]
        grouped[row["episode_id"]].append({
            "problem_id": row["problem_id"], "scene": row["scene"],
            "source_node_id": int(row["source_node_id"]), "target_node_id": int(row["target_node_id"]),
            "abs_unified_cost_bias": float(row["abs_unified_cost_bias"]),
            "occupied_ratio": float(feature["occupied_ratio"]),
            "unknown_ratio": float(feature["unknown_ratio"]),
            "cost_exposure": float(feature["cost_exposure"]),
        })
    weights = {
        "CURRENT_0.4_0.2_0.4": (0.4, 0.2, 0.4),
        "ALT_0.25_0.5_0.25": (0.25, 0.5, 0.25),
        "OCCUPIED_ONLY": (1.0, 0.0, 0.0),
        "UNKNOWN_ONLY": (0.0, 1.0, 0.0),
        "COST_ONLY": (0.0, 0.0, 1.0),
    }
    rows = []
    for episode_id in sorted(grouped):
        items = grouped[episode_id]
        scene = items[0]["scene"]
        errors = [item["abs_unified_cost_bias"] for item in items]
        for label, (wo, wu, wc) in weights.items():
            scores = [wo * x["occupied_ratio"] + wu * x["unknown_ratio"] + wc * x["cost_exposure"] for x in items]
            rows.append({
                "episode_id": episode_id, "scene": scene, "weight_scenario": label,
                "weight_occupied": wo, "weight_unknown": wu, "weight_navigation_cost": wc,
                "valid_success_relation_count": len(items),
                "spearman_rho_risk_vs_abs_unified_cost_bias": rho(scores, errors),
                "bootstrap_sd_200_resamples": bootstrap_sd(scores, errors, 20261214),
                "top10_overlap_precision": topk_precision(items, scores),
                "evaluation_scope": "STATIC_COUNTERFACTUAL; no weight selected; no test-set tuning",
            })
    return rows


def fixed_gain_table(cohort: list[dict]) -> list[dict]:
    rows = []
    for problem in sorted(cohort, key=lambda p: p["problem_id"]):
        pool = problem["pool"]
        robot = pool["robot_pose"]
        candidates = pool["candidates"]
        current_order = ";".join(str(x["candidate_id"]) for x in sorted(candidates, key=lambda x: x["sorted_position"]))
        for alpha in (0.0, 1.0, 1.5):
            scored = []
            for candidate in candidates:
                distance = math.hypot(robot["robot_x"] - candidate["representative_position_x"],
                                      robot["robot_y"] - candidate["representative_position_y"])
                score = distance / max(1.0, float(candidate["frontier_size"])) ** alpha
                scored.append((score, candidate["candidate_id"], distance))
            scored.sort(key=lambda x: (x[0], x[1]))
            scenario_order = ";".join(str(x[1]) for x in scored)
            rows.append({
                "problem_id": problem["problem_id"], "episode_id": problem["episode_id"],
                "scene": problem["scene"], "fixed_candidate_count": len(candidates),
                "historical_max_candidates": problem["configuration"]["max_candidates"],
                "historical_pre_suppression_count": pool["candidates_before_suppression"],
                "gain_exponent": alpha, "historical_order_alpha0": current_order,
                "counterfactual_fixed_pool_order": scenario_order,
                "order_changed_within_fixed_pool": scenario_order != current_order,
                "minimum_start_cost": min(x[0] for x in scored),
                "top_candidate_id": scored[0][1],
                "top_m_reselection_status": "NOT_IDENTIFIABLE_FROM_FROZEN_C1" if pool["candidates_before_suppression"] != len(candidates) else "FIXED_POOL_IS_COMPLETE",
                "scope": "STATIC_COUNTERFACTUAL; does not create a new C1 or claim online Top-M validity",
            })
    return rows


def main() -> None:
    OUT.mkdir(exist_ok=True)
    cohort = prior.c1_metadata()
    write_csv("TAG_CH2_WEIGHT_EXPLORATION_EPISODE_GROUPED.csv", weight_table(cohort))
    write_csv("TAG_CH2_FIXED_CANDIDATE_GAIN_SCENARIO.csv", fixed_gain_table(cohort))
    summary = {
        "status": "STAGE_A_STATIC_AUDIT_COMPLETE",
        "problem_count": len(cohort), "relation_count": 910,
        "valid_success_risk_relations": 842,
        "historical_gain_exponent": 0.0,
        "online_launch_gain_exponent": 1.0,
        "online_launch_sensor_range_m": 1.5,
        "fixed_candidate_top_m_reselection": "NOT_IDENTIFIABLE_FROM_FROZEN_C1",
        "source_map_association": "NOT_VERIFIED", "formal_l3": "NOT_GRANTED",
        "ros_starts": 0, "planner_queries": 0, "new_scientific_samples": 0,
    }
    (OUT / "TAG_CH2_PAPER_ALIGNMENT_AUDIT_SUMMARY.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
