#!/usr/bin/env python3
"""Exercise the production lifecycle gate and diagnostic writer without ROS."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name("run_e1_online.sh").read_text()


def fragment(start, end):
    return SOURCE.split(start, 1)[1].split(end, 1)[0]


WRITER = "record_runner_event() {" + fragment("record_runner_event() {", "\nwhile [[ $# -gt 0 ]]")
_gate_start = SOURCE.rindex('RUNNER_STAGE="NAV2_FINAL_LIFECYCLE_ASSERTIONS"')
_gate_end = SOURCE.index('  python3 "$(dirname "$0")/e1_runtime_readiness.py"', _gate_start)
GATE = SOURCE[_gate_start:_gate_end]
REAL_CLEANUP = "cleanup() {" + fragment("cleanup() {", "\ntrap cleanup EXIT")
_run_id_start = SOURCE.index('RUN_ID="${E2_EPISODE_ID')
_run_id_end = SOURCE.index('RUNNER_DIAGNOSTICS=', _run_id_start)
RUN_ID_BLOCK = SOURCE[_run_id_start:_run_id_end]


class RunnerExitDiagnostics(unittest.TestCase):
    def run_gate(self, planner, controller, navigator):
        with tempfile.TemporaryDirectory() as directory:
            script = f'''set -euo pipefail
source {str(Path(__file__).with_name("lifecycle_final_assertion.sh"))!r}
OUTPUT_DIRECTORY={directory!r}
RUNNER_DIAGNOSTICS="$OUTPUT_DIRECTORY/runner_exit_diagnostics.jsonl"
RUN_ID=test-run
LIFECYCLE_GATE_MODE=cli
RUNNER_CLEANUP_ENTERED=false
RUNNER_CLEANUP_TRIGGER=NONE
{WRITER}
cleanup() {{
  local rc=$?
  RUNNER_CLEANUP_ENTERED=true
  record_runner_event cleanup_enter "$rc"
}}
trap cleanup EXIT
planner_state={planner!r}; PLANNER_STATE_RAW="$planner_state"
controller_state={controller!r}; CONTROLLER_STATE_RAW="$controller_state"
navigator_state={navigator!r}; NAVIGATOR_STATE_RAW="$navigator_state"
{GATE}
'''
            process = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            rows = [json.loads(line) for line in (Path(directory) / "runner_exit_diagnostics.jsonl").read_text().splitlines()]
            return process, rows

    def test_c1_active_advances(self):
        process, rows = self.run_gate("active [3]", "active [3]", "active [3]")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("lifecycle_final_pass", [x["command_category"] for x in rows])

    def test_c2_inactive_empty_and_timeout_observation(self):
        for value in ("inactive [2]", "", "timeout"):
            with self.subTest(value=value):
                process, rows = self.run_gate("active [3]", value, "active [3]")
                self.assertEqual(process.returncode, 1)
                self.assertEqual(rows[-2]["command_category"], "lifecycle_final_failed")
                self.assertEqual(rows[-2]["controller_lifecycle_raw"], value)
                self.assertEqual(rows[-1]["exit_code"], 1)

    def test_c3_benchmark_exit_classification(self):
        block = 'if ! kill -0 "$BENCHMARK_PID" 2>/dev/null && \\' + fragment(
            'if ! kill -0 "$BENCHMARK_PID" 2>/dev/null && \\',
            '    planner_state=$(timeout 2 ros2 lifecycle get /planner_server')
        with tempfile.TemporaryDirectory() as directory:
            script = f'''set -eo pipefail
OUTPUT_DIRECTORY={directory!r}
RUNNER_DIAGNOSTICS="$OUTPUT_DIRECTORY/runner_exit_diagnostics.jsonl"
RUN_ID=test-run; RUNNER_STAGE=NAV2_LIFECYCLE_WAIT
RUNNER_CLEANUP_ENTERED=false; RUNNER_CLEANUP_TRIGGER=NONE
BENCHMARK_PID=99999999; BENCHMARK_PGID=""; benchmark_pgid=""
{WRITER}
{block}
'''
            result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            rows = [json.loads(x) for x in (Path(directory) / "runner_exit_diagnostics.jsonl").read_text().splitlines()]
            self.assertEqual(result.returncode, 1)
            self.assertEqual(rows[-1]["command_category"], "benchmark_exited")
            self.assertEqual(rows[-1]["cleanup_trigger"], "BENCHMARK_EXIT_BEFORE_READINESS")

    def test_c4_cleanup_preserves_failure_code(self):
        process, rows = self.run_gate("", "active [3]", "active [3]")
        self.assertEqual(process.returncode, 1)
        self.assertTrue(rows[-1]["cleanup_entered"])
        self.assertEqual(rows[-1]["cleanup_trigger"], "LIFECYCLE_FINAL_ASSERTION")

    def test_c5_no_real_ros_invocation(self):
        self.assertNotIn("ros2 ", GATE)
        self.assertNotIn("/opt/benchmark_ws/launch.sh", GATE)

    def test_prebenchmark_failure_uses_production_cleanup_with_nounset(self):
        with tempfile.TemporaryDirectory() as directory:
            script = f'''set -euo pipefail
OUTPUT_DIRECTORY={directory!r}; RUNNER_DIAGNOSTICS="$OUTPUT_DIRECTORY/runner_exit_diagnostics.jsonl"
RUN_ID=prebenchmark; RUNNER_STAGE=CONTROL_SESSION_START
RUNNER_CLEANUP_ENTERED=false; RUNNER_CLEANUP_TRIGGER=NONE
START_REQUEST_STATE=NOT_SENT; CONTROL_STOP_RESULT=NOT_RUN; SKIP_TAG_CH2=true
READINESS_ONLY=false
CONTROL_SESSION_PID=""; METRICS_PID=""; PERSISTENT_PROBE_PID=""
ENABLE_NAV_STALL_OBSERVER=false
{WRITER}
{REAL_CLEANUP}
trap cleanup EXIT INT TERM
false
'''
            process = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            rows = [json.loads(x) for x in (Path(directory) / "runner_exit_diagnostics.jsonl").read_text().splitlines()]
            self.assertEqual(process.returncode, 1, process.stderr)
            self.assertNotIn("unbound variable", process.stderr)
            self.assertEqual(rows[-1]["exit_code"], 1)
            self.assertIsNone(rows[-1]["benchmark_pid"])
            self.assertIn("oracle_cleanup=NOT_APPLICABLE", (Path(directory) / "process_cleanup_summary.txt").read_text())

    def run_cleanup_oracle_case(self, *, skip_tag_ch2, closure=None, oracle_status=None):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            if closure is not None:
                (output / "decision_navigation_closure_summary.json").write_text(json.dumps(closure))
            if oracle_status is not None:
                (output / "oracle_cleanup_status.json").write_text(json.dumps({"status": oracle_status}))
            script = f'''set -euo pipefail
OUTPUT_DIRECTORY={directory!r}; RUN_ID=cleanup-test
RUNNER_DIAGNOSTICS="$OUTPUT_DIRECTORY/runner_exit_diagnostics.jsonl"
RUNNER_CLEANUP_ENTERED=false; RUNNER_CLEANUP_TRIGGER=NONE; RUNNER_STAGE=TEST_CLEANUP
START_REQUEST_STATE=NOT_SENT; CONTROL_STOP_RESULT=NOT_RUN
SKIP_TAG_CH2={'true' if skip_tag_ch2 else 'false'}
CONTROL_SESSION_PID=""; METRICS_PID=""; PERSISTENT_PROBE_PID=""
ENABLE_NAV_STALL_OBSERVER=false
BENCHMARK_PID=""; BENCHMARK_PGID=""; EXPLORER_PID=""; ONLINE_PID=""
{WRITER}
{REAL_CLEANUP}
trap cleanup EXIT INT TERM
exit 0
'''
            process = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            return process, (output / "process_cleanup_summary.txt").read_text()

    def test_original_cleanup_not_applicable_even_with_empty_closure(self):
        process, summary = self.run_cleanup_oracle_case(skip_tag_ch2=True, closure={"decisions": []})
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("oracle_cleanup=NOT_APPLICABLE", summary)
        self.assertNotIn("oracle_cleanup=UNCONFIRMED", summary)

    def test_original_cleanup_not_applicable_without_closure(self):
        process, summary = self.run_cleanup_oracle_case(skip_tag_ch2=True)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("oracle_cleanup=NOT_APPLICABLE", summary)

    def test_original_cleanup_not_applicable_with_malformed_closure(self):
        process, summary = self.run_cleanup_oracle_case(skip_tag_ch2=True, closure={"malformed": True})
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("oracle_cleanup=NOT_APPLICABLE", summary)

    def test_tag_ch2_cleanup_confirmed_uses_oracle_status(self):
        process, summary = self.run_cleanup_oracle_case(skip_tag_ch2=False, closure={"decisions": []}, oracle_status="ORACLE_IDLE_CONFIRMED")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("oracle_cleanup=CONFIRMED", summary)

    def test_tag_ch2_cleanup_unconfirmed_is_preserved(self):
        process, summary = self.run_cleanup_oracle_case(skip_tag_ch2=False, closure={"decisions": []})
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("oracle_cleanup=UNCONFIRMED", summary)

    def test_tag_ch2_cleanup_missing_evidence_is_not_verified(self):
        process, summary = self.run_cleanup_oracle_case(skip_tag_ch2=False)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("oracle_cleanup=NOT_VERIFIED", summary)

    def run_completion_cleanup_case(self, *, reason, trigger, closure, expected, exit_code=0):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "runtime_stop_trigger.json").write_text(json.dumps(trigger))
            if closure is not None:
                (output / "decision_navigation_closure_summary.json").write_text(json.dumps(closure))
            script = f'''set -euo pipefail
OUTPUT_DIRECTORY={directory!r}; RUN_ID=completion-test
RUNNER_DIAGNOSTICS="$OUTPUT_DIRECTORY/runner_exit_diagnostics.jsonl"
RUNNER_CLEANUP_ENTERED=false; RUNNER_CLEANUP_TRIGGER=NONE; RUNNER_STAGE=MONITOR
START_REQUEST_STATE=SENT_CONFIRMED; CONTROL_STOP_RESULT=NOT_RUN; CONTROL_SOCKET=fake-control
SKIP_TAG_CH2=true; CONTROL_SESSION_PID=""; METRICS_PID=""; PERSISTENT_PROBE_PID=""
ENABLE_NAV_STALL_OBSERVER=false
BENCHMARK_PID=""; BENCHMARK_PGID=""; EXPLORER_PID=""; ONLINE_PID=""
MONITOR_TERMINATION_REASON={reason!r}
{WRITER}
control_request() {{ printf 'fake STOP accepted\\n'; return 0; }}
{REAL_CLEANUP}
trap cleanup EXIT
exit {exit_code}
'''
            result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            summary = (output / "process_cleanup_summary.txt").read_text()
            self.assertEqual(result.returncode, exit_code, result.stderr)
            self.assertIn(f"exploration_complete={expected}", summary)
            self.assertEqual(summary.count("exploration_complete="), 1)
            self.assertIn(f"exploration_termination={reason}", summary)
            return summary

    def test_natural_completion_requires_confirmed_monitor_and_closure(self):
        closure = {"episode_completion": {
            "episode_complete": True, "termination_confidence": "CONFIRMED"}}
        trigger = {"reason": "FRONTIER_EXHAUSTED", "episode_complete": True,
                   "termination_confidence": "CONFIRMED"}
        summary = self.run_completion_cleanup_case(
            reason="FRONTIER_EXHAUSTED", trigger=trigger, closure=closure, expected="true")
        self.assertIn("application_stop=CONFIRMED", summary)

    def test_frontier_exhaustion_without_completion_evidence_is_not_verified(self):
        trigger = {"reason": "FRONTIER_EXHAUSTED", "episode_complete": True,
                   "termination_confidence": "CONFIRMED"}
        self.run_completion_cleanup_case(
            reason="FRONTIER_EXHAUSTED", trigger=trigger, closure=None, expected="NOT_VERIFIED")

    def test_timeout_and_recovery_completion_are_false(self):
        for reason in ("TIME_LIMIT_REACHED", "GLOBAL_BUDGET", "REDECISION_EXHAUSTED"):
            with self.subTest(reason=reason):
                self.run_completion_cleanup_case(
                    reason=reason,
                    trigger={"reason": reason, "episode_complete": False,
                             "termination_confidence": "NOT_CONFIRMED"},
                    closure={"episode_completion": {"episode_complete": False}},
                    expected="false", exit_code=2 if reason == "REDECISION_EXHAUSTED" else 0)

    def test_missing_or_malformed_monitor_result_is_not_verified(self):
        self.run_completion_cleanup_case(
            reason="NOT_VERIFIED", trigger={"broken": True}, closure={"broken": True},
            expected="NOT_VERIFIED")

    def test_episode_id_propagation_and_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            request = Path(directory) / "episode_request.json"
            request.write_text('{"episode_id":"episode-20261204-01"}\n')
            script = f'''set -euo pipefail
OUTPUT_DIRECTORY={directory!r}; E2_EPISODE_ID=""; RUN_ID=""
{RUN_ID_BLOCK}
printf '%s\\n' "$RUN_ID"
'''
            result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "episode-20261204-01")
        with tempfile.TemporaryDirectory() as directory:
            script = f'''set -euo pipefail
OUTPUT_DIRECTORY={directory!r}; E2_EPISODE_ID=""; RUN_ID=""
{RUN_ID_BLOCK}
printf '%s\\n' "$RUN_ID"
'''
            result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), Path(directory).name)

    def test_recovery_monitor_feeds_production_cleanup_and_failure_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "frontier_explorer.log").write_text(
                "EXPLORATION_RECOVERY_EXHAUSTED:INPUT_REFRESH_COUNT_LIMIT\n")
            monitor = str(Path(__file__).with_name("monitor_e1_runtime.py"))
            script = f'''set -euo pipefail
OUTPUT_DIRECTORY={directory!r}; RUN_ID=recovery-closeout
RUNNER_DIAGNOSTICS="$OUTPUT_DIRECTORY/runner_exit_diagnostics.jsonl"
RUNNER_CLEANUP_ENTERED=false; RUNNER_CLEANUP_TRIGGER=NONE; RUNNER_STAGE=MONITOR
START_REQUEST_STATE=SENT_CONFIRMED; CONTROL_STOP_RESULT=NOT_RUN; CONTROL_SOCKET="fake-control-socket"
SKIP_TAG_CH2=true; ENABLE_NAV_STALL_OBSERVER=false
CONTROL_SESSION_PID=""; METRICS_PID=""; PERSISTENT_PROBE_PID=""
BENCHMARK_PID=""; BENCHMARK_PGID=""; EXPLORER_PID=""; ONLINE_PID=""
MONITOR_TERMINATION_REASON=NOT_RUN
{WRITER}
control_request() {{
  printf 'fake STOP accepted\\n'
  return 0
}}
{REAL_CLEANUP}
trap cleanup EXIT
python3 {monitor!r} --evidence-root "$OUTPUT_DIRECTORY" --duration-s 0.01 \\
  --pid $$ --run-id "$RUN_ID" --output "$OUTPUT_DIRECTORY/decision_navigation_closure_summary.json" >/dev/null
MONITOR_TERMINATION_REASON=$(python3 - "$OUTPUT_DIRECTORY/runtime_stop_trigger.json" <<'PY'
import json, sys
print(json.load(open(sys.argv[1]))["reason"])
PY
)
RUNNER_CLEANUP_TRIGGER="$MONITOR_TERMINATION_REASON"
exit 2
'''
            result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            summary = (output / "process_cleanup_summary.txt").read_text()
            self.assertIn("application_stop=CONFIRMED", summary, result.stderr)
            self.assertIn("exploration_complete=false", summary)
            self.assertIn("exploration_termination=EXPLORATION_RECOVERY_EXHAUSTED", summary)
            self.assertIn("oracle_cleanup=NOT_APPLICABLE", summary)
            self.assertIn("fake STOP accepted", (output / "cleanup_stop.log").read_text())


if __name__ == "__main__":
    unittest.main()
