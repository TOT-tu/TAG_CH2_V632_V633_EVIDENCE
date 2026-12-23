#!/usr/bin/env python3
"""Offline acceptance tests for the independent Experiment 1 capture chain."""
from __future__ import annotations

import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from experiment1_capture_chain import (
    ARCHIVE_DIRECTORIES, CONFIG_PATH, configuration_id, effective_horizon,
    expected_edges, initialize_archive, load_config, scene_preflight, select_problems,
    validate_problem_record, validate_reference_context_binding,
)


def problem(m: int, sequence: int, batch: str, *, scene: str = "bookstore") -> dict:
    return {
        "problem_id": f"problem-{sequence}-{batch}", "episode_id": "episode-1",
        "scene_id": scene, "candidate_batch_id": batch, "capture_sequence": sequence,
        "candidate_count": m, "configured_planning_horizon": 8,
        "effective_horizon": min(8, m), "c1_validation_status": "PASS",
        "map_identity": "map-" + batch, "costmap_identity": "costmap-" + batch,
        "planner_identity": "GridBased-v1",
        "candidates": [{"candidate_id": f"c-{i}", "information_gain": i + 0.5} for i in range(1, m + 1)],
        "relations": [{"source_node_id": a, "target_node_id": b}
                      for a, b in sorted(expected_edges(m))],
    }


