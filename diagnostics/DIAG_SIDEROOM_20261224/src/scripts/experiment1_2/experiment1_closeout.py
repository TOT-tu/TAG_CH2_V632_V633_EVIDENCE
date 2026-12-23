#!/usr/bin/env python3
"""Experiment 1 closeout from frozen outputs; no risk/DP recomputation."""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import experiment1_risk_sensitivity as prior

OUT = prior.ROOT / "TAG_CH2_EXPERIMENT1_CLOSEOUT_EXPERIMENT2_26P_20261214"
SOURCE = prior.OUT


def read(name):
    return prior.read_csv(SOURCE / name)


def write_csv(name, records):
    records = list(records)
    if not records:
        raise ValueError("empty closeout table")
    with (OUT / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def write_json(name, record):
    (OUT / name).write_text(json.dumps(record, indent=2, ensure_ascii=False, sort_keys=True) + "\n")


def run():
    OUT.mkdir(exist_ok=True)
    cohort = json.loads((SOURCE / "TAG_CH2_EXPERIMENT1_UNIFIED_COHORT_V1.json").read_text())
    risk = read("TAG_CH2_EXPERIMENT1_RISK_PROBLEM_SUMMARY.csv")
    bias = read("TAG_CH2_EXPERIMENT1_RISK_BIAS_RELATIONS.csv")
    features = read("TAG_CH2_EXPERIMENT1_RISK_FEATURE_COMPARISON.csv")
    flips = read("TAG_CH2_EXPERIMENT1_SINGLE_EDGE_REFERENCE_FLIPS.csv")
    reference = read("TAG_CH2_EXPERIMENT1_REFERENCE_FIRST_TARGET_RESULTS.csv")
    ledger = json.loads((SOURCE / "SOURCE_SHA256.json").read_text())
    for path, expected in ledger.items():
        if prior.digest(Path(path)) != expected:
            raise ValueError("frozen consumed source changed: " + path)
    if len(ledger) != 186 or len(cohort) != 26 or len(risk) != 26 or len(bias) != 910 or len(flips) != 910 or len(reference) != 26:
        raise ValueError("frozen Experiment 1 count mismatch")
    if any(len({int(x["n_relations"]) for x in features if x["scene"] == scene}) != 1 for scene in ("ALL", "bookstore", "corridor")):
        raise ValueError("feature comparison denominator mismatch")
    if {(x["scene"], x["feature"]) for x in features} != {
            (scene, feature) for scene in ("ALL", "bookstore", "corridor")
            for feature in ("risk_score", "occupied_ratio", "unknown_ratio", "cost_exposure")}:
        raise ValueError("feature comparison rows mismatch")
    by_risk = {r["problem_id"]: r for r in risk}
    by_ref = {r["problem_id"]: r for r in reference}
    by_flips = defaultdict(list)
    for r in flips:
        by_flips[r["problem_id"]].append(r)
    risk_table, impact, ref_table = [], [], []
    for p in cohort:
        pid = p["problem_id"]
        r = by_risk[pid]
        raw = by_flips[pid]
        risk_table.append({"problem_id": pid, "scene": p["scene"], "start_id": p["start_id"],
                           "episode_id": p["episode_id"], "candidate_count_M": p["candidate_count_M"],
                           "valid_success_relations": r["valid_success_count"],
                           "spearman_rho": r["spearman_rho_descriptive"],
                           "risk_status": "COMPUTABLE" if r["spearman_rho_descriptive"] else "NOT_COMPUTABLE"})
        impact.append({"scene": p["scene"], "start_id": p["start_id"], "episode_id": p["episode_id"],
                       "problem_id": pid, "candidate_count_M": p["candidate_count_M"],
                       "finite_reference_relations": sum(x["reference_status"] == "SUCCESS" for x in raw),
                       "finite_critical_relations": sum(bool(x["critical_delta"]) for x in raw),
                       "single_edge_strict_flip_count": sum(x["flip_state"] == "STRICT_FLIP" for x in raw),
                       "single_edge_no_flip_count": sum(x["flip_state"] == "NO_FLIP" for x in raw),
                       "unreachable_relation_count": sum(x["reference_status"] == "NO_VALID_PATH" for x in raw),
                       "unreachable_first_change_count": sum(x["flip_state"] == "UNREACHABLE_FIRST_TARGET_CHANGE" for x in raw)})
        fr = by_ref[pid]
        ref_table.append({"problem_id": pid, "scene": p["scene"], "start_id": p["start_id"],
                          "episode_id": p["episode_id"], "M": p["candidate_count_M"],
                          "K": p["effective_horizon_K"], "heuristic_first_target": fr["baseline_first"],
                          "reference_optimal_first_targets": fr["reference_tied"],
                          "reference_feasible": fr["reference_decision_status"] == "FEASIBLE",
                          "first_target_consistent": fr["first_target_consistent"] if fr["reference_decision_status"] == "FEASIBLE" else "NOT_EVALUABLE"})
    if sum(int(x["single_edge_strict_flip_count"]) for x in impact) != 32:
        raise ValueError("strict flip count changed")
    if sum(x["reference_feasible"] for x in ref_table) != 24:
        raise ValueError("reference feasibility changed")
    counts = Counter("positive" if x["spearman_rho"] and float(x["spearman_rho"]) > 0 else
                     "negative" if x["spearman_rho"] and float(x["spearman_rho"]) < 0 else
                     "zero_or_uncomputable" for x in risk_table)
    if counts != {"positive": 21, "negative": 4, "zero_or_uncomputable": 1}:
        raise ValueError("problem risk distribution changed")
    write_csv("TAG_CH2_EXPERIMENT1_PROBLEM_LEVEL_RISK_CLOSEOUT.csv", risk_table)
    write_csv("TAG_CH2_EXPERIMENT1_RISK_FEATURE_COMPARISON_CLOSEOUT.csv", features)
    write_csv("TAG_CH2_EXPERIMENT1_DECISION_IMPACT_SUMMARY.csv", impact)
    write_csv("TAG_CH2_EXPERIMENT1_REFERENCE_DECISION_SUMMARY.csv", ref_table)
    figure = OUT / "figures"
    figure.mkdir(exist_ok=True)
    for scene, color in (("bookstore", "#175f95"), ("corridor", "#d27929")):
        rows = [(i, x) for i, x in enumerate(risk_table, 1) if x["scene"] == scene and x["spearman_rho"]]
        plt.scatter([i for i, _ in rows], [float(x["spearman_rho"]) for _, x in rows],
                    color=color, label=scene, s=35)
    plt.axhline(0, color="black", linewidth=0.7)
    plt.xlabel("Frozen Problem index (1–26)")
    plt.ylabel("Within-Problem Spearman rho")
    plt.legend()
    plt.tight_layout()
    plt.savefig(figure / "fig_experiment1_problem_level_risk_distribution.png", dpi=160)
    plt.savefig(figure / "fig_experiment1_problem_level_risk_distribution.svg")
    svg = figure / "fig_experiment1_problem_level_risk_distribution.svg"
    svg.write_text("\n".join(line.rstrip() for line in svg.read_text().splitlines()) + "\n")
    plt.close()
    audit = json.loads((OUT / "TAG_CH2_EXPERIMENT1_EVIDENCE_SHA_AUDIT.json").read_text())
    write_json("TAG_CH2_EXPERIMENT1_CLOSEOUT_RESULT.json", {
        "status": "EXPERIMENT1_ANALYSIS_CLOSEOUT_COMPLETE_WITH_DECLARED_EVIDENCE_SCOPE",
        "problem_level_risk": {"status": "EXPERIMENT1_PROBLEM_LEVEL_RISK_CLOSEOUT", **counts},
        "decision_impact": {"status": "EXPERIMENT1_DECISION_IMPACT_CLOSEOUT", "strict_flip_relations": 32,
                            "strict_flip_problems": sum(int(x["single_edge_strict_flip_count"]) > 0 for x in impact),
                            "unreachable_first_changes": sum(int(x["unreachable_first_change_count"]) for x in impact)},
        "reference_decisions": {"status": "EXPERIMENT1_REFERENCE_DECISION_CLOSEOUT", "feasible": 24,
                                "infeasible": 2, "agreements": sum(x["first_target_consistent"] == "True" for x in ref_table),
                                "disagreements": sum(x["first_target_consistent"] == "False" for x in ref_table)},
        "evidence_audit": {"status": audit["status"], **audit["second_batch_summary"],
                           "historical_sha_baseline_unavailable_problems": len(audit["first_batch_other_eight"])},
        "consumed_input_sha_count": len(ledger), "reference_source_map_association": "NOT_VERIFIED",
        "formal_l3": "NOT_GRANTED"})


if __name__ == "__main__":
    run()
