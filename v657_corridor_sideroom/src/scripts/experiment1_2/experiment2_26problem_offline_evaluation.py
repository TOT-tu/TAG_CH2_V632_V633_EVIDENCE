#!/usr/bin/env python3
"""Frozen 26-Problem offline replay using the existing production C++ evaluator."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import subprocess
import time
from collections import Counter, defaultdict
from pathlib import Path

import experiment1_risk_sensitivity as prior
from real_data_offline_evaluation import make_input

ROOT = prior.ROOT
OUT = ROOT / "TAG_CH2_EXPERIMENT1_CLOSEOUT_EXPERIMENT2_26P_20261214"
PREV = ROOT / "TAG_CH2_EXPERIMENT1_2_REAL_DATA_EVALUATION_20261213"
EVALUATOR = ROOT / "build/tag_ch2_a4/tag_ch2_offline_strategy_evaluator"
METHODS = ("HEURISTIC_DP", "RANDOM", "RISK_ONLY", "SENSITIVITY_ONLY",
           "ONE_STAGE_ADAPTIVE", "TWO_STAGE_OURS", "FULL_QUERY_REFERENCE")
BUDGETS = (0, 1, 2, 3, 6)
SEEDS = tuple(range(10))


def dump(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")


def read_json(name):
    return json.loads((OUT / name).read_text())


def run_keys(problem_ids):
    return [(pid, method, budget, seed) for pid in problem_ids for method in METHODS for budget in BUDGETS
            for seed in (SEEDS if method == "RANDOM" else (0,))]


def normalize_old(x):
    if x in ("", "None", None):
        return None
    if x == "True":
        return True
    if x == "False":
        return False
    try:
        return float(x)
    except ValueError:
        return x


def same(old, new):
    if old == "" and new == "":
        return True
    a = normalize_old(old)
    if isinstance(a, (int, float)) and not isinstance(a, bool) and isinstance(new, (int, float)) and not isinstance(new, bool):
        return math.isclose(a, new, rel_tol=1e-10, abs_tol=1e-10)
    return a == new


def historical_comparator():
    old_rows = prior.csv_rows(PREV / "TAG_CH2_EXPERIMENT2_STRATEGY_RUNS.csv") if hasattr(prior, "csv_rows") else prior.read_csv(PREV / "TAG_CH2_EXPERIMENT2_STRATEGY_RUNS.csv")
    old = {(x["problem_id"], x["strategy_id"], int(x["query_budget"]), int(x["random_seed"])): x for x in old_rows}
    traces = {}
    with (PREV / "TAG_CH2_EXPERIMENT2_QUERY_TRACES.jsonl").open() as stream:
        for line in stream:
            x = json.loads(line)
            traces[(x["problem_id"], x["strategy_id"], x["query_budget"], x["random_seed"])] = x
    if len(old) != 800 or len(traces) != 800:
        raise ValueError("historical 800 keyset incomplete")
    return old, traces


def compare_historical(key, result, old, traces):
    h = old[key]
    fields = {
        "selected_first_target": result["selected_first_target"],
        "first_target_consistent": result["first_target_consistent"],
        "selection_status": result["selection_status"],
        "decision_loss": result["decision_loss"],
        "queries_used": result["queries_used"],
        "successful_query_count": result["successful_admissions"],
        "no_valid_path_queries": result["no_valid_path_queries"],
        "phase1_queries": result["phase1_queries"],
        "phase2_queries": result["phase2_queries"],
        "dp_compute_count": result["dp_measurement_call_count"],
        "dp_budget_used": result["additional_dp_budget_units"],
        "stop_reason": result["stop_reason"],
        "risk_valid": result["risk_valid"],
        "risk_mode_downgraded": result["risk_mode_downgraded"],
        "fallback_reason": result["fallback_reason"],
    }
    mismatches = [field for field, value in fields.items() if not same(h[field], value)]
    old_targets = tuple(int(x) for x in h["reference_optimal_first_targets"].split(";") if x)
    if old_targets != tuple(result["reference_optimal_first_targets"]):
        mismatches.append("reference_optimal_first_targets")
    t = traces[key]
    if t["query_trace"] != result["query_trace"]:
        mismatches.append("query_trace")
    if t["selection_trace"] != result["selection_trace"]:
        mismatches.append("selection_trace")
    return mismatches


def identity_and_inputs():
    closeout = read_json("TAG_CH2_EXPERIMENT1_CLOSEOUT_RESULT.json")
    if closeout["status"] != "EXPERIMENT1_ANALYSIS_CLOSEOUT_COMPLETE_WITH_DECLARED_EVIDENCE_SCOPE":
        raise ValueError("Gate A not passed")
    problems = prior.c1_metadata()
    refs = prior.reference_rows()
    by_ref = prior.validate_references(problems, refs)
    if len(problems) != 26 or len(refs) != 910:
        raise ValueError("C1/C3 cohort count mismatch")
    risk = prior.read_csv(prior.OUT / "TAG_CH2_EXPERIMENT1_RISK_FEATURES_V2.csv")
    if Counter(x["feature_status"] for x in risk) != {"VALID": 892, "TRUNCATED": 18}:
        raise ValueError("frozen risk status mismatch")
    risk_by = defaultdict(dict)
    for r in risk:
        if r["feature_status"] == "VALID":
            risk_by[r["problem_id"]][(int(r["source_node_id"]), int(r["target_node_id"]))] = float(r["risk_score"])
        elif r["risk_score"]:
            raise ValueError("invalid risk has fabricated score")
    c1_ledger = json.loads((prior.OUT / "SOURCE_SHA256.json").read_text())
    if len(c1_ledger) != 186:
        raise ValueError("frozen consumed-file ledger incomplete")
    for path, expected in c1_ledger.items():
        if prior.digest(Path(path)) != expected:
            raise ValueError("source changed before replay: " + path)
    inputs = OUT / "inputs"
    inputs.mkdir(exist_ok=True)
    manifest = []
    for p in problems:
        pid = p["problem_id"]
        pool = p["pool"]
        if len(pool["candidates"]) != p["candidate_count_M"] or any(int(c["frontier_size"]) < 0 for c in pool["candidates"]):
            raise ValueError("candidate gain missing or invalid")
        path = inputs / (pid + ".input")
        if p["batch"] == "FIRST":
            historical = PREV / "inputs" / (pid + ".input")
            path.write_bytes(historical.read_bytes())
        else:
            relations = []
            heur = {(int(r["source_node_id"]), int(r["target_node_id"])): float(r["heuristic_cost"]) for r in p["c1_relations"]}
            for r in by_ref[pid]:
                edge = int(r["source_node_id"]), int(r["target_node_id"])
                relations.append({"source_node_id": edge[0], "target_node_id": edge[1],
                                  "heuristic_cost": heur[edge], "reference_status": r["reference_status"],
                                  "reference_cost": float(r["reference_cost"]) if r["reference_status"] == "SUCCESS" else None})
            make_input(path, {"problem_id": pid, "c1_source_directory": p["c1_path"],
                              "candidate_count_M": p["candidate_count_M"], "effective_K": p["effective_horizon_K"]},
                       relations, risk_by[pid])
        text = path.read_text()
        if text.count("\nheuristic\t") + int("\nheuristic\t" in text) < p["candidate_count_M"] ** 2:
            raise ValueError("input heuristic relation incomplete")
        if sum(line.startswith("reference\t") for line in text.splitlines()) != p["candidate_count_M"] ** 2:
            raise ValueError("input reference relation incomplete")
        manifest.append({k: p[k] for k in ("problem_id", "batch", "scene", "start_id", "episode_id", "run_id",
                                           "candidate_count_M", "effective_horizon_K", "c1_path", "c1_source_sha",
                                           "c2_context_id", "c3_reference_identity")}
                        | {"evaluator_input_path": str(path.relative_to(ROOT)), "evaluator_input_sha256": prior.digest(path),
                           "valid_risk_count": len(risk_by[pid]), "reference_status_counts": dict(Counter(r["reference_status"] for r in by_ref[pid]))})
    if len(manifest) != 26 or sum(p["valid_risk_count"] for p in manifest) != 892:
        raise ValueError("manifest failed count check")
    dump("TAG_CH2_EXPERIMENT2_26P_INPUT_MANIFEST.json", manifest)
    dump("TAG_CH2_EXPERIMENT2_CONFIGURATION_FREEZE.json", {
        "methods": list(METHODS), "budgets": list(BUDGETS), "random_seeds": list(SEEDS),
        "dp_budget": 32, "phase1_alpha": 0.4, "configured_K": 8, "effective_K": "min(M,8)",
        "planned_records": 2080, "reference_source": "OFFLINE_REFERENCE_REPLAY_ONLY",
        "no_valid_path": "budget_consumed;no_finite_cost;working_matrix_unchanged"})
    dump("TAG_CH2_EXPERIMENT2_SOURCE_IDENTITY.json", {
        "algorithm_head_at_start": "39aa62b5525c189becb7716ee01cc3b606703a0b",
        "evaluator_binary_sha256": prior.digest(EVALUATOR),
        "evaluator_source_sha256": prior.digest(ROOT / "src/tag_ch2_path_refinement/tools/tag_ch2_offline_strategy_evaluator.cpp"),
        "offline_core_sha256": prior.digest(ROOT / "src/tag_ch2_path_refinement/src/tag_ch2_offline_evaluator.cpp"),
        "frozen_input_sha_count": len(c1_ledger), "risk_feature_sha256": prior.digest(prior.OUT / "TAG_CH2_EXPERIMENT1_RISK_FEATURES_V2.csv")})
    dump("TAG_CH2_EXPERIMENT2_REFERENCE_ORACLE_AUDIT.json", {
        "oracle": "FixedReferenceDecisionOracle", "reference_feasible_problems": 24,
        "reference_infeasible_problems": 2, "source_map_association": "NOT_VERIFIED", "l3": "NOT_GRANTED",
        "reference_matrix_access": "Evaluator input is parsed as a whole; production policy sees reference values only through Oracle.query. Final reference evaluation uses full matrix.",
        "unqueried_reference_mutation_test": "REQUIRES_T3_TEST"})
    return problems, manifest, c1_ledger


def execute_one(p, method, budget, seed):
    path = OUT / "inputs" / (p["problem_id"] + ".input")
    command = [str(EVALUATOR), "--input", str(path), "--strategy", method,
               "--query-budget", str(budget), "--dp-budget", "32", "--phase1-alpha", "0.4", "--seed", str(seed)]
    start = time.perf_counter()
    process = subprocess.run(command, capture_output=True, text=True)
    elapsed = (time.perf_counter() - start) * 1000
    if process.returncode != 0:
        raise RuntimeError(f"evaluator failed {p['problem_id']} {method} B{budget} seed{seed}: {process.stderr}")
    result = json.loads(process.stdout)
    if result["query_source"] != "OFFLINE_REFERENCE_REPLAY" or result["problem_id"] != p["problem_id"]:
        raise ValueError("evaluator identity mismatch")
    if result["queries_used"] > budget or result["additional_dp_budget_units"] > 32:
        raise ValueError("budget exceeded")
    return {"problem_id": p["problem_id"], "scene": p["scene"], "start_id": p["start_id"],
            "episode_id": p["episode_id"], "candidate_count_M": p["candidate_count_M"],
            "effective_horizon_K": p["effective_horizon_K"], "batch": p["batch"],
            "process_end_to_end_wall_time_ms_observed": elapsed, "evaluator": result}


def stage_history(problems, manifest, c1_ledger):
    old, traces = historical_comparator()
    first = [p for p in problems if p["batch"] == "FIRST"]
    planned = run_keys([p["problem_id"] for p in first])
    if len(planned) != 800 or set(planned) != set(old):
        raise ValueError("historical keyset differs from freeze")
    (OUT / "raw_runs").mkdir(exist_ok=True)
    all_mismatch = []
    for n, p in enumerate(first, 1):
        path = OUT / "raw_runs" / (p["problem_id"] + ".jsonl")
        with path.open("w") as stream:
            for method in METHODS:
                for budget in BUDGETS:
                    for seed in (SEEDS if method == "RANDOM" else (0,)):
                        key = p["problem_id"], method, budget, seed
                        rec = execute_one(p, method, budget, seed)
                        errors = compare_historical(key, rec["evaluator"], old, traces)
                        if errors:
                            all_mismatch.append({"key": key, "fields": errors})
                        stream.write(json.dumps(rec, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")
        print(f"historical replay {n}/10: {p['problem_id'][:8]}", flush=True)
    result = {"status": "EXPERIMENT2_HISTORICAL_REGRESSION_PASS" if not all_mismatch else "HISTORICAL_REGRESSION_FAIL",
              "record_count": 800, "problem_count": 10, "mismatch_count": len(all_mismatch),
              "mismatches": all_mismatch[:30], "evaluator_binary_sha256": prior.digest(EVALUATOR)}
    dump("TAG_CH2_EXPERIMENT2_HISTORICAL_REGRESSION.json", result)
    if all_mismatch:
        raise ValueError("historical regression failed; second batch forbidden")


def stage_m12(problems):
    if read_json("TAG_CH2_EXPERIMENT2_HISTORICAL_REGRESSION.json")["status"] != "EXPERIMENT2_HISTORICAL_REGRESSION_PASS":
        raise ValueError("Gate B not passed")
    selected = [p for p in problems if p["batch"] == "SECOND" and p["candidate_count_M"] == 12]
    if len(selected) != 1 or selected[0]["effective_horizon_K"] != 8:
        raise ValueError("M12 freeze mismatch")
    p = selected[0]
    path = OUT / "raw_runs" / (p["problem_id"] + ".jsonl")
    with path.open("w") as stream:
        for method in METHODS:
            for budget in BUDGETS:
                for seed in (SEEDS if method == "RANDOM" else (0,)):
                    rec = execute_one(p, method, budget, seed)
                    stream.write(json.dumps(rec, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")
    records = [json.loads(line) for line in path.open()]
    result = {"status": "EXPERIMENT2_M12_COMPATIBILITY_PASS", "problem_id": p["problem_id"],
              "candidate_count_M": 12, "effective_K": 8, "reference_relation_count": 144,
              "record_count": len(records), "max_queries_used": max(x["evaluator"]["queries_used"] for x in records),
              "max_dp_budget_units": max(x["evaluator"]["additional_dp_budget_units"] for x in records),
              "reference_feasible": any(x["evaluator"]["reference_optimal_first_targets"] for x in records)}
    dump("TAG_CH2_EXPERIMENT2_M12_COMPATIBILITY.json", result)
    if len(records) != 80 or result["max_queries_used"] > 6 or result["max_dp_budget_units"] > 32:
        raise ValueError("M12 specialty failed")


def stage_remaining(problems):
    if read_json("TAG_CH2_EXPERIMENT2_M12_COMPATIBILITY.json")["status"] != "EXPERIMENT2_M12_COMPATIBILITY_PASS":
        raise ValueError("M12 gate not passed")
    selected = [p for p in problems if p["batch"] == "SECOND" and p["candidate_count_M"] != 12]
    if len(selected) != 15:
        raise ValueError("second batch remainder mismatch")
    for n, p in enumerate(selected, 1):
        path = OUT / "raw_runs" / (p["problem_id"] + ".jsonl")
        with path.open("w") as stream:
            for method in METHODS:
                for budget in BUDGETS:
                    for seed in (SEEDS if method == "RANDOM" else (0,)):
                        rec = execute_one(p, method, budget, seed)
                        stream.write(json.dumps(rec, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")
        print(f"second batch replay {n}/15: {p['problem_id'][:8]}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", required=True, choices=("prepare", "history", "m12", "remaining"))
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    problems, manifest, ledger = identity_and_inputs()
    if args.stage == "history":
        stage_history(problems, manifest, ledger)
    elif args.stage == "m12":
        stage_m12(problems)
    elif args.stage == "remaining":
        stage_remaining(problems)
    print(json.dumps({"stage": args.stage, "status": "PASS", "problem_count": len(problems)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
