#!/usr/bin/env python3
"""Offline-only comparison for TAG_CH2 paper alignment V1.

The evaluator receives the already frozen 26 Problem input files.  This script
never calls ROS, Nav2, Gazebo, Explorer, or a real planner.  Its output lives
in a new directory and does not modify the historical Experiment 2 outputs.
"""
from __future__ import annotations

import csv
import json
import subprocess
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "TAG_CH2_EXPERIMENT1_CLOSEOUT_EXPERIMENT2_26P_20261214" / \
    "TAG_CH2_EXPERIMENT2_26P_INPUT_MANIFEST.json"
EVALUATOR = ROOT / "build/tag_ch2_b2_2_3_b_core/tag_ch2_offline_strategy_evaluator"
OUT = ROOT / "TAG_CH2_PAPER_ALIGNMENT_V1_20261215"
METHODS = ("TWO_STAGE_OURS", "PAPER_LAYERED_OURS_V2", "FULL_QUERY_REFERENCE")
BUDGETS = (0, 1, 3, 6)


def run_one(problem: dict, strategy: str, budget: int) -> dict:
    input_path = ROOT / problem["evaluator_input_path"]
    command = [str(EVALUATOR), "--input", str(input_path), "--strategy", strategy,
               "--query-budget", str(budget), "--dp-budget", "32",
               "--phase1-alpha", "0.4", "--seed", "0"]
    started = time.perf_counter()
    completed = subprocess.run(command, check=True, capture_output=True, text=True)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    result = json.loads(completed.stdout)
    result.update({
        "scene": problem["scene"],
        "episode_id": problem["episode_id"],
        "run_id": problem["run_id"],
        "manifest_problem_id": problem["problem_id"],
        "process_wall_time_ms": elapsed_ms,
        "input_sha256": problem["evaluator_input_sha256"],
        "evaluation_scope": "FROZEN_OFFLINE_COUNTERFACTUAL; no ROS or new scientific sample",
    })
    return result


def finite(value) -> bool:
    return isinstance(value, (int, float)) and value == value and abs(value) != float("inf")


def metric_rows(runs: list[dict]) -> list[dict]:
    grouped = defaultdict(list)
    for row in runs:
        grouped[(row["scene"], row["strategy_id"], int(row["query_budget"]))].append(row)
    output = []
    for (scene, strategy, budget), rows in sorted(grouped.items()):
        valid = [row for row in rows if finite(row.get("relative_decision_loss"))]
        first_available = [row for row in rows if row.get("selected_first_target") is not None]
        sequence_available = [row for row in rows if finite(row.get("sequence_reference_cost"))]
        def mean(field, subset):
            values = [float(row[field]) for row in subset if finite(row.get(field))]
            return sum(values) / len(values) if values else None
        output.append({
            "scene": scene,
            "strategy_id": strategy,
            "query_budget": budget,
            "problem_count": len(rows),
            "decision_output_available_rate": len(first_available) / len(rows),
            "decision_quality_verified_rate": sum(bool(row.get("first_target_consistent")) for row in valid) /
                max(1, len(valid)),
            "mean_first_target_absolute_loss": mean("decision_loss", valid),
            "mean_first_target_normalized_loss": mean("relative_decision_loss", valid),
            "approx_optimal_rate_tau_0.01": sum(float(row["relative_decision_loss"]) <= 0.01 for row in valid) /
                max(1, len(valid)),
            "approx_optimal_rate_tau_0.05": sum(float(row["relative_decision_loss"]) <= 0.05 for row in valid) /
                max(1, len(valid)),
            "approx_optimal_rate_tau_0.10": sum(float(row["relative_decision_loss"]) <= 0.10 for row in valid) /
                max(1, len(valid)),
            "decision_degradation_rate": sum(float(row["relative_decision_loss"]) > 0.0 for row in valid) /
                max(1, len(valid)),
            "mean_full_sequence_loss": mean("sequence_loss", sequence_available),
            "mean_queries_used": mean("queries_used", rows),
            "mean_successful_admissions": mean("successful_admissions", rows),
            "mean_dp_compute_time_ms": mean("dp_compute_time_ms", rows),
            "mean_strategy_wall_time_ms": mean("strategy_total_wall_time_ms", rows),
        })
    return output


