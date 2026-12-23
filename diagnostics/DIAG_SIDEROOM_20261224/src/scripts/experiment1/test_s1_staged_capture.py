#!/usr/bin/env python3
"""Offline acceptance tests for the S1 full-exploration staged C1 contract."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "experiment1"))

from experiment1_capture_chain import load_config, scene_preflight  # noqa: E402
from experiment1_real_runner import build_delegated_c1_command  # noqa: E402
from run_c4_1_c1_real_capture import benchmark_launch_command  # noqa: E402
from s1_staged_capture import (  # noqa: E402
    DecisionEventIndex,
    StagedSnapshotPool,
    event_stage,
    select_staged_problems,
    stage_boundaries,
)


CONFIG = ROOT / "scripts/experiment1/config/experiment1_s1_staged_capture_v1.json"


def record(index: int, batch: str, candidate_count: int = 3, strict: str = "PASS") -> dict:
    return {
        "decision_event_index": index,
        "candidate_batch_id": batch,
        "candidate_count": candidate_count,
        "strict_loader_status": strict,
        "planner_result": {"status": "ABORTED", "cost": 999.0},
        "risk_score": -999.0,
        "sensitivity": 999.0,
    }


class S1StagedCaptureTest(unittest.TestCase):
    def test_configuration_and_both_s1_scene_bindings(self):
        config = load_config(CONFIG)
        self.assertEqual(config["configuration_family"], "TAG_CH2_S1_FULL_EXPLORATION_STAGED_C1_V1")
        self.assertEqual(config["real_execution"]["compute_path_to_pose_submissions"], 0)
        self.assertEqual(config["real_execution"]["c2_formal_queries"], 0)
        self.assertEqual(config["real_execution"]["c3_formal_queries"], 0)
        for scene in ("bookstore", "corridor"):
            self.assertEqual(scene_preflight(scene, config)["status"], "PASS")
            self.assertEqual(config["scenes"][scene]["start_id"], f"{scene.upper()}_S1")
            self.assertTrue(config["scenes"][scene]["start_pose"])

    def test_complete_sequence_stage_boundaries_have_no_gap_or_overlap(self):
        expected = {
            0: {"Early": (1, 0), "Middle": (1, 0), "Late": (1, 0)},
            2: {"Early": (1, 1), "Middle": (2, 2), "Late": (3, 2)},
            3: {"Early": (1, 1), "Middle": (2, 2), "Late": (3, 3)},
            6: {"Early": (1, 2), "Middle": (3, 4), "Late": (5, 6)},
            9: {"Early": (1, 3), "Middle": (4, 6), "Late": (7, 9)},
            20: {"Early": (1, 7), "Middle": (8, 14), "Late": (15, 20)},
        }
        for count, boundaries in expected.items():
            self.assertEqual(stage_boundaries(count), boundaries)
            flattened = [i for stage in boundaries.values() for i in range(stage[0], stage[1] + 1)]
            self.assertEqual(flattened, list(range(1, count + 1)))
            if count:
                self.assertEqual(event_stage(1, count), "Early")
                final_stage = "Late" if boundaries["Late"][0] <= count else "Middle"
                self.assertEqual(event_stage(count, count), final_stage)

    def test_decision_event_index_deduplicates_only_session_batch_identity(self):
        index = DecisionEventIndex()
        first = {"candidate_session_id": "s", "candidate_batch_id": 7, "candidate_count": 3}
        self.assertIsNotNone(index.observe(first))
        self.assertIsNone(index.observe({**first, "candidate_count": 9}))
        self.assertIsNotNone(index.observe({**first, "candidate_batch_id": 8}))
        self.assertIsNotNone(index.observe({**first, "candidate_session_id": "other"}))
        self.assertEqual([item["decision_event_index"] for item in index.events], [1, 2, 3])

    def test_pool_is_bounded_and_keeps_late_latest_with_deterministic_decisions(self):
        pool = StagedSnapshotPool()
        for event_index in range(1, 51):
            pool.observe(event_index)
        manifest = pool.manifest(50)
        self.assertLessEqual(manifest["retained_count"], 24)
        self.assertEqual(manifest["retained_event_indices"][:2], [1, 2])
        self.assertEqual(manifest["retained_event_indices"][-4:], [47, 48, 49, 50])
        self.assertTrue(manifest["late_event_opportunity"])
        self.assertTrue(manifest["capacity_exceeded"])
        self.assertTrue(any(item.action == "DISCARD" for item in pool.decisions))
        self.assertTrue(any(item.action == "REPLACE_MIDDLE" for item in pool.decisions))
        self.assertFalse(manifest["method_results_used"])
        self.assertEqual(manifest["middle_stream_seen"], 44)

    def test_pool_matches_standard_reservoir_and_is_reproducible_for_late_stream(self):
        first = StagedSnapshotPool()
        second = StagedSnapshotPool()
        for event_index in range(1, 61):
            first.observe(event_index)
            second.observe(event_index)
        self.assertEqual(first.retained_event_indices(), second.retained_event_indices())
        self.assertEqual(
            first.manifest(60)["middle_stream_seen"], 54,
        )
        # The reservoir is allowed to replace early middle entries with late
        # entries, but the latest reservation must remain an exact suffix.
        self.assertEqual(first.retained_event_indices()[-4:], [57, 58, 59, 60])
        self.assertTrue(any(index > 40 for index in first.retained_event_indices()[:-4]))

    def test_selection_is_stage_ordered_and_does_not_use_method_results(self):
        rows = [record(1, "early-a"), record(2, "early-a"), record(3, "early-b"),
                record(4, "early-c"), record(5, "middle-a"), record(6, "middle-b"),
                record(7, "middle-c"), record(8, "middle-d"), record(9, "late-a"),
                record(10, "late-b"), record(11, "late-invalid", strict="FAIL"),
                record(12, "late-m1", candidate_count=1)]
        selected = select_staged_problems(rows, 12)
        chosen = [item for item in selected if item["selection_status"] == "SELECTED"]
        self.assertEqual([item["decision_event_index"] for item in chosen], [1, 3, 5, 6, 9, 10])
        self.assertEqual({item["stage"] for item in chosen}, {"Early", "Middle", "Late"})
        self.assertEqual(len(chosen), 6)
        self.assertNotIn("planner_result", chosen[0])
        invalid = next(item for item in selected if item["candidate_batch_id"] == "late-invalid")
        self.assertEqual(invalid["selection_reason"], "STRICT_C1_LOADER_NOT_PASS")
        m1 = next(item for item in selected if item["candidate_batch_id"] == "late-m1")
        self.assertEqual(m1["selection_reason"], "CANDIDATE_COUNT_OUT_OF_SELECTION_RANGE")

    def test_s1_runner_forwards_explicit_pose_and_mode_without_old_early_stop(self):
        config = load_config(CONFIG)
        args = type("Args", (), {
            "config": CONFIG,
            "scene": "corridor",
            "run_id": 123,
            "episode_id": "s1-test",
            "explorer_executable": Path("/bin/true"),
            "control_executable": Path("/bin/true"),
            "explorer_params_file": Path("/etc/hosts"),
            "benchmark_launch_script": Path("/etc/hosts"),
        })()
        command = build_delegated_c1_command(args, Path("/identity.json"), Path("/attempt"))
        self.assertIn("--s1-staged-mode", command)
        source = (ROOT / "scripts/c3/run_c4_1_c1_real_capture.py").read_text(encoding="utf-8")
        from s1_return_contract import explorer_overrides
        self.assertIn("tag_ch2_decision_mode:=original_mrtsp", explorer_overrides(config))
        self.assertNotIn("--engineering-verification", command)
        pose = config["scenes"]["corridor"]["start_pose"]
        self.assertEqual(
            benchmark_launch_command(Path("/launch"), "corridor", pose),
            ["bash", "/launch", "corridor", "8.11", "-0.31", "0.1", "3.141592653589793"],
        )


if __name__ == "__main__":
    unittest.main()
