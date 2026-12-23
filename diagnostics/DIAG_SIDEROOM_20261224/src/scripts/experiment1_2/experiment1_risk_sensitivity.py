#!/usr/bin/env python3
"""Offline Experiment 1 analysis. No ROS or Planner calls.

The production risk worker and production exact-K competition are called before
the reference relation tables are loaded. Reference labels enter only in join().
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.stats import spearmanr

ROOT = Path(__file__).resolve().parents[2]
FIRST = ROOT / "TAG_CH2_EXPERIMENT1_2_REAL_DATA_EVALUATION_20261213"
SECOND = ROOT / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_20261214"
OUT = ROOT / "TAG_CH2_EXPERIMENT1_RISK_SENSITIVITY_EVALUATION_20261214"
RISK_WORKER = ROOT / "build/tag_ch2_a4/tag_ch2_risk_export_worker"
SENS_WORKER = ROOT / "build/tag_ch2_a4/tag_ch2_experiment1_sensitivity_worker"
INPUT_NAMES = ("problem_manifest.json", "candidate_pool.json", "directed_relations.csv", "query_configuration.json",
               "map_identity.json", "occupancy_grid.bin", "raw_costmap.bin")
RISK_KEYS = ("risk_score", "occupied_ratio", "unknown_ratio", "cost_exposure")


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def save_json(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, sort_keys=True,
                                       ensure_ascii=False, allow_nan=False) + "\n")


def save_csv(name, rows):
    rows = list(rows)
    if not rows:
        raise ValueError("empty output: " + name)
    with (OUT / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path):
    with open(path, newline="") as stream:
        return list(csv.DictReader(stream))


def finite(value):
    return value is not None and math.isfinite(float(value))


def optional(value):
    return None if value is None or value in ("", "NA", "-") else float(value)


def legal(m):
    return {(s, t) for s in range(m + 1) for t in range(1, m + 1) if s != t}


def c1_metadata():
    """Only C1 input and cohort identity; no reference relation is opened here."""
    a = json.loads((FIRST / "TAG_CH2_EXPERIMENT1_2_REAL_DATASET_V1.json").read_text())
    b = json.loads((SECOND / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_DATASET_V1.json").read_text())
    problems = []
    for batch, group in (("FIRST", a["problems"]), ("SECOND", b["problems"])):
        for item in group:
            path = Path(item.get("c1_source_directory", item.get("source_c1_path")))
            pool = json.loads((path / "candidate_pool.json").read_text())
            conf = json.loads((path / "query_configuration.json").read_text())
            identity = json.loads((path / "map_identity.json").read_text())
            relations = read_csv(path / "directed_relations.csv")
            m = int(pool["candidate_count"])
            k = int(conf["effective_horizon"])
            edges = {(int(r["source_node_id"]), int(r["target_node_id"])) for r in relations}
            if edges != legal(m) or len(relations) != m * m or k != min(m, int(conf["configured_horizon"])):
                raise ValueError("C1 relation or K mismatch: " + item["problem_id"])
            start = item.get("start_id") or ("BOOKSTORE_S0" if item["scene"] == "bookstore" else "CORRIDOR_S0")
            problems.append({"problem_id": item["problem_id"], "batch": batch, "scene": item["scene"],
                             "start_id": start, "episode_id": item["episode_id"],
                             "run_id": str(item["run_id"]), "stage": item.get("stage") or "HISTORICAL_SELECTION",
                             "candidate_count_M": m, "effective_horizon_K": k, "c1_path": str(path),
                             "c1_source_sha": item.get("source_c1_sha256", item.get("c1_map_identity_sha256")),
                             "c1_manifest_sha256": digest(path / "problem_manifest.json") if (path / "problem_manifest.json").exists() else None,
                             "c2_context_id": item.get("c2_context_id", item.get("context_id")),
                             "c3_reference_identity": item.get("reference_matrix_id", item.get("batch_id")),
                             "configuration": conf["values"], "pool": pool, "map": identity, "c1_relations": relations})
    if len(problems) != 26 or len({p["problem_id"] for p in problems}) != 26:
        raise ValueError("cohort identity mismatch")
    return problems


def risk_request(p):
    occ = p["map"]["occupancy"]["geometry"]
    cost = p["map"]["cost"]["geometry"]
    def geom(label, g):
        return f"{label} {g['width']} {g['height']} {g['resolution']:.17g} {g['origin_x']:.17g} {g['origin_y']:.17g} {g['origin_yaw']:.17g}"
    c = p["configuration"]
    lines = ["TAG_CH2_RISK_WORKER_V1", geom("OCC", occ), geom("COST", cost),
             f"RISK {c['corridor_half_width_m']:.17g} {c['occupied_threshold']} {c['risk_weight_occupied']:.17g} {c['risk_weight_unknown']:.17g} {c['risk_weight_navigation_cost']:.17g}",
             f"EDGE_COUNT {p['candidate_count_M'] ** 2}"]
    for r in sorted(p["c1_relations"], key=lambda r: (int(r["source_node_id"]), int(r["target_node_id"]))):
        lines.append("EDGE {} {} {} {} {} {}".format(r["source_node_id"], r["target_node_id"],
                     r["requested_start_x"], r["requested_start_y"], r["requested_goal_x"], r["requested_goal_y"]))
    return "\n".join(lines) + "\n"


def sensitivity_input(p, references=None):
    lines = [f"TAG_CH2_EXPERIMENT1_SENS_V1 {p['candidate_count_M']} {p['effective_horizon_K']}"]
    for r in sorted(p["c1_relations"], key=lambda r: (int(r["source_node_id"]), int(r["target_node_id"]))):
        lines.append(f"H {r['source_node_id']} {r['target_node_id']} {float(r['heuristic_cost']):.17g}")
    if references is not None:
        for r in sorted(references, key=lambda r: (int(r["source_node_id"]), int(r["target_node_id"]))):
            value = "NO_VALID_PATH" if r["reference_status"] == "NO_VALID_PATH" else f"{float(r['reference_cost']):.17g}"
            lines.append(f"R {r['source_node_id']} {r['target_node_id']} {value}")
    return "\n".join(lines) + "\n"


def call_worker(binary, mode, content, path=None):
    with tempfile.TemporaryDirectory(prefix="tag_ch2_experiment1_") as td:
        request = Path(td) / "request.txt"
        request.write_text(content)
        args = [str(binary)]
        if mode:
            args.append(mode)
        args.append(str(request))
        if path:
            args.extend(str(Path(path) / name) for name in ("occupancy_grid.bin", "raw_costmap.bin"))
        return subprocess.run(args, check=True, capture_output=True, text=True).stdout.splitlines()


def score_c1(p):
    rlines = call_worker(RISK_WORKER, None, risk_request(p), p["c1_path"])
    if rlines[0] != "TAG_CH2_RISK_RESULT_V1" or len(rlines) != p["candidate_count_M"] ** 2 + 1:
        raise ValueError("risk worker output count mismatch")
    risk = []
    for line in rlines[1:]:
        x = line.split()
        risk.append({"problem_id": p["problem_id"], "batch": p["batch"], "scene": p["scene"],
                     "start_id": p["start_id"], "episode_id": p["episode_id"],
                     "source_node_id": int(x[1]), "target_node_id": int(x[2]), "feature_status": x[3],
                     "corridor_cell_count": int(x[4]), "occupied_ratio": optional(x[7]),
                     "unknown_ratio": optional(x[8]), "cost_sample_coverage": optional(x[10]),
                     "cost_exposure": optional(x[11]), "risk_score": optional(x[12]),
                     "status_reason": x[14], "risk_input_sha256": hashlib.sha256(risk_request(p).encode()).hexdigest()})
    slines = call_worker(SENS_WORKER, "BASE", sensitivity_input(p))
    baseline = slines[0].split("\t")
    sens = []
    for line in slines[1:]:
        x = line.split("\t")
        sens.append({"problem_id": p["problem_id"], "batch": p["batch"], "scene": p["scene"],
                     "start_id": p["start_id"], "episode_id": p["episode_id"],
                     "source_node_id": int(x[1]), "target_node_id": int(x[2]), "sensitivity_state": x[3],
                     "sensitivity_score": float(x[4]), "critical_delta": optional(x[5]),
                     "incumbent_first": int(x[6]), "competing_first": int(x[7]),
                     "baseline_first": optional(baseline[1]), "baseline_tied": baseline[2],
                     "baseline_gap": optional(baseline[3]),
                     "sensitivity_input_sha256": hashlib.sha256(sensitivity_input(p).encode()).hexdigest()})
    if len(sens) != p["candidate_count_M"] ** 2:
        raise ValueError("sensitivity worker output count mismatch")
    return risk, sens


def reference_rows():
    first = read_csv(FIRST / "TAG_CH2_EXPERIMENT1_2_REFERENCE_RELATIONS.csv")
    second = read_csv(SECOND / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_RELATIONS.csv")
    for r in first:
        r["batch"] = "FIRST"
    for r in second:
        r["batch"] = "SECOND"
    return first + second


def validate_references(problems, refs):
    by_id = defaultdict(list)
    for r in refs:
        by_id[r["problem_id"]].append(r)
        if r["reference_status"] == "SUCCESS":
            if not finite(r["reference_cost"]) or not finite(r["reference_path_length"]):
                raise ValueError("SUCCESS reference not finite")
        elif r["reference_status"] == "NO_VALID_PATH":
            if r["reference_cost"] or r["reference_path_length"]:
                raise ValueError("fabricated unreachable cost")
        else:
            raise ValueError("unexpected reference status")
    if len(refs) != 910 or Counter(r["reference_status"] for r in refs) != {"SUCCESS": 855, "NO_VALID_PATH": 55}:
        raise ValueError("reference count/status mismatch")
    for p in problems:
        rows = by_id[p["problem_id"]]
        edges = [(int(r["source_node_id"]), int(r["target_node_id"])) for r in rows]
        if len(rows) != p["candidate_count_M"] ** 2 or set(edges) != legal(p["candidate_count_M"]) or len(set(edges)) != len(edges):
            raise ValueError("reference edge identity mismatch")
        c1 = {(int(r["source_node_id"]), int(r["target_node_id"])): float(r["heuristic_cost"]) for r in p["c1_relations"]}
        for r in rows:
            edge = int(r["source_node_id"]), int(r["target_node_id"])
            value = r.get("heuristic_cost", r.get("c1_heuristic_cost"))
            if not math.isclose(c1[edge], float(value), rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError("reference/C1 heuristic mismatch")
    return by_id


def summarize_stats(rows, measure, target):
    usable = [r for r in rows if finite(r.get(measure)) and finite(r.get(target))]
    xs = [float(r[measure]) for r in usable]
    ys = [float(r[target]) for r in usable]
    rho = float(spearmanr(xs, ys).correlation) if len(xs) >= 3 and len(set(xs)) > 1 and len(set(ys)) > 1 else None
    return {"n_relations": len(usable), "spearman_rho_descriptive": rho}


def main():
    OUT.mkdir(exist_ok=True)
    problems = c1_metadata()
    config = {json.dumps({k: p["configuration"][k] for k in ("distance_weight", "sensor_range_m", "gain_exponent", "start_tolerance_m", "goal_tolerance_m", "cost_epsilon", "corridor_half_width_m", "occupied_threshold", "risk_weight_occupied", "risk_weight_unknown", "risk_weight_navigation_cost")}, sort_keys=True) for p in problems}
    if len(config) != 1:
        raise ValueError("production configuration mismatch")
    source_paths = [FIRST / "TAG_CH2_EXPERIMENT1_2_REAL_DATASET_V1.json", FIRST / "TAG_CH2_EXPERIMENT1_2_REFERENCE_RELATIONS.csv",
                    SECOND / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_DATASET_V1.json",
                    SECOND / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_RELATIONS.csv"]
    source_paths += [Path(p["c1_path"]) / n for p in problems for n in INPUT_NAMES]
    source_sha_before = {str(path): digest(path) for path in source_paths}
    risk_rows, sens_rows = [], []
    for n, p in enumerate(problems, 1):
        risks, sens = score_c1(p)
        risk_rows.extend(risks)
        sens_rows.extend(sens)
        print(f"C1 scored {n}/26: {p['problem_id'][:8]}", flush=True)
    # Reference tables are read only after all scores are frozen in memory.
    references = reference_rows()
    ref_by = validate_references(problems, references)
    rmap = {(r["problem_id"], int(r["source_node_id"]), int(r["target_node_id"])): r for r in references}
    smap = {(r["problem_id"], r["source_node_id"], r["target_node_id"]): r for r in sens_rows}
    joined, flips, full_results = [], [], []
    for p in problems:
        pid = p["problem_id"]
        validation = call_worker(SENS_WORKER, "VALIDATE", sensitivity_input(p, ref_by[pid]))
        baseline, full = validation[0].split("\t"), validation[1].split("\t")
        full_results.append({"problem_id": pid, "batch": p["batch"], "scene": p["scene"], "episode_id": p["episode_id"],
                             "baseline_first": optional(baseline[1]), "baseline_tied": baseline[2],
                             "reference_first": optional(full[1]), "reference_tied": full[2],
                             "first_target_consistent": int(baseline[1]) in {int(x) for x in full[2].split(',')} if baseline[1] != "NA" and full[2] != "NA" else None,
                             "reference_decision_status": "FEASIBLE" if full[1] != "NA" else "NO_FEASIBLE_REFERENCE_DECISION"})
        for line in validation[2:]:
            x = line.split("\t")
            key = (pid, int(x[1]), int(x[2]))
            ref = rmap[key]
            s = smap[key]
            heur = next(float(y["heuristic_cost"]) for y in p["c1_relations"] if
                        int(y["source_node_id"]) == key[1] and int(y["target_node_id"]) == key[2])
            correction = float(ref["reference_cost"]) - heur if ref["reference_status"] == "SUCCESS" else None
            row = {"problem_id": pid, "batch": p["batch"], "scene": p["scene"], "start_id": p["start_id"],
                   "episode_id": p["episode_id"], "source_node_id": key[1], "target_node_id": key[2],
                   "reference_status": ref["reference_status"], "heuristic_cost": heur,
                   "reference_cost": optional(ref["reference_cost"]), "correction_delta": correction,
                   "correction_direction": "UNREACHABLE" if correction is None else ("POSITIVE" if correction > 1e-9 else "NEGATIVE" if correction < -1e-9 else "ZERO"),
                   "baseline_first": optional(baseline[1]), "baseline_tied": baseline[2],
                   "corrected_first": optional(x[3]), "corrected_tied": x[4], "flip_state": x[5],
                   "sensitivity_state": s["sensitivity_state"], "sensitivity_score": s["sensitivity_score"],
                   "critical_delta": s["critical_delta"], "baseline_gap": s["baseline_gap"]}
            flips.append(row)
    for r in risk_rows:
        key = (r["problem_id"], r["source_node_id"], r["target_node_id"])
        ref = rmap[key]
        heur = next(float(y["heuristic_cost"]) for y in next(p for p in problems if p["problem_id"] == r["problem_id"])["c1_relations"] if int(y["source_node_id"]) == key[1] and int(y["target_node_id"]) == key[2])
        cost = optional(ref["reference_cost"])
        path = optional(ref["reference_path_length"])
        joined.append({**r, "reference_status": ref["reference_status"], "heuristic_cost": heur,
                       "reference_cost": cost, "reference_path_length": path,
                       "abs_unified_cost_bias": abs(cost - heur) if cost is not None else None,
                       "signed_unified_cost_bias": cost - heur if cost is not None else None,
                       "abs_path_length_difference": abs(path - heur) if path is not None else None,
                       "reference_recomputation_error": optional(ref.get("absolute_cost_difference"))})
    if {str(path): digest(path) for path in source_paths} != source_sha_before:
        raise ValueError("frozen source mutated")
    output(problems, source_sha_before, risk_rows, sens_rows, joined, flips, full_results, config)


def output(problems, source_sha, risk, sens, joined, flips, full, config):
    cohort = [{k: p[k] for k in ("problem_id", "batch", "scene", "start_id", "episode_id", "run_id", "stage",
                                      "candidate_count_M", "effective_horizon_K", "c1_path", "c1_source_sha", "c1_manifest_sha256", "c2_context_id", "c3_reference_identity")} for p in problems]
    save_json("TAG_CH2_EXPERIMENT1_UNIFIED_COHORT_V1.json", cohort)
    save_json("TAG_CH2_EXPERIMENT1_FIRST_BATCH_REUSE_AUDIT.json", {"problem_count": sum(p["batch"] == "FIRST" for p in problems),
              "risk_historical_rows": len(read_csv(FIRST / "TAG_CH2_EXPERIMENT1_RISK_FEATURES.csv")), "status": "REUSED_FROZEN_INPUTS"})
    save_json("TAG_CH2_EXPERIMENT1_CONFIGURATION_CONSISTENCY_AUDIT.json", {"unique_configuration_count": len(config), "configuration": json.loads(next(iter(config))), "status": "PASS"})
    save_json("TAG_CH2_EXPERIMENT1_EVALUATION_PROTOCOL_FREEZE.json", {"risk_model": "PRODUCTION_THREE_FEATURE_CORRIDOR",
              "risk_worker_sha256": digest(RISK_WORKER), "sensitivity_worker_sha256": digest(SENS_WORKER),
              "risk_input": "C1_OCCUPANCY_AND_RAW_COSTMAP", "sensitivity_input": "C1_HEURISTIC_MATRIX_ONLY",
              "epsilon_for_large_bias": None, "risk_threshold": None, "classification_status": "NO_PREREGISTERED_THRESHOLD;EXPLORATORY_ONLY",
              "continuous_primary_target": "ABS_UNIFIED_COST_BIAS", "stage_used_for_main_grouping": False})
    save_json("TAG_CH2_EXPERIMENT1_DATA_ELIGIBILITY_REPORT.json", {"problem_count": len(problems), "relation_count": len(joined),
              "status_counts": dict(Counter(r["reference_status"] for r in joined)), "l3_granted": False,
              "source_map_association": "NOT_VERIFIED", "status": "EXPERIMENT1_UNIFIED_DATASET_PASS"})
    save_csv("TAG_CH2_EXPERIMENT1_RISK_FEATURES_V2.csv", risk)
    save_csv("TAG_CH2_EXPERIMENT1_RISK_BIAS_RELATIONS.csv", joined)
    correlation = []
    for name, group in [("ALL", joined)] + [("BATCH_" + b, [r for r in joined if r["batch"] == b]) for b in ("FIRST", "SECOND")] + [("SCENE_" + s, [r for r in joined if r["scene"] == s]) for s in ("bookstore", "corridor")]:
        correlation.append({"group": name, "problem_count": len({r["problem_id"] for r in group}),
                            "episode_count": len({r["episode_id"] for r in group}),
                            **summarize_stats(group, "risk_score", "abs_unified_cost_bias"),
                            "path_length_difference": summarize_stats(group, "risk_score", "abs_path_length_difference")})
    save_json("TAG_CH2_EXPERIMENT1_RISK_CORRELATION_SUMMARY.json", correlation)
    problem_stats = []
    for p in problems:
        group = [r for r in joined if r["problem_id"] == p["problem_id"]]
        problem_stats.append({"problem_id": p["problem_id"], "batch": p["batch"], "scene": p["scene"],
                              "episode_id": p["episode_id"], "relation_count": len(group),
                              "valid_success_count": sum(finite(r["risk_score"]) and finite(r["abs_unified_cost_bias"]) for r in group),
                              "mean_abs_unified_cost_bias": sum(float(r["abs_unified_cost_bias"]) for r in group if finite(r["abs_unified_cost_bias"])) / max(1, sum(finite(r["abs_unified_cost_bias"]) for r in group)),
                              **summarize_stats(group, "risk_score", "abs_unified_cost_bias")})
    save_csv("TAG_CH2_EXPERIMENT1_RISK_PROBLEM_SUMMARY.csv", problem_stats)
    episode_stats = []
    for episode in sorted({p["episode_id"] for p in problems}):
        group = [r for r in problem_stats if r["episode_id"] == episode]
        valid_rho = [float(r["spearman_rho_descriptive"]) for r in group if r["spearman_rho_descriptive"] is not None]
        episode_stats.append({"episode_id": episode, "scene": group[0]["scene"], "problem_count": len(group),
                              "relation_count": sum(r["relation_count"] for r in group),
                              "mean_problem_spearman_rho": sum(valid_rho) / len(valid_rho) if valid_rho else None,
                              "valid_problem_rho_count": len(valid_rho)})
    save_csv("TAG_CH2_EXPERIMENT1_RISK_EPISODE_SUMMARY.csv", episode_stats)
    save_json("TAG_CH2_EXPERIMENT1_RISK_CLASSIFICATION_SUMMARY.json", {"status": "EXPLORATORY_NO_FROZEN_THRESHOLD",
              "roc_auc": None, "pr_auc": None, "reason": "No pre-reference large-bias epsilon or risk threshold found"})
    comparisons = []
    for feature in RISK_KEYS:
        for scene in ("ALL", "bookstore", "corridor"):
            group = joined if scene == "ALL" else [r for r in joined if r["scene"] == scene]
            comparisons.append({"scene": scene, "feature": feature, **summarize_stats(group, feature, "abs_unified_cost_bias")})
    save_csv("TAG_CH2_EXPERIMENT1_RISK_FEATURE_COMPARISON.csv", comparisons)
    save_json("TAG_CH2_EXPERIMENT1_RISK_MISSINGNESS_REPORT.json", {"status_counts": dict(Counter(r["feature_status"] for r in risk)),
              "score_missing": sum(r["risk_score"] is None for r in risk),
              "no_valid_path_counts": dict(Counter(r["feature_status"] for r in joined if r["reference_status"] == "NO_VALID_PATH"))})
    save_json("TAG_CH2_EXPERIMENT1_SENSITIVITY_DEFINITION_AUDIT.json", {
              "thesis_2_4_2_source": "/home/robot/下载/TAG_CH2_项目书_V1.4_截至D-Fix-2离线终验_20261111.docx §2.1(3)",
              "thesis_2_4_2": "STRICT_FLIP score=1/(critical_delta+epsilon_s); other states score=0",
              "production_source": "src/tag_ch2_path_refinement/src/tag_ch2_competition.cpp compute_edge_sensitivity",
              "production": "STRICT_FLIP score=1/max(critical_delta, epsilon); other states score=0",
              "critical_delta_definition": "minimum nonnegative single-edge increase where incumbent loses strict cost advantage; TIE_ONLY separate",
              "definition_consistency_status": "FORMULA_DIFFERENCE_MAX_VS_ADD",
              "interpretation": "Production score is evaluated as implemented; numeric thesis formula identity is not claimed"})
    save_csv("TAG_CH2_EXPERIMENT1_SENSITIVITY_RELATIONS.csv", sens)
    save_csv("TAG_CH2_EXPERIMENT1_CRITICAL_DELTA_RESULTS.csv", [{k: r[k] for k in ("problem_id", "source_node_id", "target_node_id", "sensitivity_state", "critical_delta", "sensitivity_score")} for r in sens])
    save_csv("TAG_CH2_EXPERIMENT1_SINGLE_EDGE_REFERENCE_FLIPS.csv", flips)
    save_csv("TAG_CH2_EXPERIMENT1_REFERENCE_FIRST_TARGET_RESULTS.csv", full)
    positive = [r for r in flips if r["correction_direction"] == "POSITIVE"]
    delta_predictions = Counter((r["critical_delta"] is not None and r["correction_delta"] > r["critical_delta"] + 1e-9,
                                  r["flip_state"] == "STRICT_FLIP") for r in positive)
    save_json("TAG_CH2_EXPERIMENT1_SENSITIVITY_VALIDATION_SUMMARY.json", {"flip_states": dict(Counter(r["flip_state"] for r in flips)),
              "direction_counts": dict(Counter(r["correction_direction"] for r in flips)),
              "finite_critical_count": sum(r["critical_delta"] is not None for r in flips),
              "positive_critical_delta_contingency": {f"predicted_{int(pred)}_actual_{int(actual)}": n for (pred, actual), n in delta_predictions.items()},
              "prediction_interpretation": "Internal consistency of the same exact-K model and single-edge perturbation; not independent external generalization",
              "baseline_tied_problem_count": sum(x["baseline_tied"] != "NA" and ',' in x["baseline_tied"] for x in full),
              "reference_feasible_problem_count": sum(x["reference_first"] is not None for x in full),
              "reference_first_agreement_count": sum(x["first_target_consistent"] is True for x in full)})
    groups = []
    for scene, start in sorted({(p["scene"], p["start_id"]) for p in problems}):
        members = [p for p in problems if p["scene"] == scene and p["start_id"] == start]
        ids = {p["problem_id"] for p in members}
        rows = [r for r in joined if r["problem_id"] in ids]
        groups.append({"scene": scene, "start_id": start, "episode_count": len({p["episode_id"] for p in members}),
                       "problem_count": len(members), "relation_count": len(rows),
                       "success_count": sum(r["reference_status"] == "SUCCESS" for r in rows),
                       "no_valid_path_count": sum(r["reference_status"] == "NO_VALID_PATH" for r in rows)})
    save_csv("TAG_CH2_EXPERIMENT1_DATASET_SUMMARY.csv", groups)
    save_csv("TAG_CH2_EXPERIMENT1_RISK_RESULTS_TABLE.csv", comparisons)
    s_table = []
    for scene in ("bookstore", "corridor"):
        rows = [r for r in flips if r["scene"] == scene]
        s_table.append({"scene": scene, "problem_count": len({r["problem_id"] for r in rows}),
                        "positive_correction_count": sum(r["correction_direction"] == "POSITIVE" for r in rows),
                        "strict_flip_count": sum(r["flip_state"] == "STRICT_FLIP" for r in rows),
                        "no_finite_critical_count": sum(r["critical_delta"] is None for r in rows)})
    save_csv("TAG_CH2_EXPERIMENT1_SENSITIVITY_RESULTS_TABLE.csv", s_table)
    plot(joined, comparisons, flips)
    save_json("SOURCE_SHA256.json", source_sha)


def plot(joined, comparisons, flips):
    figdir = OUT / "figures"
    figdir.mkdir(exist_ok=True)
    def save(name):
        plt.tight_layout()
        plt.savefig(figdir / (name + ".png"), dpi=160)
        plt.savefig(figdir / (name + ".svg"))
        svg = figdir / (name + ".svg")
        svg.write_text("\n".join(line.rstrip() for line in svg.read_text().splitlines()) + "\n")
        plt.close()
    for scene, color in (("bookstore", "#17649a"), ("corridor", "#df7b28")):
        rows = [r for r in joined if r["scene"] == scene and finite(r["risk_score"]) and finite(r["abs_unified_cost_bias"])]
        plt.scatter([r["risk_score"] for r in rows], [r["abs_unified_cost_bias"] for r in rows], s=10, alpha=0.5, label=f"{scene} (n={len(rows)})", color=color)
    plt.xlabel("Production risk score (C1)")
    plt.ylabel("|Cref - Cheur| (unified cost)")
    plt.legend()
    save("fig_risk_vs_unified_cost_bias")
    rows = [r for r in comparisons if r["scene"] == "ALL"]
    plt.bar([r["feature"] for r in rows], [r["spearman_rho_descriptive"] or 0 for r in rows], color="#17649a")
    plt.axhline(0, color="black", linewidth=0.7)
    plt.ylabel("Descriptive Spearman rho")
    plt.xticks(rotation=20, ha="right")
    save("fig_risk_feature_comparison")
    counts = Counter((r["sensitivity_state"], r["flip_state"] == "STRICT_FLIP") for r in flips if r["correction_direction"] == "POSITIVE")
    states = sorted({state for state, _ in counts})
    plt.bar(states, [counts[(s, False)] for s in states], label="No strict flip")
    plt.bar(states, [counts[(s, True)] for s in states], bottom=[counts[(s, False)] for s in states], label="Strict flip")
    plt.ylabel("Positive corrections (relations)")
    plt.xticks(rotation=20, ha="right")
    plt.legend()
    save("fig_sensitivity_vs_first_target_flip")


if __name__ == "__main__":
    main()
