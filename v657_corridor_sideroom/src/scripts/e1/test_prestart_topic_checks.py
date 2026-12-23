#!/usr/bin/env python3
"""Deterministic tests for the production E1 pre-start topic-check helper."""
import json
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "scripts/e1/prestart_topic_check.sh"
RUNNER = ROOT / "scripts/e1/run_e1_online.sh"

HARNESS = r'''
set -euo pipefail
source "$HELPER"
OUTPUT_DIRECTORY="$OUT"
monotonic_ns() { date +%s%N; }
run_prestart_topic_checks
'''


class PrestartTopicCheckTests(unittest.TestCase):
    def invoke(self, mode):
        with tempfile.TemporaryDirectory(prefix="tag_ch2_topic_check_") as directory:
            root = Path(directory)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_ros2 = fake_bin / "ros2"
            fake_ros2.write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                if [[ "$3" == "/explore/tag_ch2/decision_request" && "{mode}" == "request_fail" ]]; then
                  echo request-error >&2; exit 17
                fi
                if [[ "$3" == "/explore/tag_ch2/decision_result" && "{mode}" == "result_fail" ]]; then
                  echo result-error >&2; exit 23
                fi
                if [[ "{mode}" == "timeout" ]]; then
                  sleep 2
                fi
                echo "Type: test_msgs/msg/Empty"
                exit 0
            """))
            fake_ros2.chmod(0o755)
            env = os.environ.copy()
            env.update(HELPER=str(HELPER), OUT=str(root),
                       PATH=f"{fake_bin}:{env['PATH']}", TAG_CH2_TOPIC_CHECK_TIMEOUT_S="1")
            script = HARNESS
            result = subprocess.run(["bash", "-c", script], env=env, text=True,
                                    capture_output=True)
            rows = [json.loads(line) for line in
                    (root / "prestart_topic_checks.jsonl").read_text().splitlines()]
            artifacts = [(Path(row["stdout_path"]).is_file(),
                          Path(row["stderr_path"]).is_file(),
                          Path(row["stderr_path"]).read_text()) for row in rows]
            return result, rows, artifacts

    def test_audit_write_failure_rejects_before_second_topic(self):
        with tempfile.TemporaryDirectory(prefix="tag_ch2_topic_audit_write_") as directory:
            root = Path(directory)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_ros2 = fake_bin / "ros2"
            fake_ros2.write_text("#!/usr/bin/env bash\necho 'Type: test_msgs/msg/Empty'\n")
            fake_ros2.chmod(0o755)
            # A directory at the JSONL path deterministically makes Python's
            # append fail even when tests run as root.
            (root / "prestart_topic_checks.jsonl").mkdir()
            env = os.environ.copy()
            env.update(HELPER=str(HELPER), OUT=str(root),
                       PATH=f"{fake_bin}:{env['PATH']}", TAG_CH2_TOPIC_CHECK_TIMEOUT_S="1")
            result = subprocess.run(["bash", "-c", HARNESS], env=env, text=True,
                                    capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PRESTART_TOPIC_AUDIT_WRITE_FAILED", result.stderr)
            self.assertEqual(len(list((root / "prestart_topic_checks.jsonl").iterdir())), 0)

    def test_both_topics_pass_and_are_recorded(self):
        result, rows, artifacts = self.invoke("pass")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([row["topic_name"] for row in rows], [
            "/explore/tag_ch2/decision_request", "/explore/tag_ch2/decision_result"])
        self.assertTrue(all(row["check_status"] == "PASS" for row in rows))
        self.assertTrue(all(stdout and stderr for stdout, stderr, _ in artifacts))

    def test_first_topic_failure_rejects_and_does_not_run_second(self):
        result, rows, artifacts = self.invoke("request_fail")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["check_status"], "COMMAND_FAILED")
        self.assertEqual(rows[0]["exit_code"], 17)
        self.assertIn("request-error", artifacts[0][2])

    def test_second_topic_failure_is_distinguished(self):
        result, rows, artifacts = self.invoke("result_fail")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["topic_name"], "/explore/tag_ch2/decision_result")
        self.assertEqual(rows[1]["check_status"], "COMMAND_FAILED")
        self.assertEqual(rows[1]["exit_code"], 23)
        self.assertIn("result-error", artifacts[1][2])

    def test_timeout_is_not_reported_as_topic_missing(self):
        result, rows, artifacts = self.invoke("timeout")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["check_status"], "TIMEOUT")
        self.assertTrue(rows[0]["timed_out"])
        self.assertEqual(rows[0]["exit_code"], 124)

    def test_runner_keeps_topic_gate_before_parameter_gate_and_start(self):
        source = RUNNER.read_text()
        topic = source.index("if ! run_prestart_topic_checks")
        parameter = source.index("if ! run_prestart_parameter_gate")
        start = source.index("control_request START")
        self.assertLess(topic, parameter)
        self.assertLess(parameter, start)
        self.assertIn("PRESTART_TOPIC_CHECK_GATE_FAILED", source)
        self.assertNotIn("run_prestart_topic_checks || true", source)


if __name__ == "__main__":
    unittest.main()
