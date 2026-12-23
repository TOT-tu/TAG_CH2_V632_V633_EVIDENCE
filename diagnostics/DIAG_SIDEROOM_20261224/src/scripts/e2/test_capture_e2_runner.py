#!/usr/bin/env python3
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CAPTURE = Path(__file__).with_name("capture_e2_runner.py")


class CaptureTests(unittest.TestCase):
    def test_exit_and_streams(self):
        for code in (0, 37):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "run"
                process = subprocess.run([sys.executable, str(CAPTURE), "--run-id", "fixture",
                    "--evidence-root", str(root), "--", sys.executable, "-c",
                    f"import sys; print('OUT'); print('ERR', file=sys.stderr); sys.exit({code})"])
                result = json.loads((root / "outer_capture/runner_exit_status.json").read_text())
                self.assertEqual(process.returncode, code)
                self.assertEqual(result["e2_exit_code"], code)
                self.assertEqual((root / "outer_capture/runner_stdout.log").read_text().strip(), "OUT")
                self.assertEqual((root / "outer_capture/runner_stderr.log").read_text().strip(), "ERR")
                self.assertEqual(result["runner_exit_code"], None)

    def test_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "run"
            process = subprocess.run([sys.executable, str(CAPTURE), "--run-id", "timeout",
                "--evidence-root", str(root), "--timeout-s", "0.1", "--",
                sys.executable, "-c", "import time; time.sleep(5)"])
            result = json.loads((root / "outer_capture/runner_exit_status.json").read_text())
            self.assertEqual(process.returncode, 124)
            self.assertTrue(result["timeout_triggered"])
            self.assertNotEqual(result["e2_exit_code"], 124)

    def test_run_ids_are_isolated_and_missing_runtime_files_are_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            roots = []
            for run_id in ("run-a", "run-b"):
                root = Path(directory) / run_id
                roots.append(root)
                process = subprocess.run([sys.executable, str(CAPTURE), "--run-id", run_id,
                    "--evidence-root", str(root), "--", sys.executable, "-c", f"print({run_id!r})"])
                self.assertEqual(process.returncode, 0)
            first = json.loads((roots[0] / "evidence_manifest.json").read_text())
            second = json.loads((roots[1] / "evidence_manifest.json").read_text())
            self.assertEqual(first["run_id"], "run-a")
            self.assertEqual(second["run_id"], "run-b")
            self.assertEqual(first["files"]["episode/benchmark.log"]["status"], "NOT_PRODUCED")
            self.assertNotEqual(first["files"]["outer_capture/runner_stdout.log"]["sha256"],
                                second["files"]["outer_capture/runner_stdout.log"]["sha256"])

    def test_runtime_fingerprint_is_generated_by_capture_entrypoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "run"
            process = subprocess.run([sys.executable, str(CAPTURE), "--run-id", "fingerprint",
                "--evidence-root", str(root), "--", sys.executable, "-c", "pass"])
            self.assertEqual(process.returncode, 0)
            fingerprint = json.loads((root / "runtime_environment_fingerprint.json").read_text())
            self.assertEqual(fingerprint["run_id"], "fingerprint")
            self.assertIn("actual_rmw_implementation", fingerprint)
            self.assertIn(fingerprint["fingerprint_capture_status"], ("PASS", "RMW_QUERY_FAILED"))
            self.assertEqual(json.loads((root / "evidence_export_status.json").read_text())["status"], "PASS")

    def test_capture_preserves_runner_exit_when_evidence_export_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "run"
            env = dict(os.environ, TAG_CH2_EVIDENCE_OWNER_UID="999999", TAG_CH2_EVIDENCE_OWNER_GID="999999")
            process = subprocess.run([sys.executable, str(CAPTURE), "--run-id", "export-failure",
                "--evidence-root", str(root), "--", sys.executable, "-c", """import pathlib, sys
p=pathlib.Path(sys.argv[1]); p.mkdir(parents=True); (p/'runner_exit_diagnostics.jsonl').write_text('event\\n'); sys.exit(37)
""", str(root / "episode")], env=env)
            self.assertEqual(process.returncode, 37)
            status = json.loads((root / "outer_capture/runner_exit_status.json").read_text())
            self.assertEqual(status["e2_exit_code"], 37)
            self.assertEqual(status["evidence_capture_status"], "FAIL")

    def test_required_runtime_fingerprint_blocks_when_rmw_is_unverified(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "run"
            env = dict(os.environ, RMW_IMPLEMENTATION="", PYTHONPATH="")
            process = subprocess.run([sys.executable, str(CAPTURE), "--run-id", "fingerprint-required",
                "--require-runtime-fingerprint", "--evidence-root", str(root), "--", sys.executable, "-c", "pass"], env=env)
            # The host test environment has no sourced Jazzy rclpy; a formal run must block.
            if process.returncode == 0:
                self.skipTest("host test environment provided a valid RMW unexpectedly")
            self.assertEqual(process.returncode, 78)
            self.assertEqual(json.loads((root / "runtime_fingerprint_gate_failure.json").read_text())["status"], "FAIL")

    def test_inaccessible_file_is_classified_without_fake_sha(self):
        from capture_e2_runner import _file_record
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "secret.jsonl"
            path.write_text("event\n")
            path.chmod(0)
            record = _file_record(path)
            # A non-root test process must not turn unreadable bytes into a SHA.
            if os.access(path, os.R_OK):
                self.skipTest("test user can read mode-000 files")
            self.assertEqual(record["status"], "INACCESSIBLE")
            self.assertNotIn("sha256", record)

    def test_critical_evidence_index_records_present_missing_and_excludes_itself(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "run"
            child = (
                "import pathlib,sys; "
                "p=pathlib.Path(sys.argv[1]); p.mkdir(parents=True); "
                "(p/'episode_request.json').write_text('{\\\"run_id\\\":\\\"index\\\"}\\n'); "
                "(p/'process_cleanup_summary.txt').write_text('PROCESS_TERMINATED\\n')"
            )
            process = subprocess.run([sys.executable, str(CAPTURE), "--run-id", "index",
                "--evidence-root", str(root), "--", sys.executable, "-c", child,
                str(root / "episode")])
            self.assertEqual(process.returncode, 0)
            index = json.loads((root / "critical_evidence_index.json").read_text())
            self.assertTrue(index["generated_after_runner_exit_and_cleanup"])
            self.assertNotIn("critical_evidence_index.json", index["files"])
            self.assertEqual(index["files"]["episode/episode_request.json"]["status"], "PRESENT_AND_READABLE")
            self.assertEqual(index["files"]["episode/prestart_topic_checks.jsonl"]["status"], "NOT_PRODUCED")


if __name__ == "__main__":
    unittest.main()
