"""Replay Explorer test events through the E1 monitor and isolated E2 failure path."""
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts/e1")]
from monitor_e1_runtime import run_monitor
from scripts.e2 import slot_rehearsal


def replay(log, root):
    root.mkdir(exist_ok=False)
    prefix = "EXPLORATION_SESSION_STOP_REQUESTED event_name="
    events = [line.split(" ", 1) for line in log.read_text().splitlines()
              if prefix in line and line.startswith(("original_mrtsp ", "FULL_PLANCOST_"))]
    assert len(events) == 5 and len({k for k, _ in events}) == 5
    for strategy, event in events:
        folder = root / strategy
        folder.mkdir()
        (folder / "frontier_explorer.log").write_text(event + "\n")
        result = run_monitor(evidence_root=folder, duration_s=1, pid=os.getpid(),
                             output=folder / "summary.json", run_id="v633b-test",
                             mode="EXPERIMENT_MODE")
        print(strategy, result["reason"], result["explorer_stop_confidence"])
        assert result["reason"] == "EXPLORATION_RECOVERY_EXHAUSTED"
        assert result["explorer_stop_confidence"] == "STRUCTURED_EVENT"
        assert result["explorer_stop_reason"].endswith(":NO_VERIFIED_ENDPOINT")
        assert result["explorer_stop_event_observed"] and not result["episode_complete"]

    # Exercise only E1's actual post-monitor branch. Never source the runtime launcher.
    script = (ROOT / "scripts/e1/run_e1_online.sh").read_text()
    branch = script[script.index("MONITOR_TERMINATION_REASON=$(python3"):]
    branch = branch[:branch.index("  exit 2\nfi") + len("  exit 2\nfi")]
    assert branch.count("control_request STOP") == 1
    fake = root / "offline.sh"
    fake.write_text("""#!/bin/bash
set -eu
OUTPUT_DIRECTORY="$TEST_TRIGGER"
START_REQUEST_STATE=SENT_CONFIRMED
RUNNER_CLEANUP_TRIGGER=NONE
control_request() { echo "$1"; }
""" + branch + "\nexit 99\n")
    fake.chmod(0o700)
    source = root / "original_mrtsp"
    env = dict(os.environ, E2_CONTROLLED_TEST="1", E2_RUNNER_OVERRIDE=str(fake),
               TEST_TRIGGER=str(source))
    out = root / "e2"
    e2 = ROOT / "scripts/e2"
    with (root / "e2.log").open("w") as stream:
        run = subprocess.run([e2 / "run_e2_experiment.sh", "--algorithm-id", "ORIGINAL_MRTSP",
                              "--episode-id", "v633b-test", "--scene", "bookstore", "--output", out,
                              "--configuration", e2 / "e2_pilot_configuration.json",
                              "--source-revision", "offline", "--deployment-manifest", "offline",
                              "--real-execution-authorized"], env=env, stdout=stream, stderr=stream)
    assert (source / "cleanup_stop.log").read_text().strip() == "STOP"
    status = json.loads((out / "metric_finalization_status.json").read_text())
    assert run.returncode == status["runner_exit_code"] == 2
    assert status["episode_final_admission"] == "NOT_GRANTED"
    # Keep all other closure observations successful to isolate the exit-code veto.
    slot = root / "slot"
    slot.mkdir()
    slot_rehearsal.simulate(slot, None)
    (slot / "exit.json").write_text(json.dumps({"code": run.returncode}))
    result = slot_rehearsal.classify(slot)
    print(status, result)
    assert result["outcome"] == "HOLD" and result["reason"] == "RUNNER_FAILURE"
    (slot / "ev.blocked").touch()
    assert slot_rehearsal.classify(slot)["reason"] == "WRAPPER_BLOCKED"


if __name__ == "__main__":
    replay(*[Path(arg).resolve() for arg in sys.argv[1:]])
