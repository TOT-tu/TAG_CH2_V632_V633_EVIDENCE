#!/usr/bin/env python3
"""C3-2.2-C1 T5-T7 coordinator relation-limit tests."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "c3"), str(Path(__file__).parent)]

import batch_attempt_contract as contract
from c3_batch_coordinator import C3BatchCoordinator, CoordinatorError
from test_c3_batch_coordinator import FakeRunner, new_coordinator, require


def expect_category(fn, category: str, label: str) -> None:
    try:
        fn()
    except CoordinatorError as error:
        require(error.category == category, f"{label}: wrong category {error}")
    else:
        raise RuntimeError(f"{label}: unexpectedly accepted")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_c1_limits_") as temporary:
        root = Path(temporary)

        runner1 = FakeRunner()
        one = new_coordinator(args.problem, args.context, root / "one", runner1, 301)
        result1 = one.run(max_relations=1)
        states1 = list(result1["relation_states"].values())
        events1 = [item["event_type"] for item in contract._load_events(one.batch_dir)]
        replay1 = contract.replay_events(one.plan, contract._load_events(one.batch_dir))
        require(len(runner1.calls) == 1 and result1["committed_attempt_count"] == 1 and
                replay1["stopped"] and not result1["completed"] and
                not result1["recovery_required"] and states1.count("COMMITTED") == 1 and
                states1.count("NOT_QUERIED") == 3 and events1[-1] == "BATCH_STOPPED" and
                "BATCH_COMPLETED" not in events1,
                "T5 one-relation state contract")
        expect_category(lambda: C3BatchCoordinator(
            args.problem, args.context, one.batch_dir, runner1).run(max_relations=1),
            "BATCH_NOT_FRESH", "T5 no resume")
        require(len(runner1.calls) == 1, "T5 resumed a stopped batch")
        print("PASS T5_single_relation_limit_stopped_not_completed")

        runner2 = FakeRunner()
        two = new_coordinator(args.problem, args.context, root / "two", runner2, 302)
        result2 = two.run(max_relations=2)
        states2 = list(result2["relation_states"].values())
        replay2 = contract.replay_events(two.plan, contract._load_events(two.batch_dir))
        require([call["request"]["attempt_sequence"] for call in runner2.calls] == [0, 1] and
                len({call["request"]["attempt_id"] for call in runner2.calls}) == 2 and
                result2["committed_attempt_count"] == 2 and replay2["stopped"] and
                not result2["completed"] and not result2["recovery_required"] and
                states2.count("COMMITTED") == 2 and states2.count("NOT_QUERIED") == 2,
                "T6 two-relation state/order contract")
        failing_runner = FakeRunner(mode="restore_failure")
        failing = new_coordinator(args.problem, args.context, root / "two_failure", failing_runner, 303)
        expect_category(lambda: failing.run(max_relations=2), "H0_RESTORE_FAILED", "T6 failure priority")
        require(len(failing_runner.calls) == 1 and
                contract.validate_batch(failing.batch_dir)["recovery_required"],
                "T6 executed a second relation after first-relation failure")
        print("PASS T6_two_relation_limit_and_failure_priority")

        for suffix, invalid in enumerate((0, -1, 5, True, 1.5), start=310):
            runner = FakeRunner()
            coordinator = new_coordinator(
                args.problem, args.context, root / f"invalid_{suffix}", runner, suffix)
            expect_category(lambda coordinator=coordinator, invalid=invalid:
                            coordinator.run(max_relations=invalid),
                            "INVALID_RELATION_LIMIT", f"T7 invalid {invalid!r}")
            require(not runner.calls and
                    [item["event_type"] for item in contract._load_events(coordinator.batch_dir)] ==
                        ["BATCH_CREATED"],
                    f"T7 invalid limit modified ledger: {invalid!r}")
        full_runner = FakeRunner()
        full = new_coordinator(args.problem, args.context, root / "full", full_runner, 320)
        full_result = full.run(max_relations=4)
        require(full_result["completed"] and full_result["committed_attempt_count"] == 4 and
                len(full_runner.calls) == 4, "T7 explicit full M² limit changed completion")
        print("PASS T7_invalid_limits_and_full_M2_compatibility")

    print(json.dumps({"status": "PASS", "evidence_type": "SYNTHETIC_TEST",
                      "T5": "PASS", "T6": "PASS", "T7": "PASS",
                      "real_action_submitted": False, "real_ros_verified": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
