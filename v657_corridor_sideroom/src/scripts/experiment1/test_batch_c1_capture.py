#!/usr/bin/env python3
"""Focused offline tests for the batch C1 scene and stop contract."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "experiment1"), str(ROOT / "scripts" / "c3")]

from experiment1_capture_chain import (  # noqa: E402
    BATCH_CONFIG_PATH,
    load_config,
    scene_preflight,
    select_problems,
    validate_problem_record,
    validate_runtime_scene_identity,
)
from experiment1_real_runner import (  # noqa: E402
    _problem_path,
    build_delegated_c1_command,
)
from run_c4_1_c1_real_capture import (  # noqa: E402
    benchmark_launch_command,
    distinct_eligible_problem_records,
    experiment1_capture_stop_reason,
    build_parser,
)


class BatchC1CaptureTest(unittest.TestCase):
    @staticmethod
    def _record(problem_id, batch_id, m, sequence):
        return {
            "problem_id": problem_id,
            "episode_id": "EP-test",
            "scene_id": "bookstore",
            "candidate_batch_id": batch_id,
            "map_identity": "map-test",
            "costmap_identity": "costmap-test",
            "planner_identity": "planner-test",
            "c1_validation_status": "PASS",
            "source_format": "TEST_FIXTURE",
            "candidate_count": m,
            "configured_planning_horizon": 8,
            "effective_horizon": min(m, 8),
            "capture_sequence": sequence,
            "candidates": [{"candidate_id": f"candidate-{i}", "information_gain": float(i)}
                           for i in range(1, m + 1)],
            "relations": [
                {"source_node_id": 0, "target_node_id": i}
                for i in range(1, m + 1)
            ] + [
                {"source_node_id": i, "target_node_id": j}
                for i in range(1, m + 1)
                for j in range(1, m + 1) if i != j
            ],
        }

    def test_m1_is_structurally_valid_but_rejected_by_selection_gate(self):
        config = load_config(BATCH_CONFIG_PATH)
        record = self._record("m1", "batch-m1", 1, 1)
        self.assertEqual(validate_problem_record(record, config)["status"], "PASS")
        result = select_problems([record], config)
        self.assertEqual(result[0]["selection_status"], "NOT_SELECTED")
        self.assertEqual(result[0]["selection_reason"], "BELOW_MIN_CANDIDATE_COUNT")

    def test_m2_and_m12_are_accepted_and_selection_is_capture_ordered(self):
        config = load_config(BATCH_CONFIG_PATH)
        records = [
            self._record("m12", "batch-12", 12, 3),
            self._record("m2", "batch-2", 2, 1),
        ]
        selected = select_problems(records, config)
        by_id = {item["problem_id"]: item for item in selected}
        self.assertEqual(by_id["m2"]["selection_status"], "SELECTED")
        self.assertEqual(by_id["m12"]["selection_status"], "SELECTED")
        self.assertEqual(by_id["m2"]["selected_rank"], 1)
        self.assertEqual(by_id["m12"]["selected_rank"], 2)

    def test_distinct_batch_requirement_and_duplicate_problem_id_are_explicit(self):
        config = load_config(BATCH_CONFIG_PATH)
        first = self._record("first", "same", 2, 1)
        same_batch = self._record("same-batch", "same", 2, 2)
        distinct = self._record("distinct", "other", 2, 3)
        duplicate = copy.deepcopy(first)
        result = select_problems([first, same_batch, distinct, duplicate], config)
        self.assertEqual(result[0]["selection_status"], "SELECTED")
        by_id = {item["problem_id"]: item for item in result}
        self.assertEqual(by_id["same-batch"]["selection_reason"], "SAME_CANDIDATE_BATCH")
        self.assertEqual(by_id["distinct"]["selection_status"], "SELECTED")
        duplicate_result = next(item for item in result if item["selection_status"] == "DUPLICATE")
        self.assertEqual(duplicate_result["selection_reason"], "DUPLICATE_PROBLEM_ID")

    def test_selection_does_not_depend_on_planner_risk_or_sensitivity_fields(self):
        config = load_config(BATCH_CONFIG_PATH)
        clean = self._record("clean", "batch-clean", 2, 1)
        decorated = self._record("decorated", "batch-decorated", 2, 2)
        decorated.update({
            "reference_result": {"status": "FAIL"},
            "reference_cost": 999999.0,
            "risk_score": -1.0,
            "sensitivity": 999.0,
            "planner_result": {"status": "ABORTED"},
        })
        clean_result = select_problems([clean, decorated], config)
        decorated_result = select_problems([clean, copy.deepcopy(decorated)], config)
        self.assertEqual(
            [(x["problem_id"], x["selection_status"], x["selection_reason"])
             for x in clean_result],
            [(x["problem_id"], x["selection_status"], x["selection_reason"])
             for x in decorated_result],
        )
        self.assertNotIn("reference_result", decorated_result[1])

    def test_both_scene_preflights_and_corridor_identity_are_real_configured(self):
        config = load_config(BATCH_CONFIG_PATH)
        self.assertEqual(scene_preflight("bookstore", config)["status"], "PASS")
        corridor = scene_preflight("corridor", config)
        self.assertEqual(corridor["status"], "PASS")
        self.assertEqual(config["scenes"]["corridor"]["start_id"], "CORRIDOR_S0")
        self.assertEqual(config["scenes"]["corridor"]["start_pose"]["x"], -8.11)

        runtime = {
            "requested_scene": "corridor",
            "runtime_scene": "corridor",
            "start_id": "CORRIDOR_S0",
            "world_sha256": config["scenes"]["corridor"]["world_sha256"],
            "benchmark_launch_sha256": config["scenes"]["corridor"]["benchmark_launch_sha256"],
            "capture_configuration_id": config["configuration_id"],
            "configuration_family": config["configuration_family"],
        }
        self.assertEqual(validate_runtime_scene_identity("corridor", config, runtime)["status"], "PASS")
        bad = copy.deepcopy(runtime)
        bad["world_sha256"] = "0" * 64
        self.assertEqual(validate_runtime_scene_identity("corridor", config, bad)["status"], "FAIL")
        bad = copy.deepcopy(runtime)
        bad["requested_scene"] = "bookstore"
        self.assertEqual(validate_runtime_scene_identity("corridor", config, bad)["status"], "FAIL")

    def test_production_benchmark_command_forwards_both_scenes_and_legacy_default(self):
        script = Path("/opt/benchmark_ws/launch.sh")
        self.assertEqual(benchmark_launch_command(script, "corridor"), ["bash", str(script), "corridor"])
        self.assertEqual(benchmark_launch_command(script, "bookstore"), ["bash", str(script), "bookstore"])
        with self.assertRaises(ValueError):
            benchmark_launch_command(script, "unknown")
        self.assertEqual(build_parser().parse_args(["--self-test"]).scene, "bookstore")

    def test_experiment1_runner_forwards_scene_and_selection_protocol(self):
        config = load_config(BATCH_CONFIG_PATH)
        args = SimpleNamespace(
            config=BATCH_CONFIG_PATH,
            scene="corridor",
            run_id=12345,
            episode_id="batch-corridor-test",
            explorer_executable=Path("/bin/true"),
            control_executable=Path("/bin/true"),
            explorer_params_file=Path("/etc/hosts"),
            benchmark_launch_script=Path("/etc/hosts"),
        )
        command = build_delegated_c1_command(args, Path("/identity.json"), Path("/attempt"))
        self.assertEqual(command[command.index("--scene") + 1], "corridor")
        self.assertEqual(command[command.index("--selection-protocol-id") + 1],
                         config["selection"]["selection_policy"])

    def test_nested_container_event_path_maps_to_host_attempt_root(self):
        attempt = Path("/host-evidence/EP04/attempt")
        observed = "/episode/EP04/attempt/c1_export/problem_abc"
        self.assertEqual(
            _problem_path(attempt, observed),
            attempt / "c1_export/problem_abc",
        )
        self.assertEqual(
            _problem_path(attempt, "/episode/c1_export/problem_xyz"),
            attempt / "c1_export/problem_xyz",
        )

    def test_first_two_distinct_eligible_batches_stop_and_duplicates_do_not(self):
        records = [
            {"problem_id": "p1", "candidate_batch_id": "batch-1", "is_strict_target": True},
            {"problem_id": "p2", "candidate_batch_id": "batch-1", "is_strict_target": True},
            {"problem_id": "p3", "candidate_batch_id": "batch-2", "is_strict_target": True},
            {"problem_id": "p4", "candidate_batch_id": "batch-3", "is_strict_target": True},
        ]
        selected = distinct_eligible_problem_records(records)
        self.assertEqual([x["problem_id"] for x in selected], ["p1", "p3"])
        self.assertEqual(experiment1_capture_stop_reason(
            eligible_count=2, elapsed_s=4.0, exported_count=2, navigate_count=1),
            "TWO_DISTINCT_ELIGIBLE_PROBLEMS")
        self.assertIsNone(experiment1_capture_stop_reason(
            eligible_count=1, elapsed_s=4.0, exported_count=1, navigate_count=1))

    def test_boundaries_and_no_problem_are_classified_without_extra_sample(self):
        self.assertEqual(experiment1_capture_stop_reason(
            eligible_count=1, elapsed_s=90.0, exported_count=1, navigate_count=1),
            "CAPTURE_DEADLINE_REACHED")
        self.assertEqual(experiment1_capture_stop_reason(
            eligible_count=0, elapsed_s=10.0, exported_count=3, navigate_count=0),
            "C1_EXPORT_LIMIT_REACHED")
        self.assertEqual(experiment1_capture_stop_reason(
            eligible_count=0, elapsed_s=10.0, exported_count=1, navigate_count=3),
            "NAVIGATE_GOAL_LIMIT_REACHED")


if __name__ == "__main__":
    unittest.main()
