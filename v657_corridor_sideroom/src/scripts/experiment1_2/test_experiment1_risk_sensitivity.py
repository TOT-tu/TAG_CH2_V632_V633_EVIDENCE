#!/usr/bin/env python3
"""T1–T14 production-path checks for Experiment 1 offline evaluation."""
import csv
import hashlib
import json
import math
import subprocess
import tempfile
import unittest
from collections import Counter, defaultdict
from pathlib import Path

import experiment1_risk_sensitivity as e


def rows(name):
    return e.read_csv(e.OUT / name)


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cohort = json.loads((e.OUT / "TAG_CH2_EXPERIMENT1_UNIFIED_COHORT_V1.json").read_text())
        cls.risk = rows("TAG_CH2_EXPERIMENT1_RISK_FEATURES_V2.csv")
        cls.joined = rows("TAG_CH2_EXPERIMENT1_RISK_BIAS_RELATIONS.csv")
        cls.sens = rows("TAG_CH2_EXPERIMENT1_SENSITIVITY_RELATIONS.csv")
        cls.flips = rows("TAG_CH2_EXPERIMENT1_SINGLE_EDGE_REFERENCE_FLIPS.csv")

    def test_T1_integrity(self):
        self.assertEqual((len(self.cohort), len(self.joined)), (26, 910))
        self.assertEqual(len({p["problem_id"] for p in self.cohort}), 26)
        for p in self.cohort:
            subset = [r for r in self.joined if r["problem_id"] == p["problem_id"]]
            edges = [(int(r["source_node_id"]), int(r["target_node_id"])) for r in subset]
            self.assertEqual(set(edges), e.legal(p["candidate_count_M"]))
            self.assertEqual(len(edges), len(set(edges)))
        self.assertEqual(Counter(r["reference_status"] for r in self.joined), {"SUCCESS": 855, "NO_VALID_PATH": 55})

    def test_T2_first_batch_reuse(self):
        first = [r for r in self.joined if r["batch"] == "FIRST"]
        self.assertEqual((len(first), len({r["problem_id"] for r in first})), (240, 10))
        old = rows_old(e.FIRST / "TAG_CH2_EXPERIMENT1_RISK_FEATURES.csv")
        old_by = {(r["problem_id"], r["source_node_id"], r["target_node_id"]): r for r in old}
        for r in self.risk:
            if r["batch"] != "FIRST":
                continue
            previous = old_by[(r["problem_id"], r["source_node_id"], r["target_node_id"])]
            self.assertEqual(r["feature_status"], previous["feature_status"])
            if r["risk_score"]:
                self.assertAlmostEqual(float(r["risk_score"]), float(previous["risk_score"]), places=12)

    def test_T3_second_batch_reuse(self):
        second = [r for r in self.joined if r["batch"] == "SECOND"]
        self.assertEqual((len(second), len({r["problem_id"] for r in second})), (670, 16))
        self.assertEqual(Counter(r["reference_status"] for r in second), {"SUCCESS": 635, "NO_VALID_PATH": 35})

    def test_T4_no_reference_leakage(self):
        p = e.c1_metadata()[0]
        base = e.sensitivity_input(p)
        request = e.risk_request(p)
        fake = [{"source_node_id": r["source_node_id"], "target_node_id": r["target_node_id"],
                 "reference_status": "SUCCESS", "reference_cost": 9999.0} for r in p["c1_relations"]]
        self.assertNotIn("9999", base + request)
        self.assertIn("9999", e.sensitivity_input(p, fake))
        self.assertEqual(base, e.sensitivity_input(p))
        self.assertEqual(request, e.risk_request(p))
        self.assertEqual(e.call_worker(e.SENS_WORKER, "BASE", base), e.call_worker(e.SENS_WORKER, "BASE", e.sensitivity_input(p)))

    def test_T5_feature_status(self):
        self.assertEqual(len(self.risk), 910)
        self.assertEqual(Counter(r["feature_status"] for r in self.risk), {"VALID": 892, "TRUNCATED": 18})
        for r in self.risk:
            self.assertEqual(bool(r["risk_score"]), r["feature_status"] == "VALID")

    def test_T6_cost_definitions(self):
        second = [r for r in self.joined if r["batch"] == "SECOND" and r["reference_status"] == "SUCCESS"]
        self.assertTrue(second)
        for r in second:
            h, c, p = map(float, (r["heuristic_cost"], r["reference_cost"], r["reference_path_length"]))
            self.assertAlmostEqual(float(r["abs_unified_cost_bias"]), abs(c - h))
            self.assertAlmostEqual(float(r["abs_path_length_difference"]), abs(p - h))
            self.assertLessEqual(float(r["reference_recomputation_error"]), 1e-6)
        self.assertTrue(any(abs(float(r["abs_unified_cost_bias"]) - float(r["reference_recomputation_error"])) > .01 for r in second))

    def test_T7_production_sensitivity(self):
        self.assertEqual(len(self.sens), 910)
        content = "TAG_CH2_EXPERIMENT1_SENS_V1 2 1\nH 0 1 1\nH 0 2 3\nH 1 2 1\nH 2 1 1\n"
        out = e.call_worker(e.SENS_WORKER, "BASE", content)
        self.assertEqual(out[0].split('\t')[1], '1')
        target = next(x.split('\t') for x in out if x.startswith('SENS\t0\t1\t'))
        self.assertEqual(target[3], "STRICT_FLIP")
        self.assertAlmostEqual(float(target[5]), 2.0)
        self.assertAlmostEqual(float(target[4]), .5)
        old_input = e.FIRST / "inputs/5b0099ccfddc4278ebda0e75c9c7619f5e6c863cfc8698aed5488324dff9eee1.input"
        result = json.loads(subprocess.run([str(e.ROOT / "build/tag_ch2_a4/tag_ch2_offline_strategy_evaluator"),
                                            "--input", str(old_input), "--strategy", "HEURISTIC_DP",
                                            "--query-budget", "0", "--dp-budget", "32",
                                            "--phase1-alpha", "0.4", "--seed", "0"],
                                           check=True, capture_output=True, text=True).stdout)
        observed = next(r for r in rows("TAG_CH2_EXPERIMENT1_REFERENCE_FIRST_TARGET_RESULTS.csv")
                        if r["problem_id"] == "5b0099ccfddc4278ebda0e75c9c7619f5e6c863cfc8698aed5488324dff9eee1")
        self.assertEqual(result["selected_first_target"], int(float(observed["baseline_first"])))

    def test_T8_flip_and_tie(self):
        header = "TAG_CH2_EXPERIMENT1_SENS_V1 2 1\nH 0 1 1\nH 0 2 3\nH 1 2 1\nH 2 1 1\n"
        for change, expected in ((4, "STRICT_FLIP"), (2, "NO_FLIP"), (3, "NO_FLIP")):
            ref = f"R 0 1 {change}\nR 0 2 3\nR 1 2 1\nR 2 1 1\n"
            result = e.call_worker(e.SENS_WORKER, "VALIDATE", header + ref)
            edge = next(x.split('\t') for x in result if x.startswith('FLIP\t0\t1\t'))
            self.assertEqual(edge[5], expected)
            if change == 3:
                self.assertEqual(edge[4], '1,2')
        tie_header = header.replace('H 0 2 3', 'H 0 2 1')
        result = e.call_worker(e.SENS_WORKER, "VALIDATE", tie_header + "R 0 1 1\nR 0 2 1\nR 1 2 1\nR 2 1 1\n")
        self.assertEqual(result[0].split('\t')[2], '1,2')
        self.assertTrue(all(x.split('\t')[5] != 'STRICT_FLIP' for x in result[2:]))
        no_feasible = e.call_worker(e.SENS_WORKER, "VALIDATE", header +
                                    "R 0 1 NO_VALID_PATH\nR 0 2 NO_VALID_PATH\nR 1 2 1\nR 2 1 1\n")
        self.assertEqual(no_feasible[1].split('\t')[1], 'NA')
        self.assertEqual(next(x.split('\t')[5] for x in no_feasible if x.startswith('FLIP\t0\t1\t')),
                         'UNREACHABLE_FIRST_TARGET_CHANGE')

    def test_T9_unreachable(self):
        self.assertEqual(sum(r["reference_status"] == "NO_VALID_PATH" for r in self.flips), 55)
        for r in self.flips:
            if r["reference_status"] == "NO_VALID_PATH":
                self.assertFalse(r["reference_cost"])
                self.assertFalse(r["correction_delta"])
                self.assertNotEqual(r["flip_state"], "STRICT_FLIP")
        self.assertEqual(sum(not r["reference_cost"] for r in self.joined), 55)

    def test_T10_statistical_units(self):
        self.assertEqual(len({p["episode_id"] for p in self.cohort}), 8)
        self.assertEqual(len(self.flips), 910)
        self.assertEqual(len({(r["problem_id"], r["source_node_id"], r["target_node_id"]) for r in self.flips}), 910)

    def test_T11_scenes_starts(self):
        summary = rows("TAG_CH2_EXPERIMENT1_DATASET_SUMMARY.csv")
        self.assertEqual({(r["scene"], r["start_id"]): (int(r["problem_count"]), int(r["relation_count"])) for r in summary},
                         {("bookstore", "BOOKSTORE_S0"): (6, 115), ("bookstore", "BOOKSTORE_S1_R1"): (6, 428),
                          ("corridor", "CORRIDOR_S0"): (4, 125), ("corridor", "CORRIDOR_S1"): (10, 242)})

    def test_T12_stage_provenance(self):
        self.assertEqual(len(self.cohort), sum(p["stage"] in ("Early", "Middle", "Late", "HISTORICAL_SELECTION") for p in self.cohort))
        self.assertFalse(any("stage" in row for row in rows("TAG_CH2_EXPERIMENT1_RISK_FEATURE_COMPARISON.csv")))

    def test_T13_figures(self):
        for name in ("fig_risk_vs_unified_cost_bias", "fig_risk_feature_comparison", "fig_sensitivity_vs_first_target_flip"):
            for ext in ("png", "svg"):
                self.assertGreater((e.OUT / "figures" / (name + "." + ext)).stat().st_size, 100)
        result = json.loads((e.OUT / "TAG_CH2_EXPERIMENT1_RISK_CORRELATION_SUMMARY.json").read_text())
        all_row = next(r for r in result if r["group"] == "ALL")
        self.assertEqual(all_row["n_relations"], sum(bool(r["risk_score"]) and bool(r["abs_unified_cost_bias"]) for r in self.joined))
        self.assertEqual(sum(int(r["strict_flip_count"]) for r in rows("TAG_CH2_EXPERIMENT1_SENSITIVITY_RESULTS_TABLE.csv")),
                         sum(r["flip_state"] == "STRICT_FLIP" for r in self.flips))

    def test_T14_source_immutability(self):
        ledger = json.loads((e.OUT / "SOURCE_SHA256.json").read_text())
        self.assertGreaterEqual(len(ledger), 26 * len(e.INPUT_NAMES) + 4)
        for path, before in ledger.items():
            self.assertEqual(e.digest(path), before)


def rows_old(path):
    return e.read_csv(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
