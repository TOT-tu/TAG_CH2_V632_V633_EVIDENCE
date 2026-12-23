#!/usr/bin/env python3
"""Offline acceptance tests for the simplified single-episode capture gate."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "c3"))
from run_c4_1_c1_real_capture import (  # noqa: E402
    capture_window_is_valid, final_capture_status, inspect_problem,
    simplified_candidate_count_eligible,
    owned_process_alive,
    clock_is_fresh, update_clock_state,
)

HIST = Path("/home/robot/TAG_CH2_C1_FIXED_PROBLEM_VERIFY_20261115/real_bookstore_resume_02")
PROBLEM = next(HIST.glob("problem_*/"))
LAUNCHER = ROOT / "scripts" / "c4" / "run_c4_3_single_episode_capture.sh"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    launcher_text = LAUNCHER.read_text(encoding="utf-8")
    for required in (
        "--preflight", "--real-execution-authorized", "--simplified-pilot",
        "--max-exported-problems 3", "--max-navigate-goals 3",
        "--expected-explorer-revision 37db975e0ec26cba504a194b0d5dad2a22d6d012",
        "--capture-duration-s 90", "--shm-size 1g", "--network none",
        "QT_X11_NO_MITSHM=1", "NVIDIA_DRIVER_CAPABILITIES=all",
        "container_cleanup_status.json", "docker_rm_returncode",
    ):
        check(required in launcher_text, f"canonical launcher missing {required}")
    check("--network host" not in launcher_text, "host networking is not allowed")
    check("check_and_reserve_run_identity.py" in launcher_text, "run identity gate is not wired")
    print("SE-T2: PASS (canonical launcher preflight/formal contract checks)")
    with tempfile.TemporaryDirectory(prefix="tagch2-single-episode-") as td:
        root = Path(td) / "capture"
        problem = root / PROBLEM.name
        problem.parent.mkdir(parents=True)
        shutil.copytree(PROBLEM, problem)
        event = json.loads(json.dumps({
            "problem_id": json.loads((problem / "problem_manifest.json").read_text())["problem_id"],
            "export_status": "C1_FIXED_PROBLEM_CAPTURED",
            "frozen_roundtrip_verified": True,
            "freeze_elapsed_since_capture_start": 4.0,
            "export_completed_elapsed_since_capture_start": 5.0,
        }))
        (root / "capture_events.jsonl").write_text(json.dumps(event) + "\n")

        # Production inspection path: an existing strict C1 M=2 problem is
        # accepted by the simplified 2..4 range when the real exporter timing
        # fields are present.
        record = inspect_problem(
            problem, configured_planning_horizon=4, simplified_pilot=True,
            min_candidate_count=2, max_candidate_count=4)
        check(record["strict_c1_valid"], "existing strict C1 problem did not validate")
        check(record["target_m_match"], "M=2 was not accepted by simplified range")
        check(record["capture_window_match"], "valid exporter timing was rejected")
        check(record["is_strict_target"], "eligible problem was not selected")
        for count in (1, 5):
            check(not simplified_candidate_count_eligible(count), f"M={count} was incorrectly accepted")
        for count in (2, 3, 4):
            check(simplified_candidate_count_eligible(count), f"M={count} was incorrectly rejected")
        check(capture_window_is_valid(4.0, 5.0), "valid window rejected")
        check(not capture_window_is_valid(5.0, 4.0), "reversed window accepted")
        check(not capture_window_is_valid(89.0, 91.0), "out-of-window export accepted")
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.2)"])
        entry = ("benchmark", proc, None)
        check(owned_process_alive(entry), "live owned process was reported dead")
        proc.wait(timeout=2)
        check(not owned_process_alive(entry), "exited owned process was reported alive")
        clock = {"clock_previous_ns": None, "clock_last_advance_steady_ns": None}
        update_clock_state(clock, 10, 100)
        check(not clock_is_fresh(clock["clock_last_advance_steady_ns"], 100), "first clock proved progress")
        update_clock_state(clock, 20, 2050000100)
        check(clock_is_fresh(clock["clock_last_advance_steady_ns"], 2050000100), "2.05s probe lost fresh clock evidence")
        update_clock_state(clock, 20, 2051000000)
        check(clock_is_fresh(clock["clock_last_advance_steady_ns"], 4051000000) is False, "repeated clock refreshed progress")
        update_clock_state(clock, 5, 2052000000)
        check(clock["clock_last_advance_steady_ns"] is None, "clock rollback retained progress")

        # The production reservation helper rejects historical and repeated IDs
        # before Docker creation, while a fresh ID is persisted atomically.
        helper = ROOT / "scripts" / "c4" / "check_and_reserve_run_identity.py"
        with tempfile.TemporaryDirectory(prefix="tagch2-run-id-") as rid_td:
            registry = Path(rid_td) / "registry.json"
            def reserve(run_id: str, episode: str):
                return subprocess.run([
                    sys.executable, str(helper), "--run-id", run_id,
                    "--episode-id", episode, "--output", str(Path(rid_td) / episode),
                    "--registry", str(registry)], capture_output=True, text=True, check=False)
            check(reserve("43001", "duplicate-history").returncode == 1, "historical run id was accepted")
            check(reserve("43103", "ep03").returncode == 0, "fresh run id was rejected")
            check(reserve("43103", "ep03-retry").returncode == 1, "reserved run id was reused")
            registered = json.loads(registry.read_text())
            check(any(item.get("run_id") == 43103 and item.get("status") == "RESERVED" for item in registered["reservations"]), "fresh id was not persisted")

        # The post-cleanup verifier accepts only the canonical container path
        # mapping and rejects paths outside the attempt's C1 export tree.
        from importlib.util import module_from_spec, spec_from_file_location
        sys.path.insert(0, str(ROOT / "scripts" / "c4"))
        spec = spec_from_file_location("single_episode_verifier", ROOT / "scripts" / "c4" / "verify_single_episode_capture.py")
        verifier = module_from_spec(spec)
        spec.loader.exec_module(verifier)
        mapped = verifier.resolve_event_problem("/episode/attempt/c1_export/problem_demo", root)
        check(mapped == (root / "c1_export/problem_demo").resolve(), "container path mapping mismatch")
        try:
            verifier.resolve_event_problem("/episode/other/problem_demo", root)
        except ValueError:
            pass
        else:
            raise AssertionError("unsafe event path was accepted")

        # Boundary rules are evaluated by the same production predicate.
        check(final_capture_status(
            target_problem_obtained=True, started=True, stop_passed=True,
            active_nonterminal=False, limits_passed=True) ==
            "CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM", "eligible status mismatch")
        check(final_capture_status(
            target_problem_obtained=False, started=True, stop_passed=True,
            active_nonterminal=False, limits_passed=True) ==
            "NO_ELIGIBLE_CAPTURE", "zero eligible status mismatch")
        check(final_capture_status(
            target_problem_obtained=False, started=True, stop_passed=False,
            active_nonterminal=False, limits_passed=True) ==
            "SAFETY_GATE_BLOCKED", "unsafe cleanup was not blocked")
    print("C4_3_SINGLE_EPISODE_CAPTURE_TESTS: PASS")
    print("SE-T1: PASS (production clock freshness and capture eligibility predicates)")
    print("SE-T3: PASS (offline invocation gate, identity, cleanup and path-safety checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
