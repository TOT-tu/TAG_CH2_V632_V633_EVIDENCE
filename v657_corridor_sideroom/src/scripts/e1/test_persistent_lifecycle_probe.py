#!/usr/bin/env python3
import json
import subprocess
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("persistent_lifecycle_probe.py")


class PersistentLifecycleProbeTests(unittest.TestCase):
    def test_offline_service_state_matrix(self):
        result = subprocess.run(["python3", str(SCRIPT), "--self-test"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PASS", result.stdout)

    def test_read_only_contract_and_no_change_state(self):
        source = SCRIPT.read_text()
        self.assertIn("lifecycle_msgs.srv import GetState", source)
        self.assertNotIn("ChangeState", source)
        self.assertIn("late_response", source)
        self.assertIn("request_timeout", source)

    def test_runner_side_channel_is_non_authoritative(self):
        runner = Path(__file__).with_name("run_e1_online.sh").read_text()
        self.assertIn("persistent_lifecycle_probe.py", runner)
        self.assertIn("terminate-identity", runner)
        final_gate = runner.split('RUNNER_STAGE="NAV2_FINAL_LIFECYCLE_ASSERTIONS"', 1)[1]
        final_gate = final_gate.split('python3 "$(dirname "$0")/e1_runtime_readiness.py"', 1)[0]
        self.assertNotIn("persistent_probe_status", final_gate)


if __name__ == "__main__":
    unittest.main()