class CaptureChainTest(unittest.TestCase):
    def test_configuration_and_horizon_m2_to_m12(self):
        config = load_config()
        self.assertEqual(config["planning"]["configured_planning_horizon"], 8)
        self.assertEqual(config["configuration_id"], configuration_id(config))
        for m in (2, 3, 4, 5, 6, 7, 8, 12):
            self.assertEqual(effective_horizon(m), min(m, 8))
            self.assertEqual(len(expected_edges(m)), m * m)
            self.assertTrue(validate_problem_record(problem(m, 1, "batch-1"), config)["status"] == "PASS")

    def test_invalid_m_and_h_rejected(self):
        for m in (0, 13):
            with self.assertRaises(ValueError): effective_horizon(m)
        with self.assertRaises(ValueError): effective_horizon(2, 9)
        bad = problem(2, 1, "batch-1")
        bad["relations"] = bad["relations"][:-1]
        with self.assertRaisesRegex(ValueError, "RELATION_COVERAGE"):
            validate_problem_record(bad)

    def test_directed_relations_keep_robot_source_reverse_edges_and_no_self_loops(self):
        edges = expected_edges(4)
        self.assertEqual(len(edges), 16)
        self.assertTrue(all(source == 0 or source != target for source, target in edges))
        self.assertIn((1, 2), edges)
        self.assertIn((2, 1), edges)
        self.assertEqual({target for source, target in edges if source == 0}, {1, 2, 3, 4})

    def test_selection_zero_one_two_and_three_records(self):
        self.assertEqual(select_problems([]), [])
        one = select_problems([problem(2, 1, "batch-1")])
        self.assertEqual(one[0]["selection_status"], "SELECTED")
        two = select_problems([problem(2, 1, "batch-1"), problem(3, 2, "batch-2")])
        self.assertEqual([x["selection_status"] for x in two], ["SELECTED", "SELECTED"])
        three = select_problems([problem(2, 1, "batch-1"), problem(3, 2, "batch-2"), problem(4, 3, "batch-3")])
        self.assertEqual([x["selection_status"] for x in three], ["SELECTED", "SELECTED", "NOT_SELECTED"])
        self.assertEqual(three[2]["selection_reason"], "SELECTION_LIMIT_REACHED")

    def test_selection_duplicate_batch_id_map_and_event_order(self):
        records = [problem(3, 3, "batch-2"), problem(2, 1, "batch-1"), problem(4, 2, "batch-1")]
        selected = select_problems(records)
        self.assertEqual([x["selection_status"] for x in selected], ["SELECTED", "NOT_SELECTED", "SELECTED"])
        self.assertEqual(selected[1]["selection_reason"], "SAME_CANDIDATE_BATCH")
        duplicate = problem(2, 4, "batch-4")
        duplicate["problem_id"] = records[0]["problem_id"]
        result = select_problems(records + [duplicate])
        self.assertIn("DUPLICATE", [x["selection_status"] for x in result])

    def test_invalid_records_and_missing_sequence_are_retained(self):
        bad = problem(2, 1, "batch-1")
        bad["c1_validation_status"] = "FAIL"
        missing = problem(2, 2, "batch-2")
        missing["capture_sequence"] = None
        result = select_problems([bad, missing])
        self.assertEqual([x["selection_status"] for x in result], ["INVALID", "INVALID"])
        self.assertEqual(result[1]["selection_reason"], "MISSING_CAPTURE_SEQUENCE")

    def test_selection_is_independent_of_result_fields(self):
        base = [problem(2, 1, "batch-1"), problem(3, 2, "batch-2"), problem(4, 3, "batch-3")]
        changed = copy.deepcopy(base)
        for item in changed:
            item.update(reference_cost=999.0, risk_score=-999.0, sensitivity=123.0,
                        critical_perturbation=float("inf"), first_goal_flip=True,
                        planner_result="ACTION_FAILED")
        self.assertEqual(select_problems(base), select_problems(changed))

    def test_candidate_information_gain_and_identity_are_required(self):
        bad = problem(2, 1, "batch-1")
        del bad["candidates"][0]["information_gain"]
        with self.assertRaisesRegex(ValueError, "INFORMATION_GAIN"):
            validate_problem_record(bad)
        bad = problem(2, 1, "batch-1")
        bad["costmap_identity"] = "NOT_VERIFIED"
        with self.assertRaisesRegex(ValueError, "COSTMAP"):
            validate_problem_record(bad)

    def test_scene_preflight_bookstore_and_corridor(self):
        self.assertEqual(scene_preflight("bookstore")["status"], "PASS")
        corridor = scene_preflight("corridor")
        self.assertEqual(corridor["status"], "PARTIAL")
        self.assertEqual(corridor["start_status"], "CORRIDOR_START_NOT_VERIFIED")

    def test_reference_context_binding_and_mismatch(self):
        p = problem(4, 1, "batch-1")
        context = {key: p[key] for key in ("problem_id", "scene_id", "episode_id", "candidate_count", "effective_horizon", "map_identity", "costmap_identity", "planner_identity")}
        context.update(configured_planning_horizon=8, relation_count=16)
        self.assertEqual(validate_reference_context_binding(p, context)["status"], "PASS")
        context["costmap_identity"] = "other"
        with self.assertRaisesRegex(ValueError, "SOURCE_BINDING"):
            validate_reference_context_binding(p, context)

    def test_archive_initializer_creates_contract_only_and_zero_counters(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "EXPERIMENT1_RUN_OFFLINE_TEST"
            result = initialize_archive(root, "bookstore", "OFFLINE_TEST")
            self.assertEqual(result["status"], "NOT_RUN_OFFLINE_CONTRACT_ONLY")
            self.assertEqual(result["gazebo_starts"], 0)
            self.assertEqual(result["explorer_starts"], 0)
            self.assertEqual(result["compute_path_submissions"], 0)
            self.assertEqual(result["formal_episodes"], 0)
            self.assertEqual(set(result["required_archive_directories"]), set(ARCHIVE_DIRECTORIES))
            self.assertTrue((root / "capture_result.json").is_file())
            for name in ARCHIVE_DIRECTORIES:
                self.assertTrue((root / name).is_dir())

    def test_offline_runner_and_real_execution_gate(self):
        runner = Path(__file__).with_name("run_experiment1_capture.sh")
        self.assertEqual(subprocess.run(["bash", "-n", str(runner)]).returncode, 0)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "preflight.json"
            result = subprocess.run([str(runner), "--offline-preflight", "--scene", "bookstore", "--output", str(output)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0)
            data = json.loads(output.read_text())
            self.assertEqual(data["compute_path_submissions"], 0)
            blocked = subprocess.run([str(runner), "--real-execution-authorized", "--scene", "bookstore"], capture_output=True, text=True)
            self.assertEqual(blocked.returncode, 1)


if __name__ == "__main__":
    unittest.main()
