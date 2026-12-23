#!/usr/bin/env python3
"""Focused offline tests for the Experiment 1 historical audit."""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from audit_historical_problems import audit, write_audit, FIELDS


class HistoricalAuditTest(unittest.TestCase):
    def test_real_v11_inventory_is_21_problems_and_preserves_episode_hierarchy(self):
        rows = audit()
        self.assertEqual(len(rows), 21)
        self.assertEqual(len({row["problem_id"] for row in rows}), 21)
        self.assertEqual(len({row["episode_id"] for row in rows}), 6)
        self.assertEqual(sum(int(row["episode_problem_count"]) for row in rows), 81)
        self.assertTrue(all(row["duplicate_problem_id_count"] == "0" for row in rows))
        self.assertTrue(all(int(row["legal_relation_count"]) == int(row["M"]) ** 2 for row in rows))
        self.assertTrue(all(row["c1_status"] == "PASS" for row in rows))

    def test_real_v11_has_no_k8_and_no_formal_admission(self):
        rows = audit()
        self.assertTrue(all(row["k_target_8"] == "false" for row in rows))
        self.assertTrue(all(row["admission_status"] == "NOT_ADMITTED" for row in rows))
        # Four of the 175 V1.1 relation rows belong to HISTORICAL_UNRESOLVED,
        # which is outside the 21-row capture inventory.
        self.assertEqual(sum(int(row["reference_relation_count"]) for row in rows), 171)
        self.assertEqual(sum(int(row["valid_risk_relation_count"]) for row in rows), 482)
        self.assertEqual(sum(int(row["truncated_risk_relation_count"]) for row in rows), 67)

    def test_output_schema_is_stable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audit.csv"
            write_audit(audit(), path)
            with path.open(newline="", encoding="utf-8") as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(reader.fieldnames, FIELDS)
                self.assertEqual(len(list(reader)), 21)


if __name__ == "__main__":
    unittest.main()
