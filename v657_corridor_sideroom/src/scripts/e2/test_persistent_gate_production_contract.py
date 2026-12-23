#!/usr/bin/env python3
"""Offline production-entry checks for the Persistent lifecycle gate contract."""
import json
import os
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
E2 = ROOT / "scripts/e2/run_e2_experiment.sh"
E1 = ROOT / "scripts/e1/run_e1_online.sh"
CONFIG = ROOT / "scripts/e2/e2_pilot_configuration.json"
SHA = "b" * 40


def controlled_runner(path: Path) -> None:
    path.write_text(
        """#!/usr/bin/env bash
set -eu
out=''
prev=''
for arg in "$@"; do
  if [[ "$prev" == --output ]]; then out="$arg"; fi
  prev="$arg"
done
printf '%s\\n' "$*" >"$out/runner_args.txt"
printf '{\"preflight\":\"PASS\",\"real_execution_authorized\":false}\\n' >"$out/preflight_result.json"
printf '{\"runtime_started\":false}\\n' >"$out/nav_stall_observer_request.json"
exit 0
"""
    )
    path.chmod(0o755)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="tag_ch2_persistent_contract_") as tmp:
        root = Path(tmp)
        wrapper = root / "runner.sh"
        controlled_runner(wrapper)
        output = root / "e2_output"
        env = os.environ.copy()
        env.update(E2_RUNNER_OVERRIDE=str(wrapper), E2_CONTROLLED_TEST="1")
        command = [
            "bash", str(E2), "--preflight", "--algorithm-id", "ORIGINAL_MRTSP",
            "--episode-id", "persistent-contract", "--output", str(output),
            "--configuration", str(CONFIG), "--source-revision", SHA,
            "--deployment-manifest", str(root / "manifest.json"),
        ]
        passed = subprocess.run(command, env=env, capture_output=True, text=True)
        if passed.returncode != 0:
            raise AssertionError(passed.stderr or passed.stdout)
        forwarded = (output / "runner_args.txt").read_text()
        if "--lifecycle-gate-mode persistent" not in forwarded:
            raise AssertionError(f"E2 did not forward persistent gate: {forwarded}")

        rejected = subprocess.run(
            ["bash", str(E2), "--lifecycle-gate-mode", "cli"],
            capture_output=True, text=True,
        )
        if rejected.returncode == 0 or "CLI_LIFECYCLE_GATE_FORBIDDEN_IN_PRODUCTION" not in rejected.stderr:
            raise AssertionError("E2 accepted production CLI lifecycle gate")

        e1_rejected = subprocess.run(
            ["bash", str(E1), "--lifecycle-gate-mode", "cli"],
            capture_output=True, text=True,
        )
        if e1_rejected.returncode == 0 or "CLI_LIFECYCLE_GATE_FORBIDDEN_IN_PRODUCTION" not in e1_rejected.stderr:
            raise AssertionError("E1 accepted production CLI lifecycle gate")

        print(json.dumps({
            "status": "PASS",
            "e2_default_forwarded": "persistent",
            "e2_cli": "rejected_before_runner",
            "e1_cli": "rejected_before_runtime_checks",
            "gazebo_started": 0,
            "explorer_start": 0,
            "action_submissions": 0,
        }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
