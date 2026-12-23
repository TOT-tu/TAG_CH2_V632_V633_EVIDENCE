#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from analyze_e1_runtime import analyze


class RuntimeAnalysisTests(unittest.TestCase):
    @staticmethod
    def write_decision(root: Path, *, terminal_uuid: str = "abcd",
                       before: float = 1.0, after: float = 2.0) -> None:
        root.joinpath("frontier_explorer.log").write_text(
            "TAG_CH2 DECISION_ACCEPTED session=s batch=2 decision=3 opportunity=4 "
            "attempt=1 sequence_index=0 source_index=8 dispatch_id=9\n"
            "TAG_CH2 dispatch_id=9 NavigateToPose goal accepted goal_uuid=abcd\n"
            f"TAG_CH2 dispatch_id=9 NavigateToPose terminal_status=4 goal_uuid={terminal_uuid}\n")
        root.joinpath("decision_3.json").write_text(json.dumps({
            "session_id": "s", "batch_id": 2, "decision_id": 3,
            "status": 1, "reason": "DONE:FINAL", "selected_source_index": 8,
            "query_cleanup_confirmed": True,
        }))
        root.joinpath("decision_3_traces.json").write_text(json.dumps({
            "query_trace": [{"submitted": True, "original_b3_status": "SUCCESS",
                              "admission_kind": "B3_CURRENT", "admission_accepted": True},
                            {"submitted": False, "original_b3_status": "NOT_RUN",
                              "admission_kind": "NO_RESULT", "admission_accepted": False,
                              "stop_or_failure_reason": "currency is not CURRENT"}],
            "cost_update_trace": [{"cost_before": before, "cost_after": after}],
            "final_adopted_dp_matrix_kind": "WORKING",
            "final_adopted_dp_matrix_revision": 1,
            "final_adopted_dp_matrix_digest": "digest",
        }))

    def test_strict_refined_closure_requires_matching_uuid_and_real_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root)
            summary = analyze(root)
            decision = summary["decisions"][0]
            self.assertTrue(decision["strict_navigation_closure"])
            self.assertTrue(decision["refined_navigation_closure"])
            self.assertEqual(decision["planner_pre_submit_rejection_count"], 1)
            self.assertEqual(decision["trusted_planning_result_count"], 1)
            self.assertEqual(summary["statistics"]["longest_consecutive_strict_successes"], 1)

    def test_mismatched_terminal_uuid_is_not_a_strict_closure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root, terminal_uuid="ffff")
            decision = analyze(root)["decisions"][0]
            self.assertFalse(decision["strict_navigation_closure"])
            self.assertFalse(decision["refined_navigation_closure"])

    def test_unchanged_cost_is_not_a_refined_closure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root, before=1.0, after=1.0)
            decision = analyze(root)["decisions"][0]
            self.assertTrue(decision["strict_navigation_closure"])
            self.assertFalse(decision["refined_navigation_closure"])

    def test_decision_identity_mismatch_is_not_a_strict_closure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root)
            decision_file = root / "decision_3.json"
            payload = json.loads(decision_file.read_text())
            payload["batch_id"] = 99
            decision_file.write_text(json.dumps(payload))
            decision = analyze(root)["decisions"][0]
            self.assertFalse(decision["strict_navigation_closure"])

    def test_revoked_update_is_not_a_refined_closure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root)
            trace = json.loads((root / "decision_3_traces.json").read_text())
            trace["revocation_trace"] = [{"status": "REVOKED", "revoked": True}]
            (root / "decision_3_traces.json").write_text(json.dumps(trace))
            decision = analyze(root)["decisions"][0]
            self.assertTrue(decision["strict_navigation_closure"])
            self.assertFalse(decision["refined_navigation_closure"])

    def test_final_freeze_mismatch_is_not_a_refined_closure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root)
            trace = json.loads((root / "decision_3_traces.json").read_text())
            trace["query_trace"][0]["freeze_id"] = 1
            trace["final_freeze_id"] = 99
            (root / "decision_3_traces.json").write_text(json.dumps(trace))
            decision = analyze(root)["decisions"][0]
            self.assertTrue(decision["strict_navigation_closure"])
            self.assertFalse(decision["refined_navigation_closure"])

    def test_recovery_exhaustion_events_are_exact_and_not_broad_recovery_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_RECOVERY_EXHAUSTED:INPUT_REFRESH_COUNT_LIMIT\n"
                "ordinary RECOVERY diagnostic\n")
            summary = analyze(root)
            self.assertTrue(summary["statistics"]["recovery_exhausted_observed"])
            self.assertFalse(summary["statistics"]["redecision_exhausted_observed"])
            self.assertEqual(
                summary["episode_completion"]["termination_reason"],
                "EXPLORATION_RECOVERY_EXHAUSTED")

    def test_parenthesized_recovery_exhaustion_marker_is_observed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "warn (EXPLORATION_RECOVERY_EXHAUSTED:NONREFRESH_FAILURE_LIMIT)\n")
            summary = analyze(root)
            self.assertTrue(summary["statistics"]["recovery_exhausted_observed"])

    def test_recovery_marker_with_negative_prefix_is_not_observed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "NOT_EXPLORATION_RECOVERY_EXHAUSTED:diagnostic\n")
            summary = analyze(root)
            self.assertFalse(summary["statistics"]["recovery_exhausted_observed"])

    def test_legacy_redecision_exhaustion_remains_compatible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "REDECISION_EXHAUSTED\nordinary RECOVERY diagnostic\n")
            summary = analyze(root)
            self.assertFalse(summary["statistics"]["recovery_exhausted_observed"])
            self.assertTrue(summary["statistics"]["redecision_exhausted_observed"])
            self.assertEqual(
                summary["episode_completion"]["termination_reason"],
                "REDECISION_EXHAUSTED")

    def test_monitor_writes_failed_terminal_trigger_for_recovery_exhaustion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_RECOVERY_EXHAUSTED:INPUT_REFRESH_WALL_TIME_LIMIT\n")
            output = root / "closure.json"
            command = [sys.executable, str(Path(__file__).with_name("monitor_e1_runtime.py")),
                       "--evidence-root", str(root), "--duration-s", "0.01",
                       "--pid", str(os.getpid()), "--output", str(output), "--run-id", "run-1"]
            result = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            trigger = json.loads((root / "runtime_stop_trigger.json").read_text())
            self.assertEqual(trigger["reason"], "EXPLORATION_RECOVERY_EXHAUSTED")
            self.assertFalse(trigger["episode_complete"])

    def test_structured_stop_event_requires_current_session_and_preserves_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root)
            with root.joinpath("frontier_explorer.log").open("a") as stream:
                stream.write(
                    "EXPLORATION_SESSION_STOP_REQUESTED "
                    "event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                    "reason=\"EXPLORATION_RECOVERY_EXHAUSTED:INPUT_REFRESH_COUNT_LIMIT\" "
                    "reason_category=RECOVERY_BUDGET_EXHAUSTED run_id=\"run-1\" session_id=\"s\" "
                    "monotonic_timestamp_ns=12345 source_component=frontier_explorer_core "
                    "source_function=FrontierExplorerCore::stop_exploration_session "
                    "navigation_opportunity_id=4 decision_id=9 candidate_batch_id=13 "
                    "input_refresh_failure_count=6 nonrefresh_failure_count=0\n")
            summary = analyze(root, expected_run_id="run-1")
            self.assertTrue(summary["statistics"]["explorer_stop_event_observed"])
            self.assertEqual(
                summary["episode_completion"]["explorer_stop_reason"],
                "EXPLORATION_RECOVERY_EXHAUSTED:INPUT_REFRESH_COUNT_LIMIT")
            self.assertEqual(summary["episode_completion"]["explorer_stop_confidence"], "STRUCTURED_EVENT")

    def test_stop_identity_is_independent_of_decision_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"USER_STOP\" reason_category=USER_OR_CONTROL_STOP "
                "run_id=\"run-before-first-goal\" session_id=\"NOT_APPLICABLE\" "
                "monotonic_timestamp_ns=12345 source_component=frontier_explorer_core "
                "source_function=FrontierExplorerCore::stop_exploration_session\n")
            summary = analyze(root, expected_run_id="run-before-first-goal")
            self.assertTrue(summary["statistics"]["explorer_stop_event_observed"])
            self.assertTrue(summary["episode_completion"]["run_identity_verified"])

    def test_wrong_run_id_and_missing_identity_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"USER_STOP\" reason_category=USER_OR_CONTROL_STOP "
                "run_id=\"other-run\" session_id=\"NOT_APPLICABLE\" "
                "monotonic_timestamp_ns=12345 source_component=frontier_explorer_core "
                "source_function=FrontierExplorerCore::stop_exploration_session\n")
            self.assertFalse(analyze(root, expected_run_id="expected-run")["statistics"]["explorer_stop_event_observed"])
            self.assertFalse(analyze(root)["statistics"]["explorer_stop_event_observed"])

    def test_primary_failure_is_preserved_when_cleanup_stop_is_appended(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"EXPLORATION_RECOVERY_EXHAUSTED:INPUT_REFRESH_COUNT_LIMIT\" "
                "reason_category=RECOVERY_BUDGET_EXHAUSTED run_id=\"run-1\" session_id=\"NOT_APPLICABLE\" "
                "monotonic_timestamp_ns=100 source_component=frontier_explorer_core "
                "source_function=FrontierExplorerCore::stop_exploration_session\n"
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"Stopping exploration\" reason_category=USER_OR_CONTROL_STOP "
                "run_id=\"run-1\" session_id=\"NOT_APPLICABLE\" monotonic_timestamp_ns=200 "
                "source_component=frontier_explorer_core "
                "source_function=FrontierExplorerCore::stop_exploration_session\n")
            summary = analyze(root, expected_run_id="run-1")
            self.assertEqual(summary["statistics"]["explorer_stop_category"], "RECOVERY_BUDGET_EXHAUSTED")
            self.assertEqual(summary["statistics"]["explorer_stop_timestamp"], 100)
            self.assertEqual(summary["episode_completion"]["latest_explorer_stop_event"]["monotonic_timestamp_ns"], 200)
            self.assertTrue(summary["statistics"]["recovery_exhausted_observed"])

    def test_candidate_session_is_unverified_without_decision_but_run_is_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"Stopping exploration\" reason_category=USER_OR_CONTROL_STOP "
                "run_id=\"run-before-goal\" session_id=\"candidate-session\" "
                "monotonic_timestamp_ns=100 source_component=frontier_explorer_core "
                "source_function=FrontierExplorerCore::stop_exploration_session\n")
            summary = analyze(root, expected_run_id="run-before-goal")
            self.assertTrue(summary["episode_completion"]["run_identity_verified"])
            self.assertEqual(summary["episode_completion"]["candidate_session_status"], "UNVERIFIED")

    def test_old_episode_event_does_not_pollute_current_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"EXPLORATION_RECOVERY_EXHAUSTED:OLD\" reason_category=RECOVERY_BUDGET_EXHAUSTED "
                "run_id=\"old-run\" session_id=\"NOT_APPLICABLE\" monotonic_timestamp_ns=10 "
                "source_component=frontier_explorer_core source_function=FrontierExplorerCore::stop_exploration_session\n"
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"Stopping exploration\" reason_category=USER_OR_CONTROL_STOP "
                "run_id=\"current-run\" session_id=\"NOT_APPLICABLE\" monotonic_timestamp_ns=20 "
                "source_component=frontier_explorer_core source_function=FrontierExplorerCore::stop_exploration_session\n")
            summary = analyze(root, expected_run_id="current-run")
            self.assertFalse(summary["statistics"]["recovery_exhausted_observed"])
            self.assertEqual(summary["statistics"]["explorer_stop_category"], "USER_OR_CONTROL_STOP")

    def test_structured_stop_event_with_wrong_session_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"EXPLORATION_RECOVERY_EXHAUSTED:INPUT_REFRESH_COUNT_LIMIT\" "
                "reason_category=RECOVERY_BUDGET_EXHAUSTED run_id=\"run-1\" session_id=\"wrong\" "
                "monotonic_timestamp_ns=12345 source_component=frontier_explorer_core "
                "source_function=FrontierExplorerCore::stop_exploration_session\n")
            summary = analyze(root)
            self.assertFalse(summary["statistics"]["explorer_stop_event_observed"])
            self.assertFalse(summary["statistics"]["recovery_exhausted_observed"])

    def test_structured_stop_event_malformed_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"EXPLORATION_RECOVERY_EXHAUSTED:INPUT_REFRESH_COUNT_LIMIT\" "
                "reason_category=RECOVERY_BUDGET_EXHAUSTED run_id=\"run-1\" session_id=\"NOT_AVAILABLE\" "
                "monotonic_timestamp_ns=12345 source_component=other_component "
                "source_function=FrontierExplorerCore::stop_exploration_session\n")
            summary = analyze(root)
            self.assertFalse(summary["statistics"]["explorer_stop_event_observed"])

    def test_monitor_ends_on_structured_stop_event_and_records_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("frontier_explorer.log").write_text(
                "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
                "reason=\"EXPLORATION_RECOVERY_EXHAUSTED:INPUT_REFRESH_COUNT_LIMIT\" "
                "reason_category=RECOVERY_BUDGET_EXHAUSTED run_id=\"run-1\" session_id=\"NOT_APPLICABLE\" "
                "monotonic_timestamp_ns=12345 source_component=frontier_explorer_core "
                "source_function=FrontierExplorerCore::stop_exploration_session\n")
            output = root / "closure.json"
            command = [sys.executable, str(Path(__file__).with_name("monitor_e1_runtime.py")),
                       "--evidence-root", str(root), "--duration-s", "10",
                       "--pid", str(os.getpid()), "--output", str(output), "--run-id", "run-1"]
            result = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            trigger = json.loads((root / "runtime_stop_trigger.json").read_text())
            self.assertEqual(trigger["reason"], "EXPLORATION_RECOVERY_EXHAUSTED")
            self.assertTrue(trigger["explorer_stop_event_observed"])
            self.assertEqual(trigger["explorer_stop_confidence"], "STRUCTURED_EVENT")

    def test_malformed_trace_degrades_evidence_without_losing_navigation_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root)
            (root / "decision_3_traces.json").write_text(
                '{"query_trace":[{"submitted":true}')
            summary = analyze(root)
            self.assertEqual(summary["evidence_quality"]["state"], "EVIDENCE_DEGRADED")
            self.assertEqual(summary["statistics"]["navigate_submission_count"], 1)
            self.assertEqual(summary["statistics"]["formal_decision_request_count"], 1)
            self.assertEqual(summary["decisions"][0]["trace_status"], "MALFORMED_JSON")
            self.assertEqual(summary["decisions"][0]["planner_submitted_count"], 0)

    def test_monitor_records_corrupt_trace_once_and_does_not_stop_healthy_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_decision(root)
            (root / "decision_3_traces.json").write_text('{"query_trace":')
            output = root / "closure.json"
            command = [sys.executable, str(Path(__file__).with_name("monitor_e1_runtime.py")),
                       "--evidence-root", str(root), "--duration-s", "0.05",
                       "--pid", str(os.getpid()), "--output", str(output), "--run-id", "run-1"]
            result = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            trigger = json.loads((root / "runtime_stop_trigger.json").read_text())
            self.assertEqual(trigger["reason"], "TIME_LIMIT_REACHED")
            self.assertEqual(trigger["evidence_state"], "EVIDENCE_DEGRADED")
            self.assertEqual(trigger["unique_evidence_error_count"], 1)


if __name__ == "__main__":
    unittest.main()
