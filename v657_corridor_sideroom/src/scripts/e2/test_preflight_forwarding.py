#!/usr/bin/env python3
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts/e2/run_e2_experiment.sh"
CONFIG = ROOT / "scripts/e2/e2_pilot_configuration.json"


def make_fake(path: Path, *, exit_code=0, write_evidence=True):
    evidence = ""
    if write_evidence:
        evidence = (
            'printf \'{"preflight":"PASS"}\\n\' > "$out/preflight_result.json"\n'
            'printf \'{"runtime_started":false}\\n\' > "$out/nav_stall_observer_request.json"\n'
        )
    path.write_text(
        "#!/usr/bin/env bash\narguments=(\"$@\")\n"
        "while (($#)); do if [[ \"$1\" == \"--output\" ]]; then out=\"$2\"; shift 2; "
        "else shift; fi; done\nprintf '%s\\n' \"${arguments[@]}\" > \"$out/forwarded.txt\"\n" + evidence + f"exit {exit_code}\n"
    )
    path.chmod(0o755)


class PreflightForwardingTests(unittest.TestCase):
    def invoke(self, root, *extra):
        out = root / "out"
        env = dict(os.environ, E2_CONTROLLED_TEST="1", E2_RUNNER_OVERRIDE=str(root / "fake.sh"))
        cmd = [str(RUNNER), "--algorithm-id", "HEURISTIC_DP_ONLINE", "--episode-id", "forwarding",
               "--scene", "bookstore", "--output", str(out), "--configuration", str(CONFIG),
               "--source-revision", "explorer-sha", "--deployment-manifest", "manifest.json", *extra]
        return subprocess.run(cmd, text=True, capture_output=True, env=env), out

    def test_preflight_forwards_e1_and_preserves_safe_mode(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); make_fake(root / "fake.sh")
            process, out = self.invoke(root, "--preflight")
            self.assertEqual(process.returncode, 0, process.stderr)
            status = json.loads((out / "preflight_forwarding_status.json").read_text())
            self.assertEqual(status["status"], "PASS")
            self.assertEqual(status["e1_exit_code"], 0)
            self.assertEqual(json.loads((out / "episode_request.json").read_text())["real_action_submission_count"], 0)

    def test_conflicting_modes_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); make_fake(root / "fake.sh")
            process, out = self.invoke(root, "--preflight", "--readiness-only")
            self.assertNotEqual(process.returncode, 0)
            self.assertIn("E2_EXECUTION_MODE_CONFLICT", process.stderr)
            self.assertFalse(out.exists())

    def test_lightweight_reaches_e1_for_heuristic_and_ours(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); make_fake(root / "fake.sh")
            process, out = self.invoke(root, "--preflight", "--algorithm-id", "TWO_STAGE_OURS_ONLINE",
                                       "--enable-lightweight-raw-cost-currency")
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertIn("--enable-lightweight-raw-cost-currency", (out / "forwarded.txt").read_text())
            root2 = Path(tempfile.mkdtemp(dir=d)); make_fake(root2 / "fake.sh")
            out2 = root2 / "out"
            cmd = [str(RUNNER), "--preflight", "--algorithm-id", "HEURISTIC_DP_ONLINE",
                   "--episode-id", "forwarding-h", "--scene", "bookstore", "--output", str(out2),
                   "--configuration", str(CONFIG), "--source-revision", "explorer-sha",
                   "--deployment-manifest", "manifest.json", "--enable-lightweight-raw-cost-currency"]
            env = dict(os.environ, E2_CONTROLLED_TEST="1", E2_RUNNER_OVERRIDE=str(root2 / "fake.sh"))
            process = subprocess.run(cmd, text=True, capture_output=True, env=env)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertIn("--enable-lightweight-raw-cost-currency", (out2 / "forwarded.txt").read_text())

    def test_e1_nonzero_is_propagated(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); make_fake(root / "fake.sh", exit_code=17)
            process, out = self.invoke(root, "--preflight")
            self.assertEqual(process.returncode, 17)
            status = json.loads((out / "preflight_forwarding_status.json").read_text())
            self.assertEqual(status["status"], "FAIL")
            self.assertEqual(status["e1_exit_code"], 17)

    def test_missing_preflight_evidence_is_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); make_fake(root / "fake.sh", write_evidence=False)
            process, out = self.invoke(root, "--preflight")
            self.assertNotEqual(process.returncode, 0)
            status = json.loads((out / "preflight_forwarding_status.json").read_text())
            self.assertEqual(status["status"], "FAIL")
            self.assertIsNone(status["preflight_result_status"])

    def test_readiness_and_real_modes_remain_distinct(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); make_fake(root / "fake.sh", exit_code=23)
            readiness, _ = self.invoke(root, "--readiness-only")
            self.assertEqual(readiness.returncode, 23)
            # A second isolated invocation checks the real-mode flag without allowing execution.
            root2 = Path(tempfile.mkdtemp(dir=d)); make_fake(root2 / "fake.sh", exit_code=29)
            real, _ = self.invoke(root2, "--real-execution-authorized")
            self.assertEqual(real.returncode, 29)


if __name__ == "__main__":
    unittest.main()
