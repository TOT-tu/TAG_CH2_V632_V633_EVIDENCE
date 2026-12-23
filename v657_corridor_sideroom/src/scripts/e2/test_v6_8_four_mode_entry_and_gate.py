#!/usr/bin/env python3
"""V6.8 Work Package A tests (A1, A3, A4): 4-mode formal entry, dual-node strategy gate, and negative mutations."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPLORER = pathlib.Path("/home/robot/frontier_exploration_ros2")
WORLD = pathlib.Path("/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/bookstore/bookstore.world")

from scripts.e1 import prestart_parameter_gate
from scripts.e2.validate_ch2_formal_bookstore import git_head, validate

FOUR_MODES = (
    ("full_plancost_dp", "FULL_PLANCOST_DP_V1"),
    ("full_plancost_da", "FULL_PLANCOST_DA_V1"),
    ("full_plancost_direction", "FULL_PLANCOST_DIRECTION_V1"),
    ("full_plancost_da_direction", "FULL_PLANCOST_DA_DIRECTION_V1"),
    ("full_plancost", "FULL_PLANCOST_DA_DIRECTION_V1"),
)


class TestV68FourModeEntryAndGate(unittest.TestCase):
    def test_a1_four_modes_and_alias_pass_wrapper_offline_preflight(self):
        for idx, (algo_cli, expected_id) in enumerate(FOUR_MODES, start=1):
            with tempfile.TemporaryDirectory(prefix=f"v68_a1_{algo_cli}_") as td:
                root = pathlib.Path(td)
                deploy = root / "deploy"
                deploy.mkdir()
                ev = root / "ev"
                reg = root / "reg.json"
                proc = subprocess.run(
                    [
                        "bash",
                        str(ROOT / "scripts/e2/run_ch2_formal_bookstore.sh"),
                        "--offline-preflight",
                        "--algorithm", algo_cli,
                        "--seed", "1",
                        "--candidate-gain-exponent", "0.0",
                        "--run-id", str(998000 + idx),
                        "--deployment", str(deploy),
                        "--evidence", str(ev),
                        "--identity-registry", str(reg),
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 0, f"{algo_cli}: {proc.stdout}\n{proc.stderr}")
                sg = json.loads((root / "ev.static_gate.json").read_text(encoding="utf-8"))
                self.assertEqual(sg["status"], "PASS_STATIC")
                self.assertEqual(sg["algorithm_id"], expected_id)
                self.assertEqual(sg["strategy"], expected_id)
                self.assertEqual(sg["expected_parameter_counts"]["/tag_ch2_online_decision_node"], 40)

    def test_a1_j_allows_half_and_pad_reject_nonzero_cge(self):
        algo_sha = git_head(ROOT)
        exp_sha = git_head(EXPLORER)
        # J allows 0.5
        for j_cli in ("full_plancost", "full_plancost_da_direction"):
            res = validate(ROOT, EXPLORER, WORLD, j_cli, "FULL_PLANCOST_DA_DIRECTION_V1",
                           algo_sha, exp_sha, "1", start_name="S0", candidate_gain_exponent=0.5)
            self.assertEqual(res["status"], "PASS_STATIC")
            self.assertAlmostEqual(float(res["candidate_gain_exponent"]), 0.5)
        # P/A/D reject 0.5
        for pad_cli, pad_id in (
            ("full_plancost_dp", "FULL_PLANCOST_DP_V1"),
            ("full_plancost_da", "FULL_PLANCOST_DA_V1"),
            ("full_plancost_direction", "FULL_PLANCOST_DIRECTION_V1"),
        ):
            with self.assertRaisesRegex(ValueError, "CANDIDATE_GAIN_EXPONENT_FULL_PLANCOST_ONLY"):
                validate(ROOT, EXPLORER, WORLD, pad_cli, pad_id,
                         algo_sha, exp_sha, "1", start_name="S0", candidate_gain_exponent=0.5)

    def test_a1_original_mrtsp_preserved(self):
        algo_sha = git_head(ROOT)
        exp_sha = git_head(EXPLORER)
        res = validate(ROOT, EXPLORER, WORLD, "original", "original_mrtsp",
                       algo_sha, exp_sha, "1", start_name="S0", candidate_gain_exponent=0.0)
        self.assertEqual(res["status"], "PASS_STATIC")
        self.assertEqual(res["algorithm_id"], "ORIGINAL_MRTSP")

    def test_a3_pj_mismatch_is_only_decision_node_strategy(self):
        payload, exit_code, readback = self._run_prestart_gate(
            decision_overrides={
                "tag_ch2_selection_strategy": ("string", "FULL_PLANCOST_DA_DIRECTION_V1"),
            },
        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(payload["status"], "FAIL")
        self.assertEqual(readback["targets"], [
            "/frontier_explorer", "/tag_ch2_online_decision_node",
        ])
        failures = [
            (node, item["name"], item["reason"])
            for node, results in payload["parameter_results"].items()
            for item in results if item["status"] != "PASS"
        ]
        self.assertEqual(failures, [
            ("/tag_ch2_online_decision_node", "tag_ch2_selection_strategy",
             "TYPE_OR_VALUE_MISMATCH"),
        ])
        self.assertEqual(readback["start_calls"], 0)
        self.assertEqual(readback["cleanup"], {"initialized": 1, "shutdown": 1, "destroyed": 1})

    def _run_prestart_gate(
        self,
        explorer_overrides=None,
        decision_overrides=None,
        missing_parameters=None,
        timeout_target=None,
        service_output_directory=None,
    ):
        import yaml

        yaml_dp = ROOT / "scripts/e2/config/tag_ch2_online_explorer_full_plancost_dp.yaml"
        e2_configuration = ROOT / "scripts/e2/e2_pilot_configuration.json"
        source_revision = "f" * 40
        run_id = "V68_A3_RAW_RESPONSE"
        readback = {
            "targets": [],
            "requests": [],
            "start_calls": 0,
            "cleanup": {"initialized": 0, "shutdown": 0, "destroyed": 0},
        }

        class ParameterValue:
            def __init__(self, ros_type, value):
                type_ids = {"bool": 1, "integer": 2, "double": 3, "string": 4}
                python_types = {"bool": bool, "integer": int, "double": float, "string": str}
                if ros_type in python_types and type(value) is not python_types[ros_type]:
                    raise AssertionError(f"invalid {ros_type} fixture value: {value!r}")
                self.type = type_ids.get(ros_type, 0)
                self.bool_value = value if ros_type == "bool" else False
                self.integer_value = value if ros_type == "integer" else 0
                self.double_value = value if ros_type == "double" else 0.0
                self.string_value = value if ros_type == "string" else ""

        class Future:
            def __init__(self, values):
                self._values = values

            def done(self):
                return True

            def exception(self):
                return None

            def result(self):
                return types.SimpleNamespace(values=self._values)

        def service_values(raw_values):
            typed = {}
            for name, value in raw_values.items():
                if isinstance(value, bool):
                    ros_type = "bool"
                elif isinstance(value, int):
                    ros_type = "integer"
                elif isinstance(value, float):
                    ros_type = "double"
                elif isinstance(value, str):
                    ros_type = "string"
                else:
                    raise AssertionError(f"unsupported fixture value for {name}: {value!r}")
                typed[name] = (ros_type, value)
            return typed

        with tempfile.TemporaryDirectory(prefix="v68_a3_gate_") as directory:
            output_directory = str(pathlib.Path(directory) / "out")
            actual_output_directory = service_output_directory or output_directory
            explorer_yaml = yaml.safe_load(yaml_dp.read_text(encoding="utf-8"))[
                "frontier_explorer"
            ]["ros__parameters"]
            explorer_values = {
                "use_sim_time": True,
                "autostart": False,
                "control_service_enabled": True,
                "goal_preemption_enabled": True,
                "goal_skip_on_blocked_goal": True,
                "escape_enabled": True,
                "return_to_start_on_complete": True,
                **explorer_yaml,
                "ours_endgame_policy_mode": "off",
                "ours_endgame_evidence_directory": actual_output_directory,
                "episode_boundary_observation_enabled": True,
                "episode_boundary_episode_id": run_id,
                "episode_boundary_event_topic": "/explore/episode_boundary_event",
                "tag_ch2_legacy_decision_path_enabled": explorer_yaml.get(
                    "tag_ch2_legacy_decision_path_enabled", False
                ),
            }
            configuration = json.loads(e2_configuration.read_text(encoding="utf-8"))
            algorithm = configuration["algorithms"]["FULL_PLANCOST_DP_V1"]
            decision_values = {
                "use_sim_time": True,
                "run_id": 1,
                "required_source_revision": source_revision,
                "output_directory": actual_output_directory,
                "raw_costmap_pair_observability_enabled": False,
                "lightweight_raw_cost_currency_enabled": False,
                "planner_action_name": "/compute_path_to_pose",
                "planner_id": "GridBased",
                "planner_use_start": True,
                "max_candidates": algorithm["max_candidates"],
                "planning_horizon": algorithm["planning_horizon"],
                "query_budget": algorithm["query_budget"],
                "episode_query_budget": 450,
                "dp_budget": algorithm["dp_budget"],
                "max_refreezes": 0,
                "phase1_alpha": algorithm["phase1_alpha"],
                "distance_weight": algorithm["distance_weight"],
                "sensor_range_m": algorithm["sensor_range_m"],
                "gain_exponent": algorithm["gain_exponent"],
                "cost_epsilon": 1.0e-9,
                "corridor_half_width_m": 0.5,
                "occupied_threshold": 65,
                "risk_weight_occupied": 0.4,
                "risk_weight_unknown": 0.2,
                "risk_weight_navigation_cost": 0.4,
                "decision_cycle_duration_s": 24.0,
                "cost_max_age_s": 24.0,
                "risk_max_age_s": 24.0,
                "prepare_timeout_s": 5.0,
                "server_wait_timeout_s": 5.0,
                "query_deadline_s": 10.0,
                "cleanup_timeout_s": 5.0,
                "oracle_query_wait_timeout_s": 16.0,
                "oracle_cleanup_wait_timeout_s": 6.0,
                "tag_ch2_selection_strategy": "FULL_PLANCOST_DP_V1",
                "candidate_gain_exponent": 0.0,
                "relative_cost_slack": algorithm["relative_cost_slack"],
                "orientation_weight": algorithm["orientation_weight"],
                "full_plancost_episode_query_budget": algorithm[
                    "full_plancost_episode_query_budget"
                ],
                "full_plancost_max_decision_requests": algorithm[
                    "full_plancost_max_decision_requests"
                ],
            }
            actual = {
                "/frontier_explorer": service_values(explorer_values),
                "/tag_ch2_online_decision_node": service_values(decision_values),
            }
            for node, overrides in (
                ("/frontier_explorer", explorer_overrides or {}),
                ("/tag_ch2_online_decision_node", decision_overrides or {}),
            ):
                for name, response in overrides.items():
                    if response is None:
                        actual[node].pop(name, None)
                    else:
                        actual[node][name] = response
            for node, name in (missing_parameters or []):
                actual[node].pop(name, None)

            class ParameterClient:
                def __init__(self, node, target):
                    self.target = target
                    readback["targets"].append(target)

                def wait_for_services(self, timeout_sec):
                    return self.target != timeout_target

                def get_parameters(self, names):
                    readback["requests"].append((self.target, list(names)))
                    values = [
                        ParameterValue(*actual[self.target].get(name, ("NOT_SET", None)))
                        for name in names
                    ]
                    return Future(values)

            def create_node(name):
                def destroy():
                    readback["cleanup"]["destroyed"] += 1
                return types.SimpleNamespace(destroy_node=destroy)

            fake_rclpy = types.ModuleType("rclpy")
            fake_rclpy.create_node = create_node
            fake_rclpy.init = lambda: readback["cleanup"].__setitem__(
                "initialized", readback["cleanup"]["initialized"] + 1
            )
            fake_rclpy.shutdown = lambda: readback["cleanup"].__setitem__(
                "shutdown", readback["cleanup"]["shutdown"] + 1
            )
            fake_rclpy.spin_until_future_complete = lambda node, future, timeout_sec: None
            fake_parameter_client = types.ModuleType("rclpy.parameter_client")
            fake_parameter_client.AsyncParameterClient = ParameterClient
            output = pathlib.Path(directory) / "readback.json"
            argv = [
                "prestart_parameter_gate.py",
                "--mode", "FULL_PLANCOST_DP_V1",
                "--explorer-yaml", str(yaml_dp),
                "--e2-configuration", str(e2_configuration),
                "--source-revision", source_revision,
                "--run-id", run_id,
                "--output-directory", output_directory,
                "--output", str(output),
            ]
            with mock.patch.dict(
                sys.modules,
                {"rclpy": fake_rclpy, "rclpy.parameter_client": fake_parameter_client},
            ), mock.patch.object(sys, "argv", argv):
                exit_code = prestart_parameter_gate.main()
            return json.loads(output.read_text(encoding="utf-8")), exit_code, readback

    def test_v616_budget_drift(self):
        for option in ("--max-planner-submissions", "--episode-query-budget"):
            proc = subprocess.run(["bash", str(ROOT / "scripts/e1/run_e1_online.sh"),
                                   "--preflight", "--algorithm-id", "FULL_PLANCOST_DP_V1",
                                   option, "2400"], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("FULL_PLANCOST_EPISODE_BUDGET_MISMATCH", proc.stderr)
        for name in ("full_plancost_episode_query_budget", "episode_query_budget"):
            payload, code, audit = self._run_prestart_gate(
                decision_overrides={name: ("integer", 2400)})
            self.assertEqual(code, 1)
            rows = payload["parameter_results"]["/tag_ch2_online_decision_node"]
            self.assertEqual([(r["name"], r["actual_value"]) for r in rows if r["reason"] == "TYPE_OR_VALUE_MISMATCH"],
                             [(name, 2400)])
            self.assertEqual(audit["start_calls"], 0)
            self.assertEqual(audit["cleanup"], {"initialized": 1, "destroyed": 1, "shutdown": 1})

    def test_a3_readback_baseline_and_node_specific_failures(self):
        baseline, baseline_exit, baseline_readback = self._run_prestart_gate()
        self.assertEqual(baseline_exit, 0)
        self.assertEqual(baseline["status"], "PASS")
        self.assertTrue(baseline["all_required_parameters_verified"])
        self.assertEqual(baseline_readback["targets"], [
            "/frontier_explorer", "/tag_ch2_online_decision_node",
        ])
        self.assertTrue(all(names for _, names in baseline_readback["requests"]))
        self.assertEqual(baseline_readback["start_calls"], 0)
        self.assertEqual(baseline_readback["cleanup"], {
            "initialized": 1, "shutdown": 1, "destroyed": 1,
        })

        old_fixture, old_exit, old_readback = self._run_prestart_gate(
            service_output_directory="/tmp/v68_a3_raw_response",
        )
        self.assertEqual(old_exit, 1)
        old_failures = [
            (node, item["name"], item["reason"])
            for node, results in old_fixture["parameter_results"].items()
            for item in results if item["status"] != "PASS"
        ]
        self.assertEqual(old_failures, [
            ("/frontier_explorer", "ours_endgame_evidence_directory",
             "TYPE_OR_VALUE_MISMATCH"),
            ("/tag_ch2_online_decision_node", "output_directory",
             "TYPE_OR_VALUE_MISMATCH"),
        ])
        self.assertEqual(old_readback["start_calls"], 0)
        self.assertEqual(old_readback["cleanup"], {
            "initialized": 1, "shutdown": 1, "destroyed": 1,
        })

        for node in ("/frontier_explorer", "/tag_ch2_online_decision_node"):
            missing, missing_exit, readback = self._run_prestart_gate(
                missing_parameters=[(node, "tag_ch2_selection_strategy")],
            )
            self.assertEqual(missing_exit, 1)
            failure = next(
                item for item in missing["parameter_results"][node]
                if item["name"] == "tag_ch2_selection_strategy"
            )
            self.assertEqual(
                (failure["actual_type"], failure["reason"]), ("NOT_SET", "MISSING")
            )
            self.assertEqual(readback["start_calls"], 0)
            self.assertEqual(readback["cleanup"], {
                "initialized": 1, "shutdown": 1, "destroyed": 1,
            })

        for node, name in (
            ("/frontier_explorer", "dp_planning_horizon"),
            ("/tag_ch2_online_decision_node", "max_candidates"),
        ):
            overrides = {name: ("string", "8" if name == "dp_planning_horizon" else "4")}
            wrong_type, wrong_type_exit, readback = self._run_prestart_gate(
                explorer_overrides=overrides if node == "/frontier_explorer" else None,
                decision_overrides=overrides if node == "/tag_ch2_online_decision_node" else None,
            )
            self.assertEqual(wrong_type_exit, 1)
            failure = next(
                item for item in wrong_type["parameter_results"][node]
                if item["name"] == name
            )
            self.assertEqual(
                (failure["actual_type"], failure["actual_value"], failure["reason"]),
                ("string", overrides[name][1], "TYPE_OR_VALUE_MISMATCH"),
            )
            self.assertEqual(readback["start_calls"], 0)
            self.assertEqual(readback["cleanup"], {
                "initialized": 1, "shutdown": 1, "destroyed": 1,
            })

        for node in ("/frontier_explorer", "/tag_ch2_online_decision_node"):
            timeout, timeout_exit, readback = self._run_prestart_gate(timeout_target=node)
            self.assertEqual(timeout_exit, 1)
            self.assertIn(f"NODE_IDENTITY_OR_PARAMETER_SERVICE_TIMEOUT:{node}", timeout["error"])
            self.assertEqual(readback["start_calls"], 0)
            self.assertEqual(readback["cleanup"], {
                "initialized": 1, "shutdown": 1, "destroyed": 1,
            })

    def test_a3_wrong_strategy_is_rejected_at_each_node(self):
        for node in ("/frontier_explorer", "/tag_ch2_online_decision_node"):
            overrides = {"tag_ch2_selection_strategy": ("string", "FULL_PLANCOST_DA_V1")}
            result, exit_code, readback = self._run_prestart_gate(
                explorer_overrides=overrides if node == "/frontier_explorer" else None,
                decision_overrides=overrides if node == "/tag_ch2_online_decision_node" else None,
            )
            self.assertEqual(exit_code, 1)
            failure = next(
                item for item in result["parameter_results"][node]
                if item["name"] == "tag_ch2_selection_strategy"
            )
            self.assertEqual(
                (failure["actual_type"], failure["actual_value"], failure["reason"]),
                ("string", "FULL_PLANCOST_DA_V1", "TYPE_OR_VALUE_MISMATCH"),
            )
            self.assertEqual(readback["start_calls"], 0)
            self.assertEqual(readback["cleanup"], {
                "initialized": 1, "shutdown": 1, "destroyed": 1,
            })

    def test_a3_unknown_suffix_and_strategy_mismatch_rejected(self):
        algo_sha = git_head(ROOT)
        exp_sha = git_head(EXPLORER)
        with self.assertRaisesRegex(ValueError, "ALGORITHM_INVALID"):
            validate(ROOT, EXPLORER, WORLD, "full_plancost_unknown", "FULL_PLANCOST_UNKNOWN_V1",
                     algo_sha, exp_sha, "1", start_name="S0")
        with self.assertRaisesRegex(ValueError, "ALGORITHM_STRATEGY_MISMATCH"):
            validate(ROOT, EXPLORER, WORLD, "full_plancost_dp", "FULL_PLANCOST_DA_DIRECTION_V1",
                     algo_sha, exp_sha, "1", start_name="S0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
