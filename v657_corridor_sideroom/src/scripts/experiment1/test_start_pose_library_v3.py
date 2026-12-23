import json
import tempfile
import unittest
from pathlib import Path

from experiment1_capture_chain import load_config
from s1_staged_capture import validate_s1_config
from start_pose_library_v3 import build, experiment3_selection


ROOT = Path(__file__).resolve().parents[2]
V2 = ROOT / "TAG_CH2_CORRIDOR_S1_ENDGAME_AND_DATA_ADMISSION_20261214/TAG_CH2_EXPERIMENT_START_POSES_V2.json"
CONFIG = ROOT / "scripts/experiment1/config/experiment1_s1_staged_capture_v3.json"


class StartPoseLibraryV3(unittest.TestCase):
    def test_v3_separates_original_s1_from_replacement_and_uses_runtime_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            library = build(V2, output)
            bookstore = {row["start_id"]: row for row in library["scenes"]["bookstore"]["candidates"]}
            self.assertEqual(bookstore["BOOKSTORE_S1"]["formal_experiment_eligibility"],
                             "SUSPENDED_PENDING_VALIDATION")
            self.assertEqual(bookstore["BOOKSTORE_S1"]["runtime_readiness_status"], "FAIL")
            self.assertEqual(bookstore["BOOKSTORE_S1"]["local_component_id"], 1)
            self.assertEqual(bookstore["BOOKSTORE_S1"]["same_primary_component"], False)
            self.assertEqual(bookstore["BOOKSTORE_S1_R1"]["derived_from"], "BOOKSTORE_S1_HISTORICAL_76002")
            self.assertEqual(bookstore["BOOKSTORE_S1_R1"]["formal_experiment_eligibility"],
                             "PENDING_RUNTIME_VALIDATION")
            aliases = [item["start_id"] for item in library["historical_records"]]
            self.assertIn("BOOKSTORE_S1_HISTORICAL_76002", aliases)

    def test_runtime_result_promotes_only_matching_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            runtime = output / "runtime.json"
            runtime.write_text(json.dumps({
                "scene": "bookstore", "start_id": "BOOKSTORE_S1_R1", "run_id": 96101,
                "episode_id": "TAG_CH2_BOOKSTORE_S1_R1_C1_96101",
                "runtime_readiness_status": "PASS", "explorer_dispatch_status": "PASS",
                "full_exploration_status": "PASS", "evidence_root": "/home/robot/example",
            }) + "\n")
            library = build(V2, output, runtime)
            row = next(item for item in library["scenes"]["bookstore"]["candidates"]
                       if item["start_id"] == "BOOKSTORE_S1_R1")
            self.assertEqual(row["formal_experiment_eligibility"], "FORMAL_ELIGIBLE")
            selection = experiment3_selection(library)
            selected = {item["start_id"] for item in selection["scenes"]["bookstore"]["selected"]}
            self.assertIn("BOOKSTORE_S1_R1", selected)
            self.assertNotIn("BOOKSTORE_S1", selected)
            self.assertFalse(selection["original_bookstore_s1_selected"])

    def test_v3_production_config_rejects_original_pose_identity(self):
        config = load_config(CONFIG)
        validate_s1_config(config)
        self.assertEqual(config["scenes"]["bookstore"]["start_id"], "BOOKSTORE_S1_R1")
        self.assertNotEqual(config["scenes"]["bookstore"]["start_id"], "BOOKSTORE_S1")
        self.assertEqual(config["configuration_version"], "V3")
        self.assertEqual(config["runtime_parameter_contract"]["frontier_explorer"]["tag_ch2_max_navigate_submissions"], 30)


if __name__ == "__main__":
    unittest.main()
