#!/usr/bin/env python3
"""Aggregate the frozen production evaluator's 2080 structured offline records."""
from __future__ import annotations

import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import experiment1_risk_sensitivity as prior
from experiment2_26problem_offline_evaluation import OUT, METHODS, BUDGETS, SEEDS, run_keys


def save_csv(name, records):
    records = list(records)
    if not records:
        raise ValueError("empty output " + name)
    with (OUT / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def save_json(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")


def mean(values):
    values = [float(v) for v in values if v is not None]
    return statistics.mean(values) if values else None


def median(values):
    values = [float(v) for v in values if v is not None]
    return statistics.median(values) if values else None


def load():
    manifest = json.loads((OUT / "TAG_CH2_EXPERIMENT2_26P_INPUT_MANIFEST.json").read_text())
    expected = set(run_keys([p["problem_id"] for p in manifest]))
    records, observed = [], set()
    for p in manifest:
        path = OUT / "raw_runs" / (p["problem_id"] + ".jsonl")
        rows = [json.loads(line) for line in path.open()]
        if len(rows) != 80:
            raise ValueError("raw run count differs: " + p["problem_id"])
        for row in rows:
            d = row["evaluator"]
            key = d["problem_id"], d["strategy_id"], d["query_budget"], d["random_seed"]
            if key in observed:
                raise ValueError("duplicate run key")
            observed.add(key)
            if row["problem_id"] != p["problem_id"] or d["query_source"] != "OFFLINE_REFERENCE_REPLAY":
                raise ValueError("run identity mismatch")
            if d["queries_used"] > d["query_budget"] or d["additional_dp_budget_units"] > 32:
                raise ValueError("budget overrun")
            records.append(row)
    if expected != observed or len(records) != 2080:
        raise ValueError("2080 planned keys not exactly covered")
    return manifest, records


def flat(r):
    d = r["evaluator"]
    reference_feasible = bool(d["reference_optimal_first_targets"])
    output = d["selected_first_target"] is not None
    selected_feasible = output and d["selected_first_reference_cost"] is not None
    agreement = (d["selected_first_target"] in d["reference_optimal_first_targets"]) if reference_feasible else None
    return {"problem_id": r["problem_id"], "scene": r["scene"], "start_id": r["start_id"],
            "episode_id": r["episode_id"], "batch": r["batch"], "candidate_count_M": r["candidate_count_M"],
            "effective_horizon_K": r["effective_horizon_K"], "strategy_id": d["strategy_id"],
            "query_budget": d["query_budget"], "dp_budget": d["dp_budget"], "random_seed": d["random_seed"],
            "selected_first_target": d["selected_first_target"],
            "reference_optimal_first_targets": ";".join(map(str, d["reference_optimal_first_targets"])),
            "reference_problem_feasible": reference_feasible, "decision_output_available": output,
            "decision_reference_feasible": selected_feasible if reference_feasible else None,
            "first_target_consistent": agreement, "decision_loss": d["decision_loss"],
            "reference_optimal_cost": d["reference_optimal_cost"], "selection_status": d["selection_status"],
            "decision_mode": d["decision_mode"], "queries_used": d["queries_used"],
            "unique_queried_relations": d["unique_queried_relations"],
            "successful_admissions": d["successful_admissions"],
            "rejected_admissions": d["rejected_admissions"],
            "no_valid_path_queries": d["no_valid_path_queries"],
            "phase1_queries": d["phase1_queries"], "phase2_queries": d["phase2_queries"],
            "baseline_dp_count": d["baseline_dp_count"],
            "additional_dp_budget_units": d["additional_dp_budget_units"],
            "dp_measurement_call_count": d["dp_measurement_call_count"],
            "sensitivity_evaluation_count": d["sensitivity_evaluation_count"],
            "sensitivity_compute_count": d["sensitivity_compute_count"],
            "dp_cache_hit_count": d["dp_cache_hit_count"],
            "sensitivity_cache_hit_count": d["sensitivity_cache_hit_count"],
            "strategy_total_wall_time_ms": d["strategy_total_wall_time_ms"],
            "dp_compute_time_ms": d["dp_compute_time_ms"],
            "oracle_replay_time_ms": d["oracle_replay_time_ms"],
            "sensitivity_compute_time_ms": d["sensitivity_compute_time_ms"],
            "process_end_to_end_time_ms": d["process_end_to_end_time_ms"],
            "process_end_to_end_wall_time_ms_observed": r["process_end_to_end_wall_time_ms_observed"],
            "risk_valid": d["risk_valid"], "risk_mode_downgraded": d["risk_mode_downgraded"],
            "sensitivity_partial": d["sensitivity_partial"], "fallback_reason": d["fallback_reason"],
            "selection_basis": d["selection_basis"], "stop_reason": d["stop_reason"],
            "budget_fair_method": d["strategy_id"] != "FULL_QUERY_REFERENCE",
            "query_source": d["query_source"]}


def problem_units(rows):
    grouped = defaultdict(list)
    for r in rows:
        grouped[(r["problem_id"], r["strategy_id"], r["query_budget"])].append(r)
    units = []
    for (pid, method, budget), group in sorted(grouped.items()):
        expected = 10 if method == "RANDOM" else 1
        if len(group) != expected:
            raise ValueError("seed count mismatch")
        p = group[0]
        units.append({"problem_id": pid, "scene": p["scene"], "episode_id": p["episode_id"],
                      "candidate_count_M": p["candidate_count_M"], "strategy_id": method,
                      "query_budget": budget, "seed_count": len(group),
                      "reference_problem_feasible": p["reference_problem_feasible"],
                      "agreement_rate_within_problem": mean([int(x["first_target_consistent"]) for x in group if x["first_target_consistent"] is not None]),
                      "decision_output_rate_within_problem": mean([int(x["decision_output_available"]) for x in group]),
                      "reference_infeasible_selected_rate": mean([int(not x["decision_reference_feasible"]) for x in group if x["decision_reference_feasible"] is not None]),
                      "finite_loss_mean_within_problem": mean([x["decision_loss"] for x in group]),
                      "finite_loss_count": sum(x["decision_loss"] is not None for x in group),
                      "queries_used_mean": mean(x["queries_used"] for x in group),
                      "successful_admissions_mean": mean(x["successful_admissions"] for x in group),
                      "no_valid_path_queries_mean": mean(x["no_valid_path_queries"] for x in group),
                      "dp_budget_units_mean": mean(x["additional_dp_budget_units"] for x in group),
                      "dp_measurement_calls_mean": mean(x["dp_measurement_call_count"] for x in group),
                      "sensitivity_compute_mean": mean(x["sensitivity_compute_count"] for x in group),
                      "strategy_time_ms_mean": mean(x["strategy_total_wall_time_ms"] for x in group),
                      "oracle_replay_time_ms_mean": mean(x["oracle_replay_time_ms"] for x in group)})
    if len(units) != 26 * 7 * 5:
        raise ValueError("Problem unit count mismatch")
    return units


def aggregate(units, group_name, scene=None):
    output = []
    for method in METHODS:
        for budget in BUDGETS:
            selected = [u for u in units if u["strategy_id"] == method and u["query_budget"] == budget and
                        (scene is None or u["scene"] == scene)]
            feasible = [u for u in selected if u["reference_problem_feasible"]]
            finite_losses = [u["finite_loss_mean_within_problem"] for u in feasible if u["finite_loss_mean_within_problem"] is not None]
            output.append({"group": group_name, "scene": scene or "ALL", "strategy_id": method,
                           "query_budget": budget, "problem_count": len(selected),
                           "episode_count": len({u["episode_id"] for u in selected}),
                           "reference_feasible_problem_count": len(feasible),
                           "reference_infeasible_problem_count": len(selected) - len(feasible),
                           "agreement_rate_problem_weighted": mean(u["agreement_rate_within_problem"] for u in feasible),
                           "decision_output_rate": mean(u["decision_output_rate_within_problem"] for u in selected),
                           "reference_infeasible_selected_rate": mean(u["reference_infeasible_selected_rate"] for u in feasible),
                           "finite_loss_problem_count": len(finite_losses),
                           "finite_loss_mean": mean(finite_losses), "finite_loss_median": median(finite_losses),
                           "queries_used_mean": mean(u["queries_used_mean"] for u in selected),
                           "successful_admissions_mean": mean(u["successful_admissions_mean"] for u in selected),
                           "no_valid_path_queries_mean": mean(u["no_valid_path_queries_mean"] for u in selected),
                           "dp_budget_units_mean": mean(u["dp_budget_units_mean"] for u in selected),
                           "dp_measurement_calls_mean": mean(u["dp_measurement_calls_mean"] for u in selected),
                           "sensitivity_compute_mean": mean(u["sensitivity_compute_mean"] for u in selected),
                           "strategy_time_ms_mean": mean(u["strategy_time_ms_mean"] for u in selected),
                           "oracle_replay_time_ms_mean": mean(u["oracle_replay_time_ms_mean"] for u in selected),
                           "budget_fair_method": method != "FULL_QUERY_REFERENCE"})
    return output


def classify(h, o, f):
    if not f["reference_problem_feasible"]:
        return "REFERENCE_INFEASIBLE"
    if not h["decision_output_available"] or not o["decision_output_available"]:
        return "STRATEGY_NO_OUTPUT"
    if not h["decision_reference_feasible"] or not o["decision_reference_feasible"]:
        return "STRATEGY_REFERENCE_INFEASIBLE_TARGET"
    if h["first_target_consistent"] and o["first_target_consistent"]:
        return "BOTH_CORRECT"
    if not h["first_target_consistent"] and o["first_target_consistent"]:
        return "OURS_IMPROVES"
    if h["first_target_consistent"] and not o["first_target_consistent"]:
        return "OURS_REGRESSES"
    return "BOTH_INCORRECT"


def first_from_matrix(m, k, values):
    lines = [f"TAG_CH2_EXPERIMENT1_SENS_V1 {m} {k}"]
    for (s, t), cost in sorted(values.items()):
        lines.append(f"H {s} {t} {cost:.17g}")
    result = prior.call_worker(prior.SENS_WORKER, "FIRST", "\n".join(lines) + "\n")
    if len(result) != 1:
        raise ValueError("FIRST worker returned unexpected rows")
    fields = result[0].split("\t")
    return None if fields[1] == "NA" else int(fields[1])


def reconstruct(run, manifest):
    d = run["evaluator"]
    p = manifest[run["problem_id"]]
    m, k = p["candidate_count_M"], p["effective_horizon_K"]
    values = {}
    for line in (prior.ROOT / p["evaluator_input_path"]).read_text().splitlines():
        f = line.split("\t")
        if f[0] == "heuristic":
            values[(int(f[1]), int(f[2]))] = float(f[3])
    baseline = first_from_matrix(m, k, values)
    steps = []
    for q in d["query_trace"]:
        edge = q["source_node_id"], q["target_node_id"]
        before = values[edge]
        if not math.isclose(before, q["cost_before"], rel_tol=1e-10, abs_tol=1e-10):
            raise ValueError("working matrix trace cost_before mismatch")
        if q["reference_status"] == "SUCCESS" and q["admission_status"] not in ("NO_RESULT", "REJECTED"):
            values[edge] = float(q["cost_after"])
        elif not math.isclose(before, q["cost_after"], rel_tol=1e-10, abs_tol=1e-10):
            raise ValueError("failed query altered working matrix")
        steps.append({"phase": q["phase"], "edge": list(edge), "reference_status": q["reference_status"],
                      "admission_status": q["admission_status"], "matrix_revision": q["matrix_revision"],
                      "cost_before": q["cost_before"], "cost_after": q["cost_after"],
                      "first_after": first_from_matrix(m, k, values)})
    final_reconstructed = first_from_matrix(m, k, values)
    phase1 = [s for s in steps if s["phase"] == "PHASE1"]
    phase2 = [s for s in steps if s["phase"] == "PHASE2"]
    return {"baseline_first": baseline, "steps": steps, "phase1_last_first": phase1[-1]["first_after"] if phase1 else baseline,
            "phase2_last_first": phase2[-1]["first_after"] if phase2 else (phase1[-1]["first_after"] if phase1 else baseline),
            "final_reconstructed_first": final_reconstructed,
            "matches_evaluator_final": final_reconstructed == d["selected_first_target"]}


def comparisons(flat_rows, raw, manifest):
    deterministic = {(r["problem_id"], r["strategy_id"], r["query_budget"]): r for r in flat_rows if r["strategy_id"] != "RANDOM"}
    raw_by = {(r["problem_id"], r["evaluator"]["strategy_id"], r["evaluator"]["query_budget"]): r for r in raw if r["evaluator"]["strategy_id"] != "RANDOM"}
    problem, regressions, improvements, stage, complement = [], [], [], [], []
    for pid in sorted(manifest):
        for budget in BUDGETS:
            h, o, f = (deterministic[(pid, method, budget)] for method in ("HEURISTIC_DP", "TWO_STAGE_OURS", "FULL_QUERY_REFERENCE"))
            one, risk, sens = (deterministic[(pid, method, budget)] for method in ("ONE_STAGE_ADAPTIVE", "RISK_ONLY", "SENSITIVITY_ONLY"))
            category = classify(h, o, f)
            row = {"problem_id": pid, "scene": h["scene"], "episode_id": h["episode_id"],
                   "candidate_count_M": h["candidate_count_M"], "query_budget": budget,
                   "classification": category, "reference_problem_feasible": f["reference_problem_feasible"],
                   "reference_optimal_first_targets": f["reference_optimal_first_targets"],
                   "heuristic_first": h["selected_first_target"], "ours_first": o["selected_first_target"],
                   "heuristic_agreement": h["first_target_consistent"], "ours_agreement": o["first_target_consistent"],
                   "heuristic_reference_feasible": h["decision_reference_feasible"],
                   "ours_reference_feasible": o["decision_reference_feasible"],
                   "heuristic_loss": h["decision_loss"], "ours_loss": o["decision_loss"],
                   "ours_queries_used": o["queries_used"], "ours_phase1_queries": o["phase1_queries"],
                   "ours_phase2_queries": o["phase2_queries"], "ours_fallback_reason": o["fallback_reason"]}
            problem.append(row)
            if category in ("OURS_REGRESSES", "OURS_IMPROVES"):
                run = raw_by[(pid, "TWO_STAGE_OURS", budget)]
                trace = reconstruct(run, manifest)
                opts = set(int(x) for x in f["reference_optimal_first_targets"].split(";") if x)
                phase1_good = trace["phase1_last_first"] in opts
                phase2_good = trace["phase2_last_first"] in opts
                detail = {**row, "baseline_first_reconstructed": trace["baseline_first"],
                          "phase1_last_first": trace["phase1_last_first"],
                          "phase2_last_first": trace["phase2_last_first"],
                          "final_reconstructed_first": trace["final_reconstructed_first"],
                          "reconstruction_matches_final": trace["matches_evaluator_final"],
                          "phase1_result_correct": phase1_good, "phase2_result_correct": phase2_good,
                          "phase1_effect": "INTRODUCED_REGRESSION" if h["first_target_consistent"] and not phase1_good else
                          "IMPROVED" if not h["first_target_consistent"] and phase1_good else "NO_CORRECTNESS_CHANGE",
                          "phase2_effect": "INTRODUCED_REGRESSION" if phase1_good and not phase2_good else
                          "CORRECTED" if not phase1_good and phase2_good else "NO_CORRECTNESS_CHANGE",
                          "query_steps_json": json.dumps(trace["steps"], separators=(",", ":")),
                          "selection_trace_json": json.dumps(run["evaluator"]["selection_trace"], separators=(",", ":")),
                          "risk_mode_downgraded": o["risk_mode_downgraded"],
                          "sensitivity_partial": o["sensitivity_partial"],
                          "selection_basis": o["selection_basis"],
                          "unqueried_competitive_edges": "NOT_ASSESSED_AS_CAUSAL"}
                (regressions if category == "OURS_REGRESSES" else improvements).append(detail)
            stage.append({"problem_id": pid, "scene": h["scene"], "episode_id": h["episode_id"],
                          "query_budget": budget, "one_stage_agreement": one["first_target_consistent"],
                          "two_stage_agreement": o["first_target_consistent"],
                          "one_stage_loss": one["decision_loss"], "two_stage_loss": o["decision_loss"],
                          "one_stage_queries_used": one["queries_used"], "two_stage_queries_used": o["queries_used"],
                          "one_stage_dp_budget_units": one["additional_dp_budget_units"],
                          "two_stage_dp_budget_units": o["additional_dp_budget_units"],
                          "one_stage_time_ms": one["strategy_total_wall_time_ms"],
                          "two_stage_time_ms": o["strategy_total_wall_time_ms"],
                          "one_stage_edges": ";".join(f"{q['source_node_id']}->{q['target_node_id']}" for q in raw_by[(pid, "ONE_STAGE_ADAPTIVE", budget)]["evaluator"]["query_trace"]),
                          "two_stage_edges": ";".join(f"{q['source_node_id']}->{q['target_node_id']}" for q in raw_by[(pid, "TWO_STAGE_OURS", budget)]["evaluator"]["query_trace"])})
            complement.append({"problem_id": pid, "scene": h["scene"], "episode_id": h["episode_id"],
                               "query_budget": budget, "risk_only_agreement": risk["first_target_consistent"],
                               "sensitivity_only_agreement": sens["first_target_consistent"],
                               "two_stage_agreement": o["first_target_consistent"],
                               "risk_only_loss": risk["decision_loss"],
                               "sensitivity_only_loss": sens["decision_loss"], "two_stage_loss": o["decision_loss"],
                               "risk_mode_downgraded": o["risk_mode_downgraded"],
                               "sensitivity_partial": o["sensitivity_partial"],
                               "fallback_reason": o["fallback_reason"], "selection_basis": o["selection_basis"],
                               "both_single_metrics_better_than_ours":
                               bool(risk["first_target_consistent"] and sens["first_target_consistent"] and not o["first_target_consistent"])
                               if f["reference_problem_feasible"] else None})
    return problem, regressions, improvements, stage, complement


def plot(budget_summary, scene_summary, problem):
    directory = OUT / "figures"
    directory.mkdir(exist_ok=True)
    fair = [m for m in METHODS if m != "FULL_QUERY_REFERENCE"]
    colors = dict(zip(fair, ("#444444", "#b19447", "#ad5150", "#6d59a3", "#348c83", "#17649a")))
    by = {(r["scene"], r["strategy_id"], r["query_budget"]): r for r in budget_summary + scene_summary}
    def save(name):
        plt.tight_layout()
        plt.savefig(directory / (name + ".png"), dpi=160)
        plt.savefig(directory / (name + ".svg"))
        svg = directory / (name + ".svg")
        svg.write_text("\n".join(x.rstrip() for x in svg.read_text().splitlines()) + "\n")
        plt.close()
    for method in fair:
        plt.plot(BUDGETS, [by[("ALL", method, b)]["agreement_rate_problem_weighted"] for b in BUDGETS],
                 marker="o", label=method, color=colors[method])
    plt.ylim(0, 1)
    plt.xlabel("Query budget Bq")
    plt.ylabel("First-target agreement (24 reference-feasible Problems)")
    plt.legend(fontsize=7)
    save("fig1_budget_agreement")
    fig, ax = plt.subplots()
    for method in fair:
        ax.plot(BUDGETS, [by[("ALL", method, b)]["finite_loss_mean"] for b in BUDGETS],
                marker="o", label=method, color=colors[method])
    ax.set_xlabel("Query budget Bq")
    ax.set_ylabel("Mean finite decision loss")
    ax2 = ax.twinx()
    ax2.plot(BUDGETS, [by[("ALL", "TWO_STAGE_OURS", b)]["reference_infeasible_selected_rate"] for b in BUDGETS],
             linestyle="--", color="black", label="Ours infeasible selected target")
    ax2.set_ylabel("Ours infeasible selected-target rate")
    ax.legend(fontsize=7, loc="upper left")
    save("fig2_budget_loss_and_infeasibility")
    for method in fair:
        plt.plot(BUDGETS, [by[("ALL", method, b)]["queries_used_mean"] for b in BUDGETS],
                 marker="o", label=method, color=colors[method])
    plt.xlabel("Query budget Bq")
    plt.ylabel("Mean actual queries (success + no path)")
    plt.legend(fontsize=7)
    save("fig3_actual_queries")
    for label, field, style in (("DP budget units", "dp_budget_units_mean", "-"),
                                ("DP calls", "dp_measurement_calls_mean", "--"),
                                ("Sensitivity computes", "sensitivity_compute_mean", ":")):
        plt.plot(BUDGETS, [by[("ALL", "TWO_STAGE_OURS", b)][field] for b in BUDGETS],
                 marker="o", linestyle=style, label="Ours " + label)
    plt.xlabel("Query budget Bq")
    plt.ylabel("Mean count per Problem (distinct units)")
    plt.legend(fontsize=8)
    save("fig4_dp_compute")
    classes = ("BOTH_CORRECT", "OURS_IMPROVES", "OURS_REGRESSES", "BOTH_INCORRECT",
               "STRATEGY_REFERENCE_INFEASIBLE_TARGET", "STRATEGY_NO_OUTPUT", "REFERENCE_INFEASIBLE")
    bottom = [0] * len(BUDGETS)
    for category in classes:
        counts = [sum(r["query_budget"] == b and r["classification"] == category for r in problem) for b in BUDGETS]
        plt.bar(BUDGETS, counts, bottom=bottom, label=category)
        bottom = [a + b for a, b in zip(bottom, counts)]
    plt.xlabel("Query budget Bq")
    plt.ylabel("Problems (n=26 per budget)")
    plt.legend(fontsize=6, loc="upper left", bbox_to_anchor=(1.02, 1))
    save("fig5_ours_improvement_regression")
    for scene, marker in (("bookstore", "o"), ("corridor", "s")):
        for method in ("HEURISTIC_DP", "TWO_STAGE_OURS"):
            plt.plot(BUDGETS, [by[(scene, method, b)]["agreement_rate_problem_weighted"] for b in BUDGETS],
                     marker=marker, label=scene + " " + method)
    plt.ylim(0, 1)
    plt.xlabel("Query budget Bq")
    plt.ylabel("First-target agreement (reference-feasible Problems)")
    plt.legend(fontsize=7)
    save("fig6_scene_comparison")


def run():
    manifest_list, raw = load()
    manifest = {p["problem_id"]: p for p in manifest_list}
    flat_rows = [flat(r) for r in raw]
    units = problem_units(flat_rows)
    budget_summary = aggregate(units, "OVERALL")
    scene_summary = aggregate(units, "SCENE", "bookstore") + aggregate(units, "SCENE", "corridor")
    problem, regressions, improvements, stage, complement = comparisons(flat_rows, raw, manifest)
    save_csv("TAG_CH2_EXPERIMENT2_STRATEGY_RUNS.csv", flat_rows)
    with (OUT / "TAG_CH2_EXPERIMENT2_QUERY_TRACES.jsonl").open("w") as stream:
        for r in raw:
            d = r["evaluator"]
            stream.write(json.dumps({"problem_id": r["problem_id"], "strategy_id": d["strategy_id"],
                                     "query_budget": d["query_budget"], "random_seed": d["random_seed"],
                                     "query_trace": d["query_trace"], "selection_trace": d["selection_trace"]},
                                    ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")
    save_csv("TAG_CH2_EXPERIMENT2_BUDGET_SUMMARY.csv", budget_summary)
    save_csv("TAG_CH2_EXPERIMENT2_SCENE_SUMMARY.csv", scene_summary)
    save_csv("TAG_CH2_EXPERIMENT2_PROBLEM_UNITS.csv", units)
    save_csv("TAG_CH2_EXPERIMENT2_PROBLEM_COMPARISON.csv", problem)
    if regressions:
        save_csv("TAG_CH2_EXPERIMENT2_DECISION_REGRESSION_CASES.csv", regressions)
    if improvements:
        save_csv("TAG_CH2_EXPERIMENT2_DECISION_IMPROVEMENT_CASES.csv", improvements)
    save_csv("TAG_CH2_EXPERIMENT2_ONE_STAGE_TWO_STAGE_COMPARISON.csv", stage)
    save_csv("TAG_CH2_EXPERIMENT2_RISK_SENSITIVITY_COMPLEMENTARITY.csv", complement)
    save_csv("TAG_CH2_EXPERIMENT2_RUNTIME_COST_SUMMARY.csv", [{k: r[k] for k in
        ("scene", "strategy_id", "query_budget", "problem_count", "strategy_time_ms_mean",
         "oracle_replay_time_ms_mean", "dp_budget_units_mean", "dp_measurement_calls_mean", "sensitivity_compute_mean")}
        for r in budget_summary + scene_summary])
    plot(budget_summary, scene_summary, problem)
    counts = {str(b): dict(Counter(r["classification"] for r in problem if r["query_budget"] == b)) for b in BUDGETS}
    save_json("TAG_CH2_EXPERIMENT2_26P_EVALUATION_RESULT.json", {
        "status": "EXPERIMENT2_26P_OFFLINE_EVALUATION_COMPLETE", "raw_record_count": len(raw),
        "problem_count": len(manifest), "episode_count": len({p["episode_id"] for p in manifest.values()}),
        "method_count": len(METHODS), "budget_count": len(BUDGETS), "random_seed_count": len(SEEDS),
        "classification_by_budget": counts, "regression_case_count": len(regressions),
        "improvement_case_count": len(improvements),
        "regression_reconstruction_match_count": sum(x["reconstruction_matches_final"] for x in regressions),
        "improvement_reconstruction_match_count": sum(x["reconstruction_matches_final"] for x in improvements),
        "reference_infeasible_problem_count": 2, "source_map_association": "NOT_VERIFIED",
        "l3": "NOT_GRANTED", "time_semantics": "OFFLINE_ORACLE_REPLAY_NOT_REAL_PLANNER"})


if __name__ == "__main__":
    run()
