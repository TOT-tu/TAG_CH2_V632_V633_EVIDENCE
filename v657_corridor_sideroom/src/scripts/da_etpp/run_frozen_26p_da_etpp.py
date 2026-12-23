#!/usr/bin/env python3
"""Replay the frozen 26 offline Problems with the DA-ETPP full-query modes.

This runner only consumes existing .input files and the offline C++ oracle. It
does not start ROS, Gazebo, Nav2, or a planner action.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
INPUT_DIR = ROOT / "TAG_CH2_EXPERIMENT1_CLOSEOUT_EXPERIMENT2_26P_20261214" / "inputs"
DEFAULT_OUT = ROOT / "TAG_CH2_DA_ETPP_FULL_QUERY_V1_20261215"
METHODS = (
    "FULL_MATRIX_QUERY_V1",
    "FULL_MATRIX_DA_V1",
    "FULL_MATRIX_DIRECTION_V1",
    "FULL_MATRIX_DA_DIRECTION_V1",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def input_shape(path: Path) -> tuple[str, int, int]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        fields = line.split("\t")
        if len(fields) == 2 and fields[0] in {"problem_id", "candidate_count", "horizon"}:
            values[fields[0]] = fields[1]
    return values["problem_id"], int(values["candidate_count"]), int(values["horizon"])


def run_one(evaluator: Path, path: Path, method: str, query_budget: int) -> dict:
    problem_id, candidate_count, horizon = input_shape(path)
    command = [
        str(evaluator), "--input", str(path), "--strategy", method,
        "--query-budget", str(query_budget), "--dp-budget", "32",
        "--phase1-alpha", "0.4", "--seed", "0",
    ]
    started = time.perf_counter()
    process = subprocess.run(command, check=False, capture_output=True, text=True)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if process.returncode != 0:
        raise RuntimeError(f"{method} failed for {problem_id}: {process.stderr.strip()}")
    result = json.loads(process.stdout)
    expected = candidate_count * candidate_count
    if result["query_source"] != "OFFLINE_REFERENCE_REPLAY":
        raise ValueError("unexpected query source")
    if result["problem_id"] != problem_id or result["strategy_id"] != method:
        raise ValueError("identity mismatch")
    if result["expected_relation_count"] != expected:
        raise ValueError("M^2 relation count mismatch")
    if result["queries_used"] != expected or result["resolved_relation_count"] != expected:
        raise ValueError(f"full matrix incomplete for {problem_id} {method}")
    if result["matrix_query_status"] != "FULL_MATRIX_RESOLVED":
        raise ValueError("full matrix status mismatch")
    edges = [(q["source_node_id"], q["target_node_id"]) for q in result["query_trace"]]
    if len(edges) != len(set(edges)) or len(edges) != expected:
        raise ValueError("duplicate or missing full-query relation")
    return {
        "problem_id": problem_id,
        "candidate_count_M": candidate_count,
        "effective_horizon_K": horizon,
        "strategy_id": method,
        "query_budget": query_budget,
        "observed_wall_time_ms": elapsed_ms,
        "evaluator": result,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evaluator", type=Path, required=True)
    parser.add_argument("--input-dir", type=Path, default=INPUT_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    evaluator = args.evaluator.resolve()
    input_paths = sorted(args.input_dir.glob("*.input"))
    if len(input_paths) != 26:
        raise SystemExit(f"expected 26 frozen inputs, found {len(input_paths)}")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    for index, path in enumerate(input_paths, 1):
        problem_id, candidate_count, _ = input_shape(path)
        query_budget = candidate_count * candidate_count
        for method in METHODS:
            records.append(run_one(evaluator, path, method, query_budget))
        print(f"{index}/26 {problem_id[:12]} M={candidate_count}", flush=True)

    raw_path = args.output_dir / "TAG_CH2_DA_ETPP_FULL_QUERY_RUNS.jsonl"
    with raw_path.open("w") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    rows = []
    for record in records:
        result = record["evaluator"]
        rows.append({
            "problem_id": record["problem_id"],
            "candidate_count_M": record["candidate_count_M"],
            "effective_horizon_K": record["effective_horizon_K"],
            "strategy_id": record["strategy_id"],
            "queries_used": result["queries_used"],
            "expected_relation_count": result["expected_relation_count"],
            "resolved_relation_count": result["resolved_relation_count"],
            "matrix_query_status": result["matrix_query_status"],
            "selected_first_target": result["selected_first_target"],
            "selected_sequence": json.dumps(result["selected_sequence"]),
            "full_matrix_dp_matches_reference": result["full_matrix_dp_matches_reference"],
            "first_target_consistent": result["first_target_consistent"],
            "decision_loss": result["decision_loss"],
            "relative_decision_loss": result["relative_decision_loss"],
            "selected_distance_advantage_m": result["selected_distance_advantage_m"],
            "selected_direction_cos": result["selected_direction_cos"],
            "selected_combined_score": result["selected_combined_score"],
            "sensitivity_evaluation_count": result["sensitivity_evaluation_count"],
            "additional_dp_budget_units": result["additional_dp_budget_units"],
            "selection_status": result["selection_status"],
            "stop_reason": result["stop_reason"],
            "physical_distance_source": result["physical_distance_source"],
        })
    with (args.output_dir / "TAG_CH2_DA_ETPP_FULL_QUERY_SUMMARY.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = {
        "status": "OFFLINE_FULL_MATRIX_REPLAY_COMPLETE",
        "scope": "FROZEN_26_PROBLEMS_MECHANISM_VALIDATION_ONLY",
        "real_ros_or_planner_queries": False,
        "problem_count": len(input_paths),
        "record_count": len(records),
        "strategy_count": len(METHODS),
        "methods": list(METHODS),
        "total_expected_queries": sum(r["expected_relation_count"] for r in rows),
        "all_full_matrix_resolved": all(r["matrix_query_status"] == "FULL_MATRIX_RESOLVED" for r in rows),
        "all_relation_counts_exact": all(
            r["queries_used"] == r["expected_relation_count"] == r["resolved_relation_count"]
            for r in rows
        ),
        "all_sensitivity_counts_zero": all(r["sensitivity_evaluation_count"] == 0 for r in rows),
        "all_physical_distance_sources": sorted({r["physical_distance_source"] for r in rows}),
        "evaluator_sha256": sha256(evaluator),
        "input_sha256": {p.name: sha256(p) for p in input_paths},
        "raw_runs_sha256": sha256(raw_path),
    }
    (args.output_dir / "TAG_CH2_DA_ETPP_FULL_QUERY_SUMMARY.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    )
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
