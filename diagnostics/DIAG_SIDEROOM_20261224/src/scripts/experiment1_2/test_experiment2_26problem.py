#!/usr/bin/env python3
"""T1–T16 checks against the actual production evaluator and frozen records."""
from __future__ import annotations

import csv
import json
import math
import subprocess
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import experiment1_risk_sensitivity as prior
import experiment2_26problem_offline_evaluation as runner
import experiment2_26problem_summarize as summary

OUT = runner.OUT


def records(name):
    return prior.read_csv(OUT / name)


class Experiment2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads((OUT / "TAG_CH2_EXPERIMENT2_26P_INPUT_MANIFEST.json").read_text())
        cls.raw = []
        for p in cls.manifest:
            with (OUT / "raw_runs" / (p["problem_id"] + ".jsonl")).open() as stream:
                cls.raw.extend(json.loads(line) for line in stream)
        cls.flat = records("TAG_CH2_EXPERIMENT2_STRATEGY_RUNS.csv")
        cls.budget = records("TAG_CH2_EXPERIMENT2_BUDGET_SUMMARY.csv")

    def test_T1_historical_800(self):
        d = json.loads((OUT / "TAG_CH2_EXPERIMENT2_HISTORICAL_REGRESSION.json").read_text())
        self.assertEqual((d["status"], d["record_count"], d["mismatch_count"]),
                         ("EXPERIMENT2_HISTORICAL_REGRESSION_PASS", 800, 0))
        self.assertEqual(d["evaluator_binary_sha256"], prior.digest(runner.EVALUATOR))
        self.assertEqual(sum(r["batch"] == "FIRST" for r in self.raw), 800)

    def test_T2_26_input_identity(self):
        problems = prior.c1_metadata()
        refs = prior.reference_rows()
        prior.validate_references(problems, refs)
        self.assertEqual((len(problems), len(refs), len(self.manifest)), (26, 910, 26))
        self.assertEqual(Counter(r["reference_status"] for r in refs), {"SUCCESS": 855, "NO_VALID_PATH": 55})
        for p in self.manifest:
            path = prior.ROOT / p["evaluator_input_path"]
            self.assertEqual(prior.digest(path), p["evaluator_input_sha256"])
            self.assertEqual(p["effective_horizon_K"], min(8, p["candidate_count_M"]))
            rows = [line.split("\t") for line in path.read_text().splitlines() if not line.startswith("#")]
            for kind in ("heuristic", "reference"):
                edges = [(int(row[1]), int(row[2])) for row in rows if row[0] == kind]
                self.assertEqual(len(edges), p["candidate_count_M"] ** 2)
                self.assertEqual(len(set(edges)), len(edges))

    def test_T3_unqueried_reference_leakage(self):
        p = next(p for p in self.manifest if p["candidate_count_M"] >= 3 and p["batch"] == "FIRST")
        path = prior.ROOT / p["evaluator_input_path"]
        args = [str(runner.EVALUATOR), "--strategy", "TWO_STAGE_OURS", "--query-budget", "1",
                "--dp-budget", "32", "--phase1-alpha", "0.4", "--seed", "0"]
        baseline = json.loads(subprocess.run([args[0], "--input", str(path)] + args[1:], check=True,
                                             capture_output=True, text=True).stdout)
        queried = {(q["source_node_id"], q["target_node_id"]) for q in baseline["query_trace"]}
        lines = path.read_text().splitlines()
        unqueried = next((int(f[1]), int(f[2])) for line in lines if (f := line.split("\t"))[0] == "reference"
                         and (int(f[1]), int(f[2])) not in queried and f[3] != "NO_VALID_PATH")
        changed = []
        for line in lines:
            f = line.split("\t")
            if f[0] == "reference" and (int(f[1]), int(f[2])) == unqueried:
                f[3] = str(float(f[3]) + 100)
                line = "\t".join(f)
            changed.append(line)
        with tempfile.TemporaryDirectory() as td:
            altered = Path(td) / "input.txt"
            altered.write_text("\n".join(changed) + "\n")
            replay = json.loads(subprocess.run([args[0], "--input", str(altered)] + args[1:], check=True,
                                               capture_output=True, text=True).stdout)
        self.assertEqual(baseline["query_trace"], replay["query_trace"])
        self.assertEqual(baseline["selection_trace"], replay["selection_trace"])
        self.assertEqual(baseline["selected_first_target"], replay["selected_first_target"])

    def test_T4_query_budget_and_no_path(self):
        observed_no_path = 0
        for r in self.raw:
            d = r["evaluator"]
            self.assertLessEqual(d["queries_used"], d["query_budget"])
            self.assertEqual(d["queries_used"], len(d["query_trace"]))
            self.assertEqual(d["unique_queried_relations"], len({(q["source_node_id"], q["target_node_id"]) for q in d["query_trace"]}))
            self.assertEqual(d["no_valid_path_queries"], sum(q["reference_status"] == "NO_VALID_PATH" for q in d["query_trace"]))
            for q in d["query_trace"]:
                if q["reference_status"] == "NO_VALID_PATH":
                    observed_no_path += 1
                    self.assertEqual(q["cost_before"], q["cost_after"])
                    self.assertIsNone(q["returned_reference_cost"])
        self.assertGreater(observed_no_path, 0)

    def test_T5_dp_budget_units(self):
        self.assertTrue(all(r["evaluator"]["additional_dp_budget_units"] <= 32 for r in self.raw))
        self.assertTrue(all(r["evaluator"]["baseline_dp_count"] >= 1 for r in self.raw
                            if r["evaluator"]["strategy_id"] != "FULL_QUERY_REFERENCE"))
        self.assertTrue(all(r["evaluator"]["baseline_dp_count"] == 0 for r in self.raw
                            if r["evaluator"]["strategy_id"] == "FULL_QUERY_REFERENCE"))
        self.assertTrue(any(r["evaluator"]["dp_measurement_call_count"] != r["evaluator"]["additional_dp_budget_units"] for r in self.raw))

    def test_T6_m12_k8(self):
        d = json.loads((OUT / "TAG_CH2_EXPERIMENT2_M12_COMPATIBILITY.json").read_text())
        self.assertEqual((d["candidate_count_M"], d["effective_K"], d["reference_relation_count"], d["record_count"]),
                         (12, 8, 144, 80))
        self.assertTrue(d["reference_feasible"])
        self.assertLessEqual(d["max_queries_used"], 6)
        self.assertLessEqual(d["max_dp_budget_units"], 32)
        self.assertEqual(d["status"], "EXPERIMENT2_M12_COMPATIBILITY_PASS")

    def test_T7_unreachable_not_finite(self):
        bad = [q for r in self.raw for q in r["evaluator"]["query_trace"] if q["reference_status"] == "NO_VALID_PATH"]
        self.assertTrue(bad)
        self.assertTrue(all(q["returned_reference_cost"] is None and q["cost_after"] == q["cost_before"] for q in bad))

    def test_T8_reference_infeasible_denominator(self):
        infeasible = {p["problem_id"] for p in self.manifest if p["problem_id"] in
                      {r["problem_id"] for r in self.raw if not r["evaluator"]["reference_optimal_first_targets"]}}
        self.assertEqual(len(infeasible), 2)
        self.assertEqual(sum(r["problem_id"] in infeasible for r in self.raw), 160)
        self.assertTrue(all(int(r["reference_feasible_problem_count"]) == 24 for r in self.budget))
        self.assertTrue(all(r["first_target_consistent"] == "" for r in self.flat if r["problem_id"] in infeasible))

    def test_T9_tied_reference_targets(self):
        p = next(p for p in self.manifest if p["candidate_count_M"] == 2 and p["batch"] == "FIRST")
        text = (prior.ROOT / p["evaluator_input_path"]).read_text()
        altered = []
        for line in text.splitlines():
            f = line.split("\t")
            if f[0] == "reference":
                f[3] = "1"
                line = "\t".join(f)
            altered.append(line)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "tie.input"
            path.write_text("\n".join(altered) + "\n")
            result = json.loads(subprocess.run([str(runner.EVALUATOR), "--input", str(path),
                                                "--strategy", "HEURISTIC_DP", "--query-budget", "0",
                                                "--dp-budget", "32", "--phase1-alpha", "0.4", "--seed", "0"],
                                               check=True, capture_output=True, text=True).stdout)
        self.assertEqual(result["reference_optimal_first_targets"], [1, 2])
        self.assertTrue(result["first_target_consistent"])

    def test_T10_random_seed_reproduction(self):
        row = next(r for r in self.raw if r["evaluator"]["strategy_id"] == "RANDOM" and r["evaluator"]["query_budget"] == 3)
        d = row["evaluator"]
        path = prior.ROOT / next(p["evaluator_input_path"] for p in self.manifest if p["problem_id"] == row["problem_id"])
        replay = json.loads(subprocess.run([str(runner.EVALUATOR), "--input", str(path), "--strategy", "RANDOM",
                                           "--query-budget", "3", "--dp-budget", "32", "--phase1-alpha", "0.4",
                                           "--seed", str(d["random_seed"])], check=True, capture_output=True, text=True).stdout)
        self.assertEqual(d["selected_first_target"], replay["selected_first_target"])
        self.assertEqual(d["query_trace"], replay["query_trace"])

    def test_T11_problem_classification(self):
        comparison = records("TAG_CH2_EXPERIMENT2_PROBLEM_COMPARISON.csv")
        self.assertEqual(len(comparison), 130)
        raw_by = {(r["problem_id"], r["evaluator"]["strategy_id"], r["evaluator"]["query_budget"]): r["evaluator"]
                  for r in self.raw if r["evaluator"]["strategy_id"] != "RANDOM"}
        for row in comparison:
            pid, b = row["problem_id"], int(row["query_budget"])
            h, o, ref = (raw_by[(pid, method, b)] for method in
                         ("HEURISTIC_DP", "TWO_STAGE_OURS", "FULL_QUERY_REFERENCE"))
            if not ref["reference_optimal_first_targets"]:
                expected = "REFERENCE_INFEASIBLE"
            elif h["selected_first_target"] is None or o["selected_first_target"] is None:
                expected = "STRATEGY_NO_OUTPUT"
            elif h["selected_first_reference_cost"] is None or o["selected_first_reference_cost"] is None:
                expected = "STRATEGY_REFERENCE_INFEASIBLE_TARGET"
            else:
                h_ok = h["selected_first_target"] in ref["reference_optimal_first_targets"]
                o_ok = o["selected_first_target"] in ref["reference_optimal_first_targets"]
                expected = ("BOTH_CORRECT" if h_ok and o_ok else
                            "OURS_IMPROVES" if o_ok else "OURS_REGRESSES" if h_ok else "BOTH_INCORRECT")
            self.assertEqual(row["classification"], expected, (pid, b))
        self.assertEqual(Counter(r["classification"] for r in comparison if r["query_budget"] == "3")["OURS_REGRESSES"], 9)
        self.assertEqual(Counter(r["classification"] for r in comparison if r["query_budget"] == "3")["OURS_IMPROVES"], 2)
        self.assertEqual(sum(r["classification"] == "REFERENCE_INFEASIBLE" for r in comparison), 10)

    def test_T12_phase_trace_reconstruction(self):
        regressions = records("TAG_CH2_EXPERIMENT2_DECISION_REGRESSION_CASES.csv")
        improvements = records("TAG_CH2_EXPERIMENT2_DECISION_IMPROVEMENT_CASES.csv")
        self.assertEqual((len(regressions), len(improvements)), (24, 14))
        for row in regressions + improvements:
            self.assertEqual(row["reconstruction_matches_final"], "True")
            steps = json.loads(row["query_steps_json"])
            self.assertEqual(len(steps), int(row["ours_queries_used"]))
            self.assertEqual(sum(x["phase"] == "PHASE1" for x in steps), int(row["ours_phase1_queries"]))
            self.assertEqual(sum(x["phase"] == "PHASE2" for x in steps), int(row["ours_phase2_queries"]))

    def test_T13_offline_timing_semantics(self):
        d = json.loads((OUT / "TAG_CH2_EXPERIMENT2_26P_EVALUATION_RESULT.json").read_text())
        self.assertEqual(d["time_semantics"], "OFFLINE_ORACLE_REPLAY_NOT_REAL_PLANNER")
        self.assertTrue(all("oracle_replay_time_ms" in r and "process_end_to_end_time_ms" in r for r in self.flat))

    def test_T14_statistical_units(self):
        self.assertEqual((len(self.manifest), len({p["episode_id"] for p in self.manifest})), (26, 8))
        units = records("TAG_CH2_EXPERIMENT2_PROBLEM_UNITS.csv")
        self.assertEqual(len(units), 26 * 7 * 5)
        self.assertTrue(all(int(r["seed_count"]) == (10 if r["strategy_id"] == "RANDOM" else 1) for r in units))

    def test_T15_frozen_inputs_unchanged(self):
        ledger = json.loads((prior.OUT / "SOURCE_SHA256.json").read_text())
        self.assertEqual(len(ledger), 186)
        self.assertTrue(all(prior.digest(Path(p)) == h for p, h in ledger.items()))
        self.assertTrue(all(prior.digest(prior.ROOT / p["evaluator_input_path"]) == p["evaluator_input_sha256"] for p in self.manifest))
        feature = records("TAG_CH2_EXPERIMENT1_RISK_FEATURE_COMPARISON_CLOSEOUT.csv")
        self.assertEqual(feature, prior.read_csv(prior.OUT / "TAG_CH2_EXPERIMENT1_RISK_FEATURE_COMPARISON.csv"))
        for scene, n in (("ALL", 842), ("bookstore", 485), ("corridor", 357)):
            self.assertEqual({int(x["n_relations"]) for x in feature if x["scene"] == scene}, {n})

    def test_T16_figure_recomputation(self):
        for i in range(1, 7):
            self.assertEqual(len(list((OUT / "figures").glob(f"fig{i}_*.png"))), 1)
            self.assertEqual(len(list((OUT / "figures").glob(f"fig{i}_*.svg"))), 1)
        for table in self.budget:
            method, budget = table["strategy_id"], int(table["query_budget"])
            chosen = [r for r in self.raw if r["evaluator"]["strategy_id"] == method
                      and r["evaluator"]["query_budget"] == budget]
            by_problem = {}
            for r in chosen:
                by_problem.setdefault(r["problem_id"], []).append(r["evaluator"])
            self.assertEqual(len(by_problem), 26)
            feasible_rates = []
            query_means = []
            dp_means = []
            for runs in by_problem.values():
                self.assertEqual(len(runs), 10 if method == "RANDOM" else 1)
                query_means.append(sum(d["queries_used"] for d in runs) / len(runs))
                dp_means.append(sum(d["additional_dp_budget_units"] for d in runs) / len(runs))
                if runs[0]["reference_optimal_first_targets"]:
                    feasible_rates.append(sum(d["selected_first_target"] in d["reference_optimal_first_targets"]
                                              for d in runs) / len(runs))
            self.assertEqual(len(feasible_rates), 24)
            self.assertAlmostEqual(sum(feasible_rates) / 24, float(table["agreement_rate_problem_weighted"]))
            self.assertAlmostEqual(sum(query_means) / 26, float(table["queries_used_mean"]))
            self.assertAlmostEqual(sum(dp_means) / 26, float(table["dp_budget_units_mean"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