def pair_rows(runs: list[dict]) -> list[dict]:
    lookup = {(r["manifest_problem_id"], r["strategy_id"], int(r["query_budget"])): r for r in runs}
    output = []
    for problem_id in sorted({r["manifest_problem_id"] for r in runs}):
        for budget in BUDGETS:
            legacy = lookup[(problem_id, "TWO_STAGE_OURS", budget)]
            paper = lookup[(problem_id, "PAPER_LAYERED_OURS_V2", budget)]
            output.append({
                "problem_id": problem_id,
                "scene": paper["scene"],
                "episode_id": paper["episode_id"],
                "query_budget": budget,
                "legacy_decision_output_available": paper_value(legacy, "selected_first_target"),
                "paper_decision_output_available": paper_value(paper, "selected_first_target"),
                "legacy_quality_verified": bool(legacy.get("first_target_consistent")),
                "paper_quality_verified": bool(paper.get("first_target_consistent")),
                "legacy_selected_first": legacy.get("selected_first_target"),
                "paper_selected_first": paper.get("selected_first_target"),
                "same_first_target": legacy.get("selected_first_target") == paper.get("selected_first_target"),
                "paper_minus_legacy_normalized_loss": difference(
                    paper.get("relative_decision_loss"), legacy.get("relative_decision_loss")),
                "reference_status": "REFERENCE_AVAILABLE" if paper.get("reference_optimal_cost") is not None
                    else "REFERENCE_NOT_AVAILABLE",
            })
    return output


def paper_value(row: dict, field: str) -> bool:
    return row.get(field) is not None


def difference(left, right):
    return float(left) - float(right) if finite(left) and finite(right) else None


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        raise RuntimeError(f"empty output: {path}")
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    if not EVALUATOR.exists():
        raise RuntimeError(f"current evaluator missing: {EVALUATOR}")
    problems = json.loads(MANIFEST.read_text())
    if len(problems) != 26:
        raise RuntimeError(f"expected 26 frozen problems, got {len(problems)}")
    OUT.mkdir(exist_ok=True)
    runs = []
    for problem in problems:
        for strategy in METHODS:
            for budget in BUDGETS:
                result = run_one(problem, strategy, budget)
                result["sequence_loss"] = (
                    result["sequence_reference_cost"] - result["reference_optimal_cost"]
                    if finite(result.get("sequence_reference_cost")) and
                    finite(result.get("reference_optimal_cost")) else None)
                runs.append(result)
    with (OUT / "TAG_CH2_PAPER_ALIGNMENT_RUNS.jsonl").open("w") as stream:
        for row in runs:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    metrics = metric_rows(runs)
    pairs = pair_rows(runs)
    write_csv(OUT / "TAG_CH2_PAPER_ALIGNMENT_METRICS_BY_SCENE.csv", metrics)
    write_csv(OUT / "TAG_CH2_PAPER_ALIGNMENT_LEGACY_VS_PAPER.csv", pairs)
    summary = {
        "status": "PAPER_ALIGNMENT_OFFLINE_COUNTERFACTUAL_COMPLETE",
        "strategies": list(METHODS),
        "query_budgets": list(BUDGETS),
        "problem_count": len(problems),
        "run_count": len(runs),
        "reference_not_available_count": sum(r.get("reference_optimal_cost") is None for r in runs),
        "real_ros_starts": 0,
        "real_planner_queries": 0,
        "new_scientific_samples": 0,
        "historical_outputs_modified": False,
        "paper_strategy_id": "PAPER_LAYERED_OURS_V2",
        "legacy_strategy_id": "TWO_STAGE_OURS",
        "quality_definition": "first_target_consistent is quality verification; selected target alone is output availability",
    }
    (OUT / "TAG_CH2_PAPER_ALIGNMENT_OFFLINE_SUMMARY.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
