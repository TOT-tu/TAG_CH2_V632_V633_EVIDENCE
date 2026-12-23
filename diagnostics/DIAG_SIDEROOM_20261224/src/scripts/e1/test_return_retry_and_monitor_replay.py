#!/usr/bin/env python3
"""Unit and staged-replay tests for return-to-start retry tracking in E1/E2."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/e1"))
sys.path.insert(0, str(ROOT / "scripts/e2"))

from analyze_e1_runtime import analyze
from finalize_episode_metrics import finalize_episode
from monitor_e1_runtime import run_monitor
from oracle_evidence import observation, verify

REAL_86402_EPISODE = Path(
    "/home/robot/TAG_CH2_V6_4_DELIVERY_AND_S0_PILOT_20261217/pilot_86402/episode"
)
RUN_86402_ID = "CH2_FORMAL_FULL_PLANCOST_DA_DIRECTION_V1_S0_86402"
UUID_11 = "73ef7ce3faf39293cab71b1b2dede118"
UUID_12 = "7593476090feb79d2a8916ae5c2dca00"


def _boundary_line(
    episode_id: str,
    seq: int,
    event: str,
    sim_time_ns: int,
    *,
    dispatch_id=None,
    goal_uuid=None,
    terminal_status=None,
) -> str:
    payload = {
        "schema": "tag_ch2_episode_boundary_event_v1",
        "episode_id": episode_id,
        "event_seq": seq,
        "event": event,
        "clock_domain": "ROS_SIM_TIME",
        "sim_time_ns": sim_time_ns,
        "dispatch_id": dispatch_id,
        "goal_uuid": goal_uuid,
        "terminal_status": terminal_status,
    }
    return f"Published episode boundary event: {json.dumps(payload, separators=(',', ':'))}\n"


def _cold_idle_line(run_id: str) -> str:
    return (
        'CONTROL_STATE {"state":"idle","state_code":0,"reason":"constructor"}\n'
        "EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED "
        'reason="Frontier exploration initialized in cold idle mode" '
        f'reason_category=INITIALIZATION run_id="{run_id}" '
        'session_id="sess-1" monotonic_timestamp_ns=1000 '
        "source_component=frontier_explorer_core "
        "source_function=FrontierExplorerCore::stop_exploration_session\n"
        'CONTROL_STATE {"state":"running","state_code":1,"reason":"start"}\n'
    )


class ReturnRetryAnalyzerTests(unittest.TestCase):
    def test_v616_matrix_refused_before_monitor_ceiling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-1")
                + 'EXPLORATION_SESSION_STOP_REQUESTED event_name=EXPLORATION_SESSION_STOP_REQUESTED '
                'reason="PLANNER_RESOURCE_EXHAUSTED" reason_category=GLOBAL_BUDGET_EXHAUSTED '
                'run_id="ep-1" session_id="sess-1" monotonic_timestamp_ns=9000000000 source_component=frontier_explorer_core '
                'source_function=FrontierExplorerCore::stop_exploration_session\n')
            trigger = run_monitor(
                evidence_root=root, duration_s=5.0, pid=999999, output=root / "summary.json",
                run_id="ep-1", mode="EXPERIMENT_MODE", max_planner_submissions=450,
                sleep_fn=lambda _: self.fail("monitor ignored typed stop"),
                process_alive_fn=lambda _: True)
            self.assertEqual(trigger["reason"], "GLOBAL_BUDGET")
            self.assertEqual(trigger["explorer_stop_reason"], "PLANNER_RESOURCE_EXHAUSTED")
            self.assertTrue(trigger["explorer_stop_event_observed"])
            self.assertFalse(trigger["episode_complete"])

    def test_first_attempt_success_preserves_legacy_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            u = "a" * 32
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-1")
                + "No more frontiers found\n"
                + "Exploration finished, returning to start pose: (0.00, 0.00)\n"
                + f"TAG_CH2 dispatch_id=7 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Return-to-start goal accepted\n"
                + _boundary_line("ep-1", 3, "RETURN_SUCCEEDED", 50_000_000_000,
                                 dispatch_id=7, goal_uuid=u, terminal_status=4)
                + "Returned to start pose\n"
                + f"TAG_CH2 dispatch_id=7 NavigateToPose terminal_status=4 goal_uuid={u}\n"
            )
            ec = analyze(root, expected_run_id="ep-1")["episode_completion"]
            self.assertTrue(ec["episode_complete"])
            self.assertTrue(ec["return_success"])
            self.assertEqual(ec["return_goal_dispatch_id"], 7)
            self.assertEqual(ec["return_goal_uuid"], u)
            self.assertEqual(ec["return_attempt_count"], 1)
            self.assertEqual(ec["failed_return_attempt_count"], 0)
            self.assertIsNone(ec["explorer_stop_reason"])
            self.assertEqual(ec["initialization_stop_event_count"], 1)

    def test_consecutive_failures_and_canceled_remain_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            u1, u2 = "1" * 32, "2" * 32
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-fail")
                + "No more frontiers found\n"
                + "Exploration finished, returning to start pose\n"
                + f"dispatch_id=11 NavigateToPose goal accepted goal_uuid={u1}\n"
                + "Return-to-start goal accepted\n"
                + f"dispatch_id=11 NavigateToPose terminal_status=6 goal_uuid={u1}\n"
                + "Exploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u2}\n"
                + "Return-to-start goal accepted\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=5 goal_uuid={u2}\n"
            )
            ec = analyze(root, expected_run_id="ep-fail")["episode_completion"]
            self.assertFalse(ec["episode_complete"])
            self.assertFalse(ec["return_success"])
            self.assertEqual(ec["termination_confidence"], "NOT_CONFIRMED")
            self.assertEqual(ec["return_attempt_count"], 2)
            self.assertEqual(ec["failed_return_attempt_count"], 2)
            self.assertEqual(ec["return_attempts"][0]["outcome"], "ABORTED")
            self.assertEqual(ec["return_attempts"][1]["outcome"], "CANCELED")

    def test_only_ordinary_frontier_navigation_succeeded_is_not_return(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            u = "c" * 32
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-ord")
                + "TAG_CH2 DECISION_ACCEPTED session=sess-1 batch=1 decision=1 opportunity=1 attempt=1 sequence_index=0 source_index=0 dispatch_id=1\n"
                + f"TAG_CH2 dispatch_id=1 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Frontier goal accepted\n"
                + f"TAG_CH2 dispatch_id=1 NavigateToPose terminal_status=4 goal_uuid={u}\n"
            )
            ec = analyze(root, expected_run_id="ep-ord")["episode_completion"]
            self.assertFalse(ec["episode_complete"])
            self.assertFalse(ec["return_success"])
            self.assertEqual(ec["return_attempt_count"], 0)
            self.assertIsNone(ec["return_goal_dispatch_id"])

    def test_foreign_episode_boundary_does_not_confirm_return(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            u = "d" * 32
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-current")
                + _boundary_line("ep-OTHER", 2, "OURS_SATISFICING_STOP", 40_000_000_000)
                + "Exploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Return-to-start goal accepted\n"
                + _boundary_line("ep-OTHER", 3, "RETURN_SUCCEEDED", 50_000_000_000,
                                 dispatch_id=12, goal_uuid=u, terminal_status=4)
                + "Returned to start pose\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={u}\n"
            )
            ec = analyze(root, expected_run_id="ep-current")["episode_completion"]
            self.assertFalse(ec["exploration_phase_complete"])
            self.assertFalse(ec["episode_complete"])

    def test_uuid_mismatch_and_dispatch_mismatch_and_missing_terminal_reject(self):
        u1, u2 = "a" * 32, "b" * 32
        # 1) Terminal UUID mismatch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-uuid")
                + "No more frontiers found\nExploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u1}\n"
                + "Return-to-start goal accepted\nReturned to start pose\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={u2}\n"
            )
            ec = analyze(root, expected_run_id="ep-uuid")["episode_completion"]
            self.assertTrue(ec["return_identity_conflict"])
            self.assertFalse(ec["return_success"])
            self.assertFalse(ec["episode_complete"])

        # 2) Boundary dispatch_id mismatch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-disp")
                + "No more frontiers found\nExploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u1}\n"
                + "Return-to-start goal accepted\n"
                + _boundary_line("ep-disp", 3, "RETURN_SUCCEEDED", 50_000_000_000,
                                 dispatch_id=99, goal_uuid=u1, terminal_status=4)
                + "Returned to start pose\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={u1}\n"
            )
            ec = analyze(root, expected_run_id="ep-disp")["episode_completion"]
            self.assertTrue(ec["return_identity_conflict"])
            self.assertFalse(ec["return_success"])
            self.assertFalse(ec["episode_complete"])

        # 3) Missing terminal_status=4
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-noterm")
                + "No more frontiers found\nExploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u1}\n"
                + "Return-to-start goal accepted\n"
                + _boundary_line("ep-noterm", 3, "RETURN_SUCCEEDED", 50_000_000_000,
                                 dispatch_id=12, goal_uuid=u1, terminal_status=4)
                + "Returned to start pose\n"
            )
            ec = analyze(root, expected_run_id="ep-noterm")["episode_completion"]
            self.assertFalse(ec["return_success"])
            self.assertFalse(ec["episode_complete"])

    def test_duplicate_conflicting_return_events_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            u1, u2 = "e" * 32, "f" * 32
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-dup")
                + "No more frontiers found\nExploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u1}\n"
                + "Return-to-start goal accepted\n"
                + _boundary_line("ep-dup", 3, "RETURN_SUCCEEDED", 50_000_000_000,
                                 dispatch_id=12, goal_uuid=u1, terminal_status=4)
                + _boundary_line("ep-dup", 4, "RETURN_SUCCEEDED", 51_000_000_000,
                                 dispatch_id=12, goal_uuid=u2, terminal_status=4)
                + "Returned to start pose\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={u1}\n"
            )
            ec = analyze(root, expected_run_id="ep-dup")["episode_completion"]
            self.assertTrue(ec["return_identity_conflict"])
            self.assertFalse(ec["return_success"])
            self.assertFalse(ec["episode_complete"])

    def test_unrelated_interleaved_logs_tolerated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            u = "9" * 32
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-inter")
                + "No more frontiers found\n"
                + "[INFO] unrelated costmap update 1\n"
                + "Exploration finished, returning to start pose\n"
                + "[INFO] unrelated planner status\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u}\n"
                + "[INFO] unrelated tf message\n"
                + "Return-to-start goal accepted\n"
                + "[INFO] robot moving back\n"
                + _boundary_line("ep-inter", 3, "RETURN_SUCCEEDED", 80_000_000_000,
                                 dispatch_id=12, goal_uuid=u, terminal_status=4)
                + "[INFO] unrelated feedback\n"
                + "Returned to start pose\n"
                + "[INFO] final nav log\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={u}\n"
            )
            ec = analyze(root, expected_run_id="ep-inter")["episode_completion"]
            self.assertTrue(ec["episode_complete"])
            self.assertTrue(ec["return_success"])
            self.assertEqual(ec["return_goal_dispatch_id"], 12)
            self.assertEqual(ec["return_goal_uuid"], u)

    def test_monitor_timeout_and_pid_exit_with_simulated_clock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            u = "8" * 32
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-timeout")
                + "No more frontiers found\nExploration finished, returning to start pose\n"
                + f"dispatch_id=11 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Return-to-start goal accepted\n"
                + f"dispatch_id=11 NavigateToPose terminal_status=6 goal_uuid={u}\n"
            )
            now = [0.0]

            def fake_sleep(dt: float) -> None:
                now[0] += dt

            trigger = run_monitor(
                evidence_root=root,
                duration_s=5.0,
                pid=999999,
                output=root / "summary.json",
                run_id="ep-timeout",
                mode="EXPERIMENT_MODE",
                poll_interval_s=1.0,
                monotonic_fn=lambda: now[0],
                monotonic_ns_fn=lambda: int(now[0] * 1e9),
                sleep_fn=fake_sleep,
                process_alive_fn=lambda _p: True,
            )
            self.assertEqual(trigger["reason"], "TIME_LIMIT_REACHED")
            self.assertFalse(trigger["episode_complete"])
            self.assertIsNone(trigger["explorer_stop_reason"])

            # PID exit case
            trigger_exit = run_monitor(
                evidence_root=root,
                duration_s=5.0,
                pid=999999,
                output=root / "summary.json",
                run_id="ep-timeout",
                mode="EXPERIMENT_MODE",
                poll_interval_s=1.0,
                monotonic_fn=lambda: 0.0,
                monotonic_ns_fn=lambda: 0,
                sleep_fn=lambda _dt: None,
                process_alive_fn=lambda _p: False,
            )
            self.assertEqual(trigger_exit["reason"], "EXPLORER_PROCESS_EXITED")
            self.assertFalse(trigger_exit["episode_complete"])
            self.assertIsNone(trigger_exit["explorer_stop_reason"])

    @unittest.skipUnless(REAL_86402_EPISODE.is_dir(), "Real Run 86402 read-only evidence not present")
    def test_staged_temporal_replay_of_real_run_86402(self):
        raw_lines = (REAL_86402_EPISODE / "frontier_explorer.log").read_text(errors="replace").splitlines(True)

        idx_11_term = next(i for i, ln in enumerate(raw_lines) if f"dispatch_id=11 NavigateToPose terminal_status=6 goal_uuid={UUID_11}" in ln)
        idx_12_acc = next(i for i, ln in enumerate(raw_lines) if "Return-to-start goal accepted" in ln and i > idx_11_term)
        idx_12_term = next(i for i, ln in enumerate(raw_lines) if f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={UUID_12}" in ln)

        with tempfile.TemporaryDirectory(prefix="tag_ch2_86402_staged_replay_") as tmp:
            ep = Path(tmp) / "episode"
            ep.mkdir()
            # Copy read-only metrics/request/runner/cleanup files into isolated temp dir
            for name in ("episode_request.json", "runner_invocation_status.json", "process_cleanup_summary.txt"):
                shutil.copy2(REAL_86402_EPISODE / name, ep / name)
            shutil.copytree(REAL_86402_EPISODE / "metrics", ep / "metrics")
            log_path = ep / "frontier_explorer.log"

            # The historical runner predates the two Oracle observations. Replay
            # the captured idle input twice in a temporary fixture only.
            for path in REAL_86402_EPISODE.glob("decision_[0-9]*.json"):
                shutil.copy2(path, ep / path.name)
            for name in ("prestart_start_gate_audit.json", "oracle_cleanup_status.json"):
                shutil.copy2(REAL_86402_EPISODE / name, ep / name)
            before = observation(ep)

            # Stage 1: dispatch 11 aborted -> incomplete
            log_path.write_text("".join(raw_lines[: idx_11_term + 1]))
            ec1 = analyze(ep, expected_run_id=RUN_86402_ID)["episode_completion"]
            self.assertFalse(ec1["episode_complete"])
            self.assertFalse(ec1["return_success"])
            self.assertEqual(ec1["return_attempt_count"], 1)
            self.assertEqual(ec1["failed_return_attempt_count"], 1)
            self.assertEqual(ec1["return_goal_dispatch_id"], 11)

            # Stage 2: dispatch 12 accepted, no terminal yet -> still incomplete
            log_path.write_text("".join(raw_lines[: idx_12_acc + 1]))
            ec2 = analyze(ep, expected_run_id=RUN_86402_ID)["episode_completion"]
            self.assertFalse(ec2["episode_complete"])
            self.assertFalse(ec2["return_success"])
            self.assertEqual(ec2["return_attempt_count"], 2)
            self.assertEqual(ec2["failed_return_attempt_count"], 1)
            self.assertEqual(ec2["return_goal_dispatch_id"], 12)
            self.assertEqual(ec2["return_goal_uuid"], UUID_12)

            # Stage 3: drive production monitor across stages 1 -> 2 -> 3 with simulated clock
            log_path.write_text("".join(raw_lines[: idx_11_term + 1]))
            now = [0.0]
            ticks = [0]

            def staged_sleep(dt: float) -> None:
                now[0] += dt
                ticks[0] += 1
                if ticks[0] == 1:
                    log_path.write_text("".join(raw_lines[: idx_12_acc + 1]))
                elif ticks[0] == 2:
                    log_path.write_text("".join(raw_lines[: idx_12_term + 1]))

            trigger = run_monitor(
                evidence_root=ep,
                duration_s=600.0,
                pid=12345,
                output=ep / "decision_navigation_closure_summary.json",
                run_id=RUN_86402_ID,
                max_decisions=150,
                max_planner_submissions=2400,
                max_navigate_submissions=100,
                mode="EXPERIMENT_MODE",
                poll_interval_s=0.5,
                monotonic_fn=lambda: now[0],
                monotonic_ns_fn=lambda: int(now[0] * 1e9),
                sleep_fn=staged_sleep,
                process_alive_fn=lambda _p: True,
            )
            self.assertEqual(trigger["reason"], "FRONTIER_EXHAUSTED")
            self.assertTrue(trigger["episode_complete"])
            self.assertEqual(trigger["termination_confidence"], "CONFIRMED")
            self.assertLess(now[0], 5.0)  # Stopped immediately, did NOT wait for 600s timeout
            self.assertIsNone(trigger["explorer_stop_reason"])

            legacy = finalize_episode(ep, ep / "legacy_recheck.json")
            self.assertIn("ORACLE_PRE_UNKNOWN", legacy["rejection_reasons"])
            self.assertEqual(legacy["episode_final_admission"], "NOT_GRANTED")
            summary = ep / "process_cleanup_summary.txt"
            fields = dict(line.split("=", 1) for line in summary.read_text().splitlines() if "=" in line)
            reason = verify(ep, RUN_86402_ID, fields["start_request_state"], before)
            self.assertEqual(reason, "OK")
            with summary.open("a") as output:
                print(f"oracle_before={before}\noracle_reason={reason}", file=output)
            # Run production E2 finalize_episode on the isolated offline replay copy
            adm = finalize_episode(ep, ep / "offline_replay_admission.json")
            self.assertEqual(adm["return_identity_crosscheck"]["status"], "PASS")
            self.assertEqual(adm["analyzer_return_dispatch_id"], 12)
            self.assertEqual(adm["analyzer_return_goal_uuid"], UUID_12)
            self.assertEqual(adm["collector_return_dispatch_id"], 12)
            self.assertEqual(adm["collector_return_goal_uuid"], UUID_12)
            self.assertEqual(adm["metric_admission_status"], "PASS")
            self.assertAlmostEqual(adm["raw_metrics"]["explore_time_s"], 65.46, places=6)
            self.assertAlmostEqual(adm["raw_metrics"]["return_time_s"], 17.95, places=6)
            self.assertAlmostEqual(adm["raw_metrics"]["total_time_s"], 83.41, places=6)

            # Verify other E2 admission gates still independently reject when violated
            (ep / "runner_invocation_status.json").write_text(json.dumps({"runner_exit_code": 7}))
            adm_bad_runner = finalize_episode(ep, ep / "offline_replay_bad_runner.json")
            self.assertEqual(adm_bad_runner["return_identity_crosscheck"]["status"], "PASS")
            self.assertEqual(adm_bad_runner["metric_admission_status"], "NOT_ADMITTED")
            self.assertIn("RUNNER_NONZERO_EXIT", adm_bad_runner["rejection_reasons"])

    def _run_86402_single_mutation(self, modified_text: str):
        with tempfile.TemporaryDirectory(prefix="tag_ch2_86402_r1_neg_") as tmp:
            ep = Path(tmp) / "episode"
            ep.mkdir()
            for name in ("episode_request.json", "runner_invocation_status.json", "process_cleanup_summary.txt"):
                shutil.copy2(REAL_86402_EPISODE / name, ep / name)
            shutil.copytree(REAL_86402_EPISODE / "metrics", ep / "metrics")
            (ep / "frontier_explorer.log").write_text(modified_text)

            ec = analyze(ep, expected_run_id=RUN_86402_ID)["episode_completion"]
            now = [0.0]

            def fake_sleep(dt: float) -> None:
                now[0] += dt

            trig = run_monitor(
                evidence_root=ep,
                duration_s=3.0,
                pid=12345,
                output=ep / "decision_navigation_closure_summary.json",
                run_id=RUN_86402_ID,
                max_decisions=150,
                max_planner_submissions=2400,
                max_navigate_submissions=100,
                mode="EXPERIMENT_MODE",
                poll_interval_s=1.0,
                monotonic_fn=lambda: now[0],
                monotonic_ns_fn=lambda: int(now[0] * 1e9),
                sleep_fn=fake_sleep,
                process_alive_fn=lambda _p: True,
            )
            trigger_file = json.loads((ep / "runtime_stop_trigger.json").read_text())
            adm = finalize_episode(ep, ep / "offline_neg_admission.json")
            return ec, trig, trigger_file, adm

    @unittest.skipUnless(REAL_86402_EPISODE.is_dir(), "Real Run 86402 read-only evidence not present")
    def test_r1_four_real_86402_single_mutation_counterexamples(self):
        raw_lines = (REAL_86402_EPISODE / "frontier_explorer.log").read_text(errors="replace").splitlines(True)
        ret_line = next(ln for ln in raw_lines if '"RETURN_SUCCEEDED"' in ln)

        # Counterexample 1: only change RETURN_SUCCEEDED episode_id -> OTHER_EPISODE
        c1_text = "".join(
            ln.replace(RUN_86402_ID, "OTHER_EPISODE") if '"RETURN_SUCCEEDED"' in ln else ln
            for ln in raw_lines
        )
        ec1, trig1, tf1, adm1 = self._run_86402_single_mutation(c1_text)
        self.assertTrue(ec1["exploration_phase_complete"])
        self.assertTrue(ec1["structured_boundary_session"])
        self.assertTrue(ec1["return_identity_conflict"])
        self.assertIn("FOREIGN_RETURN_BOUNDARY_EVENT", ec1["return_conflict_reasons"])
        self.assertFalse(ec1["return_success"])
        self.assertFalse(ec1["episode_complete"])
        self.assertEqual(trig1["reason"], "TIME_LIMIT_REACHED")
        self.assertFalse(tf1["episode_complete"])
        self.assertEqual(adm1["return_identity_crosscheck"]["status"], "RETURN_IDENTITY_MISMATCH")
        self.assertEqual(adm1["metric_admission_status"], "NOT_ADMITTED")

        # Counterexample 2: only delete RETURN_SUCCEEDED line (keep structured start & exhausted)
        c2_text = "".join(ln for ln in raw_lines if '"RETURN_SUCCEEDED"' not in ln)
        ec2, trig2, tf2, adm2 = self._run_86402_single_mutation(c2_text)
        self.assertTrue(ec2["exploration_phase_complete"])
        self.assertTrue(ec2["structured_boundary_session"])
        self.assertIn("MISSING_RETURN_BOUNDARY_EVENT", ec2["return_incomplete_reasons"])
        self.assertFalse(ec2["return_success"])
        self.assertFalse(ec2["episode_complete"])
        self.assertEqual(trig2["reason"], "TIME_LIMIT_REACHED")
        self.assertFalse(tf2["episode_complete"])
        self.assertEqual(adm2["return_identity_crosscheck"]["status"], "RETURN_IDENTITY_MISMATCH")
        self.assertEqual(adm2["metric_admission_status"], "NOT_ADMITTED")

        # Counterexample 3: only move RETURN_SUCCEEDED line to the very top of the log
        c3_text = ret_line + "".join(ln for ln in raw_lines if '"RETURN_SUCCEEDED"' not in ln)
        ec3, trig3, tf3, adm3 = self._run_86402_single_mutation(c3_text)
        self.assertTrue(ec3["exploration_phase_complete"])
        self.assertTrue(ec3["return_identity_conflict"])
        self.assertIn("RETURN_BOUNDARY_BEFORE_ACCEPTED_ATTEMPT:12", ec3["return_conflict_reasons"])
        self.assertFalse(ec3["return_success"])
        self.assertFalse(ec3["episode_complete"])
        self.assertEqual(trig3["reason"], "TIME_LIMIT_REACHED")
        self.assertFalse(tf3["episode_complete"])
        self.assertEqual(adm3["return_identity_crosscheck"]["status"], "RETURN_IDENTITY_MISMATCH")
        self.assertEqual(adm3["metric_admission_status"], "NOT_ADMITTED")

        # Counterexample 4: only delete dispatch_id=11 terminal_status=6 line (keep 12's full evidence)
        c4_text = "".join(ln for ln in raw_lines if "dispatch_id=11 NavigateToPose terminal_status=6" not in ln)
        ec4, trig4, tf4, adm4 = self._run_86402_single_mutation(c4_text)
        self.assertTrue(ec4["exploration_phase_complete"])
        self.assertEqual(ec4["return_attempt_count"], 2)
        self.assertIsNone(ec4["return_attempts"][0]["terminal_status"])
        self.assertFalse(ec4["return_attempts"][0]["attempt_succeeded"])
        self.assertTrue(ec4["return_attempts"][1]["attempt_succeeded"])
        self.assertFalse(ec4["prior_return_attempts_closed"])
        self.assertFalse(ec4["return_chain_complete"])
        self.assertTrue(ec4["return_identity_conflict"])
        self.assertIn("PRIOR_RETURN_ATTEMPT_MISSING_TERMINAL:11", ec4["return_conflict_reasons"])
        self.assertFalse(ec4["return_success"])
        self.assertFalse(ec4["episode_complete"])
        self.assertEqual(trig4["reason"], "TIME_LIMIT_REACHED")
        self.assertFalse(tf4["episode_complete"])
        self.assertEqual(adm4["return_identity_crosscheck"]["status"], "RETURN_IDENTITY_MISMATCH")
        self.assertEqual(adm4["metric_admission_status"], "NOT_ADMITTED")

    @unittest.skipUnless(REAL_86402_EPISODE.is_dir(), "Real Run 86402 read-only evidence not present")
    def test_v65_part_a_three_real_86402_counterexamples(self):
        raw_lines = (REAL_86402_EPISODE / "frontier_explorer.log").read_text(errors="replace").splitlines(True)

        # A1: only change dispatch_id=11 terminal_status=6 -> 2 (non-terminal)
        a1_text = "".join(
            ln.replace("terminal_status=6", "terminal_status=2")
            if "dispatch_id=11 NavigateToPose terminal_status=6" in ln else ln
            for ln in raw_lines
        )
        ec1, trig1, tf1, adm1 = self._run_86402_single_mutation(a1_text)
        self.assertTrue(ec1["exploration_phase_complete"])
        self.assertFalse(ec1["prior_return_attempts_closed"])
        self.assertFalse(ec1["return_chain_complete"])
        self.assertTrue(ec1["return_identity_conflict"])
        self.assertIn("PRIOR_RETURN_ATTEMPT_NONTERMINAL_OR_UNKNOWN_STATUS:11:2", ec1["return_conflict_reasons"])
        self.assertFalse(ec1["return_success"])
        self.assertFalse(ec1["episode_complete"])
        self.assertEqual(trig1["reason"], "TIME_LIMIT_REACHED")
        self.assertFalse(tf1["episode_complete"])
        self.assertEqual(adm1["return_identity_crosscheck"]["status"], "RETURN_IDENTITY_MISMATCH")
        self.assertEqual(adm1["metric_admission_status"], "NOT_ADMITTED")

        # A2: only move dispatch_id=11 terminal_status=6 line to after dispatch_id=12 terminal_status=4
        term11_line = next(ln for ln in raw_lines if "dispatch_id=11 NavigateToPose terminal_status=6" in ln)
        without_t11 = [ln for ln in raw_lines if ln != term11_line]
        idx_t12 = next(i for i, ln in enumerate(without_t11) if "dispatch_id=12 NavigateToPose terminal_status=4" in ln)
        a2_text = "".join(without_t11[: idx_t12 + 1] + [term11_line] + without_t11[idx_t12 + 1 :])
        ec2, trig2, tf2, adm2 = self._run_86402_single_mutation(a2_text)
        self.assertTrue(ec2["exploration_phase_complete"])
        self.assertFalse(ec2["prior_return_attempts_closed"])
        self.assertFalse(ec2["return_chain_complete"])
        self.assertTrue(ec2["return_identity_conflict"])
        self.assertIn("PRIOR_RETURN_ATTEMPT_CLOSED_OUT_OF_ORDER:11_BEFORE_12", ec2["return_conflict_reasons"])
        self.assertFalse(ec2["return_success"])
        self.assertFalse(ec2["episode_complete"])
        self.assertEqual(trig2["reason"], "TIME_LIMIT_REACHED")
        self.assertFalse(tf2["episode_complete"])
        self.assertEqual(adm2["return_identity_crosscheck"]["status"], "RETURN_IDENTITY_MISMATCH")
        self.assertEqual(adm2["metric_admission_status"], "NOT_ADMITTED")

        # A3: only replace dispatch_id=11 UUID with dispatch_id=12 UUID (keeping dispatch_id=11)
        a3_text = "".join(ln.replace(UUID_11, UUID_12) for ln in raw_lines)
        ec3, trig3, tf3, adm3 = self._run_86402_single_mutation(a3_text)
        self.assertTrue(ec3["exploration_phase_complete"])
        self.assertTrue(ec3["return_identity_conflict"])
        self.assertIn("DUPLICATE_RETURN_GOAL_UUID:12:11", ec3["return_conflict_reasons"])
        self.assertFalse(ec3["return_success"])
        self.assertFalse(ec3["episode_complete"])
        self.assertEqual(trig3["reason"], "TIME_LIMIT_REACHED")
        self.assertFalse(tf3["episode_complete"])
        self.assertEqual(adm3["return_identity_crosscheck"]["status"], "RETURN_IDENTITY_MISMATCH")
        self.assertEqual(adm3["metric_admission_status"], "NOT_ADMITTED")

    def test_r1_delayed_boundary_event_waits_then_completes_and_edge_counterexamples(self):
        u = "a" * 32
        # 1) Delayed RETURN_SUCCEEDED in structured session: waits when missing, completes once appended
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_path = root / "frontier_explorer.log"
            base = (
                _cold_idle_line("ep-delay")
                + _boundary_line("ep-delay", 1, "EXPLORATION_STARTED", 10_000_000_000)
                + "No more frontiers found\n"
                + _boundary_line("ep-delay", 2, "FRONTIER_EXHAUSTED", 40_000_000_000)
                + "Exploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Return-to-start goal accepted\n"
                + "Returned to start pose\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={u}\n"
            )
            log_path.write_text(base)
            # Before RETURN_SUCCEEDED arrives -> must NOT complete
            ec_before = analyze(root, expected_run_id="ep-delay")["episode_completion"]
            self.assertFalse(ec_before["episode_complete"])
            self.assertIn("MISSING_RETURN_BOUNDARY_EVENT", ec_before["return_incomplete_reasons"])

            now = [0.0]
            ticks = [0]

            def delayed_sleep(dt: float) -> None:
                now[0] += dt
                ticks[0] += 1
                if ticks[0] == 2:
                    log_path.write_text(
                        base + _boundary_line("ep-delay", 3, "RETURN_SUCCEEDED", 55_000_000_000,
                                              dispatch_id=12, goal_uuid=u, terminal_status=4)
                    )

            trig = run_monitor(
                evidence_root=root, duration_s=10.0, pid=12345, output=root / "summary.json",
                run_id="ep-delay", mode="EXPERIMENT_MODE", poll_interval_s=0.5,
                monotonic_fn=lambda: now[0], monotonic_ns_fn=lambda: int(now[0] * 1e9),
                sleep_fn=delayed_sleep, process_alive_fn=lambda _p: True,
            )
            self.assertEqual(trig["reason"], "FRONTIER_EXHAUSTED")
            self.assertTrue(trig["episode_complete"])
            self.assertEqual(ticks[0], 2)

        # 2) Truncated / malformed boundary event JSON -> rejected
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-trunc")
                + "No more frontiers found\nExploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Return-to-start goal accepted\n"
                + 'Published episode boundary event: {"event":"RETURN_SUCCEEDED", TRUNCATED\n'
                + "Returned to start pose\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={u}\n"
            )
            ec = analyze(root, expected_run_id="ep-trunc")["episode_completion"]
            self.assertTrue(ec["return_identity_conflict"])
            self.assertTrue(any(r.startswith("MALFORMED_BOUNDARY_EVENT_JSON") for r in ec["return_conflict_reasons"]))
            self.assertFalse(ec["episode_complete"])

        # 3) sim_time_ns inversion (RETURN_SUCCEEDED earlier than FRONTIER_EXHAUSTED) -> rejected
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-inv")
                + _boundary_line("ep-inv", 1, "EXPLORATION_STARTED", 10_000_000_000)
                + "No more frontiers found\n"
                + _boundary_line("ep-inv", 2, "FRONTIER_EXHAUSTED", 96_000_000_000)
                + "Exploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Return-to-start goal accepted\n"
                + _boundary_line("ep-inv", 3, "RETURN_SUCCEEDED", 90_000_000_000,
                                 dispatch_id=12, goal_uuid=u, terminal_status=4)
                + "Returned to start pose\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={u}\n"
            )
            ec = analyze(root, expected_run_id="ep-inv")["episode_completion"]
            self.assertTrue(ec["return_identity_conflict"])
            self.assertIn("BOUNDARY_SIM_TIME_INVERSION", ec["return_conflict_reasons"])
            self.assertFalse(ec["episode_complete"])

        # 4) Duplicate return dispatch_id -> rejected
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontier_explorer.log").write_text(
                _cold_idle_line("ep-dupd")
                + "No more frontiers found\nExploration finished, returning to start pose\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Return-to-start goal accepted\n"
                + f"dispatch_id=12 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Return-to-start goal accepted\n"
                + "Returned to start pose\n"
                + f"dispatch_id=12 NavigateToPose terminal_status=4 goal_uuid={u}\n"
            )
            ec = analyze(root, expected_run_id="ep-dupd")["episode_completion"]
            self.assertTrue(ec["return_identity_conflict"])
            self.assertIn("DUPLICATE_RETURN_DISPATCH:12", ec["return_conflict_reasons"])
            self.assertFalse(ec["episode_complete"])

        # 5) Explicit legacy plain-text-only mode (ZERO structured boundary events in log)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontier_explorer.log").write_text(
                'CONTROL_STATE {"state":"running","reason":"start"}\n'
                + "No more frontiers found\nExploration finished, returning to start pose\n"
                + f"dispatch_id=7 NavigateToPose goal accepted goal_uuid={u}\n"
                + "Return-to-start goal accepted\nReturned to start pose\n"
                + f"dispatch_id=7 NavigateToPose terminal_status=4 goal_uuid={u}\n"
            )
            ec = analyze(root, expected_run_id="ep-legacy")["episode_completion"]
            self.assertFalse(ec["structured_boundary_session"])
            self.assertTrue(ec["return_success"])
            self.assertTrue(ec["episode_complete"])


if __name__ == "__main__":
    unittest.main()
