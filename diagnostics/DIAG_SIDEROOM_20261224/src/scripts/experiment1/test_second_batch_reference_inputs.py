#!/usr/bin/env python3
"""Focused offline checks for the second-batch C1 freeze and M² plan."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
DELIVERY = ROOT / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_20261214"
sys.path.insert(0, str(ROOT / "scripts" / "c2"))
from c1_problem_reader import read_c1_problem  # noqa: E402


class SecondBatchReferenceInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cohort = json.loads((DELIVERY / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_C1_COHORT_V1.json").read_text())
        cls.plan = json.loads((DELIVERY / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_PLAN_V1.json").read_text())
        with (DELIVERY / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_C1_PROBLEM_INDEX.csv").open(encoding="utf-8", newline="") as stream:
            cls.index = list(csv.DictReader(stream))

    def test_all_sixteen_strict_c1_records_are_bound(self):
        self.assertEqual(self.cohort["status"], "SECOND_BATCH_C1_ADMISSION_COMPLETE")
        self.assertEqual(len(self.cohort["problems"]), 16)
        for row in self.cohort["problems"]:
            self.assertEqual(row["c1_validation_status"], "PASS")
            self.assertEqual(row["source_identity_status"], "PASS")
            self.assertEqual(row["fixed_problem_data_qualification"], "ELIGIBLE_FOR_CONTROLLED_OFFLINE_ANALYSIS")
            self.assertEqual(row["source_map_association"], "NOT_VERIFIED")
            self.assertEqual(row["formal_l3_qualification"], "NOT_GRANTED")
            loaded = read_c1_problem(Path(row["raw_c1_path"]))
            self.assertEqual(loaded.problem_id, row["problem_id"])

    def test_m2_relation_sets_are_exact_and_directed(self):
        total = 0
        for row in self.plan["problems"]:
            m = row["candidate_count_M"]
            edges = {(edge["source_node_id"], edge["target_node_id"]) for edge in row["legal_relations"]}
            expected = {(0, j) for j in range(1, m + 1)} | {
                (i, j) for i in range(1, m + 1) for j in range(1, m + 1) if i != j}
            self.assertEqual(edges, expected)
            self.assertNotIn((0, 0), edges)
            self.assertEqual(len(edges), m * m)
            total += len(edges)
        self.assertEqual(total, 670)

    def test_pilots_and_large_m_are_frozen_without_exploration(self):
        self.assertEqual(self.plan["pilot_a"]["scene"], "corridor")
        self.assertEqual(self.plan["pilot_a"]["M"], 2)
        self.assertEqual(self.plan["pilot_b"]["scene"], "bookstore")
        self.assertEqual(self.plan["pilot_b"]["M"], 3)
        self.assertEqual(self.plan["large_m"]["M"], 12)
        self.assertEqual(self.plan["gazebo_exploration_starts"], 0)
        self.assertEqual(self.plan["explorer_starts"], 0)
        self.assertTrue(self.plan["one_in_flight_action"])

    def test_index_matches_cohort_and_no_silent_exclusions(self):
        self.assertEqual(len(self.index), 16)
        self.assertEqual({row["problem_id"] for row in self.index}, {row["problem_id"] for row in self.cohort["problems"]})
        self.assertEqual(self.cohort["excluded_planned_problems"], [])
        self.assertEqual(sum(int(row["planned_relation_count"]) for row in self.index), 670)


if __name__ == "__main__":
    unittest.main()
