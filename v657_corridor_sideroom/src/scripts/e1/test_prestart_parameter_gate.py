#!/usr/bin/env python3
import json
import pathlib
import tempfile
import unittest

from prestart_parameter_gate import (MODE_CONTRACTS, compare_parameters, expected_parameters,
                                     validate_parameter_response, validate_readback_and_write_audit,
                                     validate_start_gate_audit)


ROOT = pathlib.Path(__file__).resolve().parents[2]


class PrestartParameterGateTest(unittest.TestCase):
    def specs(self, mode, yaml_name=None):
        if yaml_name is None:
            yaml_name = {
                "ORIGINAL_MRTSP": "original_mrtsp_explorer.yaml",
                "HEURISTIC_DP_ONLINE": "tag_ch2_online_explorer_heuristic.yaml",
                "TWO_STAGE_OURS_ONLINE": "tag_ch2_online_explorer_ours.yaml",
                "FULL_PLANCOST_DA_DIRECTION_V1": "tag_ch2_online_explorer_full_plancost_da_direction.yaml",
            }[mode]
        return expected_parameters(
            mode,
            ROOT / "scripts/e2/config" / yaml_name,
            ROOT / "scripts/e2/e2_pilot_configuration.json",
            "a" * 40,
            "RUN-1",
            "/tmp/RUN-1",
        )

    def actual(self, specs):
        return {item.name: (item.ros_type, item.value) for item in specs}

    def test_original_all_parameters_match_and_no_algorithm_node(self):
        expected = self.specs("ORIGINAL_MRTSP")
        self.assertNotIn("/tag_ch2_online_decision_node", expected)
        result = compare_parameters(expected["/frontier_explorer"], self.actual(expected["/frontier_explorer"]))
        self.assertTrue(all(item["status"] == "PASS" for item in result))

    def test_heuristic_all_parameters_match_and_zero_query_budget(self):
        expected = self.specs("HEURISTIC_DP_ONLINE")
        flat = [item for group in expected.values() for item in group]
        result = compare_parameters(flat, self.actual(flat))
        self.assertTrue(all(item["status"] == "PASS" for item in result))
        self.assertEqual(next(item.value for item in flat if item.name == "query_budget"), 0)

    def test_ours_all_parameters_match_and_query_budget_three(self):
        expected = self.specs("TWO_STAGE_OURS_ONLINE")
        flat = [item for group in expected.values() for item in group]
        result = compare_parameters(flat, self.actual(flat))
        self.assertTrue(all(item["status"] == "PASS" for item in result))
        self.assertEqual(next(item.value for item in flat if item.name == "query_budget"), 3)
        self.assertEqual(next(item.value for item in expected["/frontier_explorer"] if item.name == "tag_ch2_selection_strategy"), "two_stage_ours")

    def test_ours_raw_costmap_observability_is_explicitly_read_back(self):
        expected = expected_parameters(
            "TWO_STAGE_OURS_ONLINE",
            ROOT / "scripts/e2/config/tag_ch2_online_explorer_ours.yaml",
            ROOT / "scripts/e2/e2_pilot_configuration.json",
            "a" * 40, "RUN-RAW", "/tmp/RUN-RAW", True,
        )
        item = next(item for item in expected["/tag_ch2_online_decision_node"]
                    if item.name == "raw_costmap_pair_observability_enabled")
        self.assertEqual((item.ros_type, item.value), ("bool", True))

    def test_lightweight_parameter_readback_and_fixed_budgets(self):
        expected = expected_parameters(
            "TWO_STAGE_OURS_ONLINE", ROOT / "scripts/e2/config/tag_ch2_online_explorer_ours.yaml",
            ROOT / "scripts/e2/e2_pilot_configuration.json", "a" * 40,
            "LW", "/tmp/LW", False, True)
        group = expected["/tag_ch2_online_decision_node"]
        values = {item.name: item.value for item in group}
        self.assertTrue(values["lightweight_raw_cost_currency_enabled"])
        self.assertEqual((values["query_budget"], values["dp_budget"]), (3, 32))
        actual = self.actual(group)
        actual["lightweight_raw_cost_currency_enabled"] = ("bool", False)
        self.assertTrue(any(item["status"] != "PASS" for item in compare_parameters(group, actual)))

    def test_mode_contract_rejects_cross_loaded_yaml_and_unknown_mode(self):
        with self.assertRaisesRegex(ValueError, "MODE_CONTRACT_MISMATCH"):
            self.specs("TWO_STAGE_OURS_ONLINE", "tag_ch2_online_explorer_heuristic.yaml")
        with self.assertRaisesRegex(ValueError, "MODE_CONTRACT_MISMATCH"):
            self.specs("HEURISTIC_DP_ONLINE", "tag_ch2_online_explorer_ours.yaml")
        with self.assertRaises(ValueError):
            expected_parameters("UNKNOWN_ALGORITHM", ROOT / "scripts/e2/config/original_mrtsp_explorer.yaml",
                                ROOT / "scripts/e2/e2_pilot_configuration.json", "a" * 40, "RUN", "/tmp/RUN")

    def test_mode_contract_rejects_wrong_budget_and_strategy(self):
        with tempfile.TemporaryDirectory() as directory:
            config = pathlib.Path(directory) / "config.json"
            payload = json.loads((ROOT / "scripts/e2/e2_pilot_configuration.json").read_text())
            payload["algorithms"]["TWO_STAGE_OURS_ONLINE"]["query_budget"] = 0
            config.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "ALGORITHM_CONTRACT_MISMATCH"):
                expected_parameters("TWO_STAGE_OURS_ONLINE", ROOT / "scripts/e2/config/tag_ch2_online_explorer_ours.yaml",
                                    config, "a" * 40, "RUN", "/tmp/RUN")

    def test_negative_values_types_missing_and_timeout_inputs_reject(self):
        expected = self.specs("HEURISTIC_DP_ONLINE")
        flat = [item for group in expected.values() for item in group]
        actual = self.actual(flat)
        actual["query_budget"] = ("integer", 1)
        self.assertEqual(next(x for x in compare_parameters(flat, actual) if x["name"] == "query_budget")["status"], "FAIL")
        actual["query_budget"] = ("string", "0")
        self.assertEqual(next(x for x in compare_parameters(flat, actual) if x["name"] == "query_budget")["reason"], "TYPE_OR_VALUE_MISMATCH")
        del actual["query_budget"]
        self.assertEqual(next(x for x in compare_parameters(flat, actual) if x["name"] == "query_budget")["reason"], "MISSING")

    def test_incomplete_parameter_response_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "PARAMETER_RESPONSE_INCOMPLETE"):
            validate_parameter_response(["a", "b"], [1])
        with self.assertRaisesRegex(ValueError, "PARAMETER_REQUEST_INVALID"):
            validate_parameter_response([], [])

    def test_float_tolerance_and_exact_integer_bool_string(self):
        expected = self.specs("ORIGINAL_MRTSP")["/frontier_explorer"]
        actual = self.actual(expected)
        actual["goal_preemption_complete_if_within_m"] = ("double", 0.5000000005)
        self.assertTrue(all(x["status"] == "PASS" for x in compare_parameters(expected, actual)))
        actual["goal_preemption_complete_if_within_m"] = ("double", 0.5001)
        self.assertEqual(next(x for x in compare_parameters(expected, actual) if x["name"] == "goal_preemption_complete_if_within_m")["status"], "FAIL")

    def test_readback_audit_is_hash_and_timing_bound(self):
        import time
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            readback = root / "readback.json"
            audit = root / "audit.json"
            readback.write_text(json.dumps({
                "schema": "tag_ch2_prestart_parameter_readback_v1",
                "run_id": "RUN-1", "algorithm_id": "TWO_STAGE_OURS_ONLINE",
                "explorer_source_sha": "a" * 40, "status": "PASS",
                "all_required_parameters_verified": True,
                "all_required_parameter_results_present": True,
                "all_expected_names_present": True,
                "parameter_spec_count": 76,
                "parameter_results": {
                    "/frontier_explorer": [{
                        "name": f"explorer_{i}", "expected_type": "integer", "actual_type": "integer",
                        "expected_value": i, "actual_value": i, "status": "PASS", "reason": "MATCH",
                    } for i in range(44)],
                    "/tag_ch2_online_decision_node": [{
                        "name": f"online_{i}", "expected_type": "integer", "actual_type": "integer",
                        "expected_value": i, "actual_value": i, "status": "PASS", "reason": "MATCH",
                    } for i in range(32)],
                },
                "readback_completed_monotonic_ns": time.monotonic_ns() - 1000000,
            }))
            self.assertEqual(validate_readback_and_write_audit(
                readback, audit, "RUN-1", "TWO_STAGE_OURS_ONLINE", "a" * 40, 0), 0)
            self.assertEqual(validate_start_gate_audit(
                audit, readback, "RUN-1", "TWO_STAGE_OURS_ONLINE", "a" * 40), 0)
            payload = json.loads(audit.read_text())
            payload["readback_result_sha256"] = "tampered"
            audit.write_text(json.dumps(payload))
            self.assertEqual(validate_start_gate_audit(
                audit, readback, "RUN-1", "TWO_STAGE_OURS_ONLINE", "a" * 40), 1)

    def test_readback_summary_cannot_replace_parameter_details(self):
        import time
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            readback = root / "readback.json"
            audit = root / "audit.json"
            readback.write_text(json.dumps({
                "schema": "tag_ch2_prestart_parameter_readback_v1",
                "run_id": "RUN-1", "algorithm_id": "TWO_STAGE_OURS_ONLINE",
                "explorer_source_sha": "a" * 40, "status": "PASS",
                "all_required_parameters_verified": True,
                "all_required_parameter_results_present": True,
                "all_expected_names_present": True, "parameter_spec_count": 1,
                "parameter_results": {"/frontier_explorer": [{"name": "only_summary"}]},
                "readback_completed_monotonic_ns": time.monotonic_ns() - 1000000,
            }))
            self.assertEqual(validate_readback_and_write_audit(
                readback, audit, "RUN-1", "TWO_STAGE_OURS_ONLINE", "a" * 40, 0), 1)

    def test_full_plancost_requires_baseline_fallback_false_and_rejects_true_missing_or_wrong_type(self):
        import yaml
        expected = self.specs("FULL_PLANCOST_DA_DIRECTION_V1")
        explorer_items = expected["/frontier_explorer"]
        online_items = expected["/tag_ch2_online_decision_node"]
        online_map = {item.name: (item.ros_type, item.value) for item in online_items}
        explorer_map = {item.name: (item.ros_type, item.value) for item in explorer_items}
        self.assertEqual(online_map["max_candidates"], ("integer", 4))
        self.assertEqual(online_map["planning_horizon"], ("integer", 3))
        self.assertEqual(online_map["lightweight_raw_cost_currency_enabled"], ("bool", False))
        self.assertEqual(explorer_map["dp_planning_horizon"], ("integer", 8))

        bad_online_4_8 = dict(online_map)
        bad_online_4_8["planning_horizon"] = ("integer", 8)
        self.assertEqual(
            next(x for x in compare_parameters(online_items, bad_online_4_8)
                 if x["name"] == "planning_horizon")["status"],
            "FAIL",
        )
        self.assertEqual(
            next(x for x in compare_parameters(online_items, bad_online_4_8)
                 if x["name"] == "planning_horizon")["reason"],
            "TYPE_OR_VALUE_MISMATCH",
        )

        baseline_item = next(
            item for item in explorer_items if item.name == "tag_ch2_baseline_fallback_enabled"
        )
        self.assertEqual((baseline_item.ros_type, baseline_item.value), ("bool", False))
        actual = self.actual(explorer_items)
        self.assertTrue(all(x["status"] == "PASS" for x in compare_parameters(explorer_items, actual)))

        bad_true = dict(actual)
        bad_true["tag_ch2_baseline_fallback_enabled"] = ("bool", True)
        self.assertEqual(
            next(x for x in compare_parameters(explorer_items, bad_true)
                 if x["name"] == "tag_ch2_baseline_fallback_enabled")["reason"],
            "TYPE_OR_VALUE_MISMATCH",
        )
        bad_type = dict(actual)
        bad_type["tag_ch2_baseline_fallback_enabled"] = ("string", "false")
        self.assertEqual(
            next(x for x in compare_parameters(explorer_items, bad_type)
                 if x["name"] == "tag_ch2_baseline_fallback_enabled")["reason"],
            "TYPE_OR_VALUE_MISMATCH",
        )
        bad_int = dict(actual)
        bad_int["tag_ch2_baseline_fallback_enabled"] = ("integer", 0)
        self.assertEqual(
            next(x for x in compare_parameters(explorer_items, bad_int)
                 if x["name"] == "tag_ch2_baseline_fallback_enabled")["reason"],
            "TYPE_OR_VALUE_MISMATCH",
        )

        yaml_src = ROOT / "scripts/e2/config/tag_ch2_online_explorer_full_plancost_da_direction.yaml"
        doc = yaml.safe_load(yaml_src.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            tmp_cfg = pathlib.Path(directory) / "e2_4_8.json"
            cfg_payload = json.loads((ROOT / "scripts/e2/e2_pilot_configuration.json").read_text())
            cfg_payload["algorithms"]["FULL_PLANCOST_DA_DIRECTION_V1"]["planning_horizon"] = 8
            tmp_cfg.write_text(json.dumps(cfg_payload), encoding="utf-8")
            with self.assertRaisesRegex(
                ValueError, "E2_ALGORITHM_CONTRACT_MISMATCH:FULL_PLANCOST_DA_DIRECTION_V1:planning_horizon"
            ):
                expected_parameters(
                    "FULL_PLANCOST_DA_DIRECTION_V1", yaml_src, tmp_cfg, "a" * 40, "R1", "/tmp/R1")

            tmp_yaml = pathlib.Path(directory) / "full.yaml"
            doc_true = json.loads(json.dumps(doc))
            doc_true["frontier_explorer"]["ros__parameters"]["tag_ch2_baseline_fallback_enabled"] = True
            tmp_yaml.write_text(yaml.safe_dump(doc_true), encoding="utf-8")
            with self.assertRaisesRegex(
                ValueError, "EXPLORER_YAML_MODE_CONTRACT_MISMATCH:FULL_PLANCOST_DA_DIRECTION_V1:tag_ch2_baseline_fallback_enabled"
            ):
                expected_parameters(
                    "FULL_PLANCOST_DA_DIRECTION_V1", tmp_yaml,
                    ROOT / "scripts/e2/e2_pilot_configuration.json", "a" * 40, "R1", "/tmp/R1")

            doc_missing = json.loads(json.dumps(doc))
            del doc_missing["frontier_explorer"]["ros__parameters"]["tag_ch2_baseline_fallback_enabled"]
            tmp_yaml.write_text(yaml.safe_dump(doc_missing), encoding="utf-8")
            with self.assertRaisesRegex(
                ValueError, "EXPLORER_YAML_MODE_CONTRACT_MISMATCH:FULL_PLANCOST_DA_DIRECTION_V1:tag_ch2_baseline_fallback_enabled"
            ):
                expected_parameters(
                    "FULL_PLANCOST_DA_DIRECTION_V1", tmp_yaml,
                    ROOT / "scripts/e2/e2_pilot_configuration.json", "a" * 40, "R1", "/tmp/R1")


if __name__ == "__main__":
    unittest.main()
