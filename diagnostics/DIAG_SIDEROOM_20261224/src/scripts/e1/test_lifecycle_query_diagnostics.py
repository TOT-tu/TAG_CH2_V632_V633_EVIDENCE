#!/usr/bin/env python3
"""Offline tests for the production lifecycle-query diagnostic helper."""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "scripts/e1/run_e1_online.sh").read_text()


def helper_fragment():
    start = SOURCE.index("record_lifecycle_query() {")
    end = SOURCE.index("while [[ $# -gt 0 ]]; do", start)
    return SOURCE[start:end]


def run_case(stdout, rc=0, timeout=False):
    with tempfile.TemporaryDirectory(prefix="tag_ch2_lifecycle_test_") as td:
        root = pathlib.Path(td)
        fakebin = root / "bin"
        fakebin.mkdir()
        (fakebin / "ros2").write_text(
            "#!/bin/sh\n"
            "printf '%s' \"${FAKE_STDOUT:-}\"\n"
            "printf '%s' \"${FAKE_STDERR:-}\" >&2\n"
            "exit \"${FAKE_RC:-0}\"\n"
        )
        (fakebin / "timeout").write_text(
            "#!/bin/sh\n"
            "shift\n"
            "if [ \"${FAKE_TIMEOUT:-0}\" = 1 ]; then exit 124; fi\n"
            "exec \"$@\"\n"
        )
        for path in fakebin.iterdir():
            path.chmod(0o755)
        script = root / "case.sh"
        script.write_text(
            "#!/usr/bin/env bash\nset -euo pipefail\n"
            f"OUTPUT_DIRECTORY={root!s}\nRUN_ID=test-episode\n"
            f"LIFECYCLE_QUERIES={root / 'queries.jsonl'!s}\n"
            "monotonic_ns() { python3 -c 'import time; print(time.monotonic_ns())'; }\n"
            "BENCHMARK_STARTED_MONOTONIC=$(monotonic_ns)\n"
            "LIFECYCLE_DEADLINE_EPOCH=$(($(date +%s)+10))\n"
            + helper_fragment()
            + "run_lifecycle_query /planner_server 2 NAV2_INITIAL_WAIT 0 planner\n"
            + "printf '%s\\n' \"$planner_class\"\n"
        )
        script.chmod(0o755)
        env = os.environ.copy()
        env.update(
            PATH=f"{fakebin}:{env['PATH']}",
            FAKE_STDOUT=stdout,
            FAKE_RC=str(rc),
            FAKE_TIMEOUT="1" if timeout else "0",
        )
        completed = subprocess.run([str(script)], text=True, capture_output=True, env=env)
        assert completed.returncode == 0, completed.stderr
        records = [json.loads(line) for line in (root / "queries.jsonl").read_text().splitlines()]
        assert len(records) == 1
        return completed.stdout.strip(), records[0]


class LifecycleQueryDiagnostics(unittest.TestCase):
    def test_active(self):
        classification, record = run_case("active [3]")
        self.assertEqual(classification, "ACTIVE_CONFIRMED")
        self.assertTrue(record["active"])
        self.assertFalse(record["timed_out"])

    def test_not_active_and_empty(self):
        classification, record = run_case("inactive [1]")
        self.assertEqual(classification, "STATE_NOT_ACTIVE")
        self.assertFalse(record["active"])
        classification, record = run_case("")
        self.assertEqual(classification, "EMPTY_RESPONSE")
        self.assertEqual(record["classification"], "EMPTY_RESPONSE")

    def test_timeout_and_nonzero(self):
        classification, record = run_case("", timeout=True)
        self.assertEqual(classification, "QUERY_TIMEOUT")
        self.assertEqual(record["exit_code"], 124)
        self.assertTrue(record["timed_out"])
        classification, record = run_case("error", rc=7)
        self.assertEqual(classification, "QUERY_NONZERO_EXIT")
        self.assertEqual(record["exit_code"], 7)

    def test_malformed_is_bounded_and_timed(self):
        classification, record = run_case("not a lifecycle state")
        self.assertEqual(classification, "MALFORMED_RESPONSE")
        self.assertIsInstance(record["duration_ms"], float)
        self.assertGreaterEqual(record["elapsed_since_benchmark_start_s"], 0)
        self.assertGreater(record["remaining_deadline_s"], 0)


if __name__ == "__main__":
    unittest.main()
