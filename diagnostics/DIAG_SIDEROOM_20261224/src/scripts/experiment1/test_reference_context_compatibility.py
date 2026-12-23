#!/usr/bin/env python3
"""Production C1 -> C2 Context -> C3 interface compatibility checks.

This uses preserved historical evidence outside Git.  It performs no ROS
query and does not construct a fake Context identity or Planner result.
"""
from __future__ import annotations

import sys
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3"),
                str(ROOT / "scripts/verification"), str(ROOT / "scripts/experiment1")]

import reference_context  # noqa: E402
from c3_formal_batch_cost import verify_formal_batch  # noqa: E402
from experiment1_c1_adapter import adapt_real_c1_problem  # noqa: E402
from experiment1_capture_chain import load_config  # noqa: E402


PROBLEM = Path(
    "/home/robot/TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126/EP03/attempt_01/attempt/"
    "c1_export/problem_0b7702fcf09a7f4edeb4d9043cc3e0df23f7f231f84fc4e8d604024215cfdaf6"
)
EVENTS = PROBLEM.parent / "capture_events.jsonl"
RUNTIME = PROBLEM.parents[1] / "runtime/capture_configuration.json"
CONTEXT = Path(
    "/home/robot/TAG_CH2_C4_3_CASE_REFERENCE_AND_RISK_1_20261126_RUN1/formal_evidence/run/"
    "environment/contexts/reference_context_fa6f28970615ed7218263f09bc94262cd682687665b4467893529b284488e1b2"
)
EVIDENCE = Path(
    "/home/robot/TAG_CH2_C4_3_CASE_REFERENCE_AND_RISK_1_20261126_RUN1/formal_evidence"
)
PROBE = Path(
    "/home/robot/TAG_CH2_C4_3_CASE_REFERENCE_AND_RISK_2_20261127_EP05_RUN1/formal_evidence/"
    "tag_ch2_controlled_query_probe"
)
BATCH_ID = "621667f0-4425-49cd-8c95-fdf6aa0c20c9"


class ReferenceContextCompatibilityTest(unittest.TestCase):
    def test_strict_c1_adapter_and_controlled_c2_context_binding(self):
        for path in (PROBLEM, EVENTS, RUNTIME, CONTEXT, EVIDENCE, PROBE):
            self.assertTrue(path.exists(), f"historical evidence unavailable: {path}")
        config = load_config()
        record = adapt_real_c1_problem(PROBLEM, EVENTS, RUNTIME, "bookstore", config)
        self.assertEqual(record["c1_validation_origin"], "STRICT_C1_LOADER")
        self.assertEqual(record["relation_count"], 4)
        self.assertFalse(record["k8_configuration_match"])
        context_report = reference_context.validate_context(CONTEXT, PROBLEM, controlled=True)
        self.assertEqual(context_report["status"], "PASS")
        self.assertEqual(context_report["problem_id"], record["problem_id"])
        self.assertEqual(context_report["source_map_association"], "NOT_VERIFIED")

    def test_existing_c3_batch_revalidates_against_same_c1_and_context(self):
        result = verify_formal_batch(
            PROBLEM, CONTEXT, EVIDENCE, BATCH_ID, ROOT, PROBE,
            subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                                    text=True).strip())
        self.assertEqual(result["status"], "C3_3_A_FORMAL_BATCH_COST_RECOMPUTED")
        self.assertEqual(result["source_binding_status"], "PASS")
        self.assertEqual(result["attempt_evidence_status"], "PASS")
        self.assertEqual(result["committed_relation_count"], 4)
        self.assertFalse(result["l3_granted"])
        self.assertFalse(result["real_ros_reexecuted"])


if __name__ == "__main__":
    unittest.main()
