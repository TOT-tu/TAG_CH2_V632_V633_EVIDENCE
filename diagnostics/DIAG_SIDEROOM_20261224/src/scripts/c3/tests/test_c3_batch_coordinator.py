#!/usr/bin/env python3
"""C3-2.2-B T1-T8 offline coordinator tests with an injected FakeRunner."""
from __future__ import annotations

import argparse
import copy
import json
import math
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "c3"))
import batch_attempt_contract as contract
from batch_attempt_contract import ContractError
from c3_batch_coordinator import C3BatchCoordinator, CoordinatorError, RunnerResult


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def expect_category(fn, category: str, label: str) -> CoordinatorError:
    try:
        fn()
    except CoordinatorError as error:
        require(error.category == category, f"{label}: wrong category {error}")
        return error
    raise RuntimeError(f"{label}: unexpectedly accepted")


class FakeRunner:
    def __init__(self, statuses: dict[int, str] | None = None, mode: str = "normal"):
        self.statuses = statuses or {}
        self.mode = mode
        self.calls: list[dict] = []

    @staticmethod
    def _action(status: str) -> dict:
        if status == "SUCCESS":
            terminal, code, locked, cleanup, confirmed, reference = "SUCCEEDED", 0, False, 0, True, 1.25
        elif status == "NO_VALID_PATH":
            terminal, code, locked, cleanup, confirmed, reference = "ABORTED", 208, False, 0, True, None
        elif status == "TIMEOUT":
            terminal, code, locked, cleanup, confirmed, reference = "ABORTED", 207, False, 0, True, None
        else:
            raise RuntimeError("unsupported FakeRunner status")
        return {
            "source": "CONTROLLED_REFERENCE", "submission": "SUBMITTED",
            "observed_action_terminal": terminal, "observed_planner_error_code": code,
            "timeout_locked": locked, "effective_query_status": status,
            "goal_sent": True, "goal_accepted": True,
            "action_terminal_confirmed": confirmed, "cleanup_status": cleanup,
            "cancel_requested": False, "cancel_response_received": False,
            "cancel_response_accepted": False, "reference_cost": reference,
            "query_validity": (
                "L2_QUERY_VALID" if status == "SUCCESS" else "L2_BASELINE_VERIFIED"),
            "status": status, "cleanup": cleanup,
        }

    def run(self, request_path: Path, audit_path: Path, context_dir: Path) -> RunnerResult:
        request = contract.strict_json(request_path)
        self.calls.append({"request": copy.deepcopy(request), "request_sha": contract.sha_bytes(request_path.read_bytes())})
        if self.mode == "interrupt":
            raise RuntimeError("injected runner interruption")
        status = self.statuses.get(request["attempt_sequence"], "SUCCESS")
        action = self._action(status)
        if self.mode == "cleanup_unconfirmed":
            action.update(observed_action_terminal=None, observed_planner_error_code=None,
                          timeout_locked=True, effective_query_status="TIMEOUT",
                          action_terminal_confirmed=False, cleanup_status=4, cleanup=4,
                          query_validity="L2_BASELINE_VERIFIED", reference_cost=None)
        elif self.mode in ("invalid_no_path_qualification", "invalid_timeout_qualification"):
            action["query_validity"] = "REFERENCE_DATA_INVALID"
        elif self.mode == "negative_success_cost":
            action["reference_cost"] = -1.0
        elif self.mode == "zero_success_cost":
            action["reference_cost"] = 0.0
        elif self.mode == "nan_success_cost":
            action["reference_cost"] = math.nan
        elif self.mode == "infinite_success_cost":
            action["reference_cost"] = math.inf
        audit = {
            "c3_attempt_binding_schema": request["c3_attempt_binding_schema"],
            "batch_id": request["batch_id"], "problem_id": request["problem_id"],
            "reference_context_id": request["reference_context_id"],
            "relation_index": request["relation_index"],
            "source_node_id": request["source_node_id"], "target_node_id": request["target_node_id"],
            "relation_identity": request["relation_identity"],
            "attempt_sequence": request["attempt_sequence"], "attempt_id": request["attempt_id"],
            "query_id": request["query_id"], "status": "PASS", "submission_count": 1,
            "baseline_before_submit": {"equal": True},
            "post_query_costmap": {"mutation_classification": "NO_CHANGE",
                                   "changed_cell_count": 0, "changed_indices": []},
            "restore": {"first_equal_h0": True, "second_equal_h0": self.mode != "restore_failure"},
            "action": action,
        }
        payload = contract.evidence_json_bytes(audit)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(audit_path, flags, 0o600)
        try:
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(payload); stream.flush(); os.fsync(stream.fileno())
        finally:
            os.close(fd)
        contract.fsync_dir(audit_path.parent)
        return RunnerResult(0, audit_path)


class TamperingCoordinator(C3BatchCoordinator):
    def _after_request_persisted(self, request_path: Path) -> None:
        value = contract.strict_json(request_path)
        value["start"]["x"] += 1.0
        request_path.write_bytes(contract.evidence_json_bytes(value))


class SlowRunner(FakeRunner):
    def __init__(self, started):
        super().__init__()
        self.started = started

    def run(self, request_path: Path, audit_path: Path, context_dir: Path) -> RunnerResult:
        self.started.set()
        time.sleep(0.6)
        return super().run(request_path, audit_path, context_dir)


def lock_worker(problem: str, context: str, batch: str, queue, started, slow: bool) -> None:
    runner = SlowRunner(started) if slow else FakeRunner()
    try:
        result = C3BatchCoordinator(Path(problem), Path(context), Path(batch), runner).run()
        queue.put(("PASS", result["committed_attempt_count"]))
    except CoordinatorError as error:
        queue.put((error.category, 0))


def new_coordinator(problem: Path, context: Path, root: Path, runner: FakeRunner,
                    suffix: int) -> C3BatchCoordinator:
    batch_id = f"123e4567-e89b-42d3-a456-426614174{suffix:03d}"
    return C3BatchCoordinator.create_new(problem, context, root, runner, batch_id)


def require_rejected_attempt(coordinator: C3BatchCoordinator, runner: FakeRunner,
                             audit_expected: bool, label: str) -> dict | None:
    state = contract.validate_batch(coordinator.batch_dir)
    require(len(runner.calls) == 1 and state["recovery_required"] and
            state["committed_attempt_count"] == 0 and
            list(state["relation_states"].values()).count("RECOVERY_REQUIRED") == 1 and
            list(state["relation_states"].values()).count("NOT_QUERIED") == 3,
            f"{label}: invalid relationship state")
    attempt_id = runner.calls[0]["request"]["attempt_id"]
    audit_path = coordinator.batch_dir / "work" / attempt_id / "controlled_query_audit.json"
    require(audit_path.exists() is audit_expected and
            not (coordinator.batch_dir / "attempts" / attempt_id).exists(),
            f"{label}: audit/attempt retention mismatch")
    call_count = len(runner.calls)
    expect_category(C3BatchCoordinator(
        coordinator.problem_dir, coordinator.context_dir, coordinator.batch_dir, runner).run,
        "BATCH_NOT_FRESH", label + " automatic retry")
    require(len(runner.calls) == call_count, f"{label}: automatically retried")
    return contract.strict_json(audit_path) if audit_expected else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_2_2_b_") as temporary:
        root = Path(temporary)

        # T1: all four distinct M² edges execute and commit in planned order.
        runner1 = FakeRunner()
        coordinator1 = new_coordinator(args.problem, args.context, root / "t1", runner1, 101)
        result1 = coordinator1.run()
        edges = [(call["request"]["source_node_id"], call["request"]["target_node_id"])
                 for call in runner1.calls]
        require(edges == [(0, 1), (0, 2), (1, 2), (2, 1)], f"T1 wrong M² order: {edges}")
        attempts = sorted((coordinator1.batch_dir / "attempts").iterdir())
        require(result1["completed"] and not result1["recovery_required"] and
                result1["committed_attempt_count"] == 4 and len(attempts) == 4,
                "T1 batch did not complete")
        ids = {call["request"]["attempt_id"] for call in runner1.calls}
        queries = {call["request"]["query_id"] for call in runner1.calls}
        require(len(ids) == len(queries) == 4 and queries == {1, 2, 3, 4}, "T1 IDs reused")
        for call in runner1.calls:
            attempt = coordinator1.batch_dir / "attempts" / call["request"]["attempt_id"]
            manifest = contract.strict_json(attempt / "attempt_manifest.json")
            work_request = coordinator1.batch_dir / "work" / call["request"]["attempt_id"] / "controlled_request.json"
            require(work_request.read_bytes() == (attempt / "controlled_request.json").read_bytes() and
                    manifest["request_sha256"] == call["request_sha"] and
                    manifest["evidence_type"] == "SYNTHETIC_TEST",
                    "T1 original request bytes or evidence boundary changed")
        event_types = [event["event_type"] for event in contract._load_events(coordinator1.batch_dir)]
        expected_events = ["BATCH_CREATED"] + [item for _ in range(4) for item in
            ("QUERY_INTENT", "QUERY_SUBMISSION_OBSERVED", "ATTEMPT_COMMITTED")] + [
            "BATCH_STOPPED", "BATCH_COMPLETED"]
        require(event_types == expected_events and contract.validate_batch(coordinator1.batch_dir)["status"] == "PASS",
                "T1 ledger/attempt correspondence")
        print("PASS T1_complete_M2_serial_batch")

        # T2: qualified NO_VALID_PATH is committed without a reference cost.
        runner2 = FakeRunner({1: "NO_VALID_PATH", 2: "TIMEOUT"})
        coordinator2 = new_coordinator(args.problem, args.context, root / "t2", runner2, 102)
        result2 = coordinator2.run()
        no_path_id = runner2.calls[1]["request"]["attempt_id"]
        no_path_audit = contract.strict_json(
            coordinator2.batch_dir / "attempts" / no_path_id / "controlled_query_audit.json")
        timeout_id = runner2.calls[2]["request"]["attempt_id"]
        timeout_audit = contract.strict_json(
            coordinator2.batch_dir / "attempts" / timeout_id / "controlled_query_audit.json")
        require(result2["completed"] and no_path_audit["action"]["effective_query_status"] == "NO_VALID_PATH" and
                no_path_audit["action"]["reference_cost"] is None and
                timeout_audit["action"]["effective_query_status"] == "TIMEOUT" and
                timeout_audit["action"]["reference_cost"] is None,
                "T2 trustworthy failed results were not safely committed")
        print("PASS T2_success_and_no_valid_path_mix")
        print("PASS F1-P1_trusted_no_valid_path")
        print("PASS F1-P2_trusted_planner_timeout")
        print("PASS F2-P1_positive_success_cost")

        # F1: REFERENCE_DATA_INVALID is diagnostic, never a trusted failed attempt.
        runner_f1_n1 = FakeRunner({0: "NO_VALID_PATH"}, mode="invalid_no_path_qualification")
        coordinator_f1_n1 = new_coordinator(
            args.problem, args.context, root / "f1_n1", runner_f1_n1, 201)
        expect_category(coordinator_f1_n1.run, "FAILED_RESULT_NOT_TRUSTED", "F1-N1 NO_VALID_PATH")
        audit_f1_n1 = require_rejected_attempt(
            coordinator_f1_n1, runner_f1_n1, True, "F1-N1")
        require(audit_f1_n1["action"]["query_validity"] == "REFERENCE_DATA_INVALID" and
                audit_f1_n1["action"]["reference_cost"] is None,
                "F1-N1 raw invalid audit was altered")
        print("PASS F1-N1_reject_untrusted_no_valid_path")

        runner_f1_n2 = FakeRunner({0: "TIMEOUT"}, mode="invalid_timeout_qualification")
        coordinator_f1_n2 = new_coordinator(
            args.problem, args.context, root / "f1_n2", runner_f1_n2, 202)
        expect_category(coordinator_f1_n2.run, "FAILED_RESULT_NOT_TRUSTED", "F1-N2 TIMEOUT")
        audit_f1_n2 = require_rejected_attempt(
            coordinator_f1_n2, runner_f1_n2, True, "F1-N2")
        require(audit_f1_n2["action"]["query_validity"] == "REFERENCE_DATA_INVALID" and
                audit_f1_n2["action"]["observed_planner_error_code"] == 207,
                "F1-N2 raw invalid audit was altered")
        print("PASS F1-N2_reject_untrusted_timeout")

        # F2: SUCCESS cost is finite, non-boolean, and non-negative; zero is legal.
        runner_f2_n1 = FakeRunner(mode="negative_success_cost")
        coordinator_f2_n1 = new_coordinator(
            args.problem, args.context, root / "f2_n1", runner_f2_n1, 203)
        expect_category(coordinator_f2_n1.run, "SUCCESS_EVIDENCE_INVALID", "F2-N1 negative cost")
        audit_f2_n1 = require_rejected_attempt(
            coordinator_f2_n1, runner_f2_n1, True, "F2-N1")
        require(audit_f2_n1["action"]["reference_cost"] == -1.0,
                "F2-N1 raw negative audit was altered")
        print("PASS F2-N1_reject_negative_success_cost")

        for suffix, mode in ((204, "nan_success_cost"), (205, "infinite_success_cost")):
            runner_nonfinite = FakeRunner(mode=mode)
            coordinator_nonfinite = new_coordinator(
                args.problem, args.context, root / mode, runner_nonfinite, suffix)
            error_nonfinite = expect_category(
                coordinator_nonfinite.run, "COORDINATOR_FAILURE", "F2-N2 " + mode)
            require("evidence is not finite JSON" in str(error_nonfinite),
                    "F2-N2 strict JSON rejection reason")
            require_rejected_attempt(
                coordinator_nonfinite, runner_nonfinite, False, "F2-N2 " + mode)
        print("PASS F2-N2_reject_nan_and_infinity")

        runner_f2_p2 = FakeRunner(mode="zero_success_cost")
        coordinator_f2_p2 = new_coordinator(
            args.problem, args.context, root / "f2_p2", runner_f2_p2, 206)
        result_f2_p2 = coordinator_f2_p2.run()
        require(result_f2_p2["completed"] and result_f2_p2["committed_attempt_count"] == 4,
                "F2-P2 zero cost batch did not complete")
        for call in runner_f2_p2.calls:
            audit = contract.strict_json(coordinator_f2_p2.batch_dir / "attempts" /
                call["request"]["attempt_id"] / "controlled_query_audit.json")
            require(audit["action"]["reference_cost"] == 0.0,
                    "F2-P2 zero cost was not retained")
        print("PASS F2-P2_zero_success_cost")

        # T3: two real processes compete for the same flock; only one executes.
        seed = new_coordinator(args.problem, args.context, root / "t3", FakeRunner(), 103)
        queue = multiprocessing.Queue(); started = multiprocessing.Event()
        first = multiprocessing.Process(target=lock_worker, args=(str(args.problem), str(args.context),
            str(seed.batch_dir), queue, started, True))
        first.start(); require(started.wait(10), "T3 slow runner did not start")
        second = multiprocessing.Process(target=lock_worker, args=(str(args.problem), str(args.context),
            str(seed.batch_dir), queue, started, False))
        second.start(); first.join(30); second.join(30)
        require(first.exitcode == second.exitcode == 0, "T3 worker process failed")
        outcomes = sorted([queue.get(timeout=2), queue.get(timeout=2)])
        require(outcomes == [("BATCH_LOCK_BUSY", 0), ("PASS", 4)], f"T3 lock outcomes: {outcomes}")
        print("PASS T3_cross_process_single_writer_lock")

        # T4: persisted request tampering occurs before QUERY_INTENT and never reaches the runner.
        runner4 = FakeRunner(); base4 = new_coordinator(args.problem, args.context, root / "t4", runner4, 104)
        coordinator4 = TamperingCoordinator(args.problem, args.context, base4.batch_dir, runner4)
        expect_category(coordinator4.run, "REQUEST_SHA_CHANGED", "T4 request tamper")
        state4 = contract.validate_batch(coordinator4.batch_dir)
        require(not runner4.calls and state4["status"] == "PASS" and not state4["completed"] and
                set(state4["relation_states"].values()) == {"NOT_QUERIED"}, "T4 unsafe pre-intent handling")
        print("PASS T4_pre_query_request_tamper")

        # T5: H0 restore failure stops after the current submitted intent.
        runner5 = FakeRunner(mode="restore_failure")
        coordinator5 = new_coordinator(args.problem, args.context, root / "t5", runner5, 105)
        expect_category(coordinator5.run, "H0_RESTORE_FAILED", "T5 restore failure")
        state5 = contract.validate_batch(coordinator5.batch_dir)
        require(len(runner5.calls) == 1 and state5["recovery_required"] and
                state5["committed_attempt_count"] == 0, "T5 continued after restore failure")
        print("PASS T5_restore_failure_stops_batch")

        # T6: cleanup/terminal evidence cannot become a trusted attempt.
        runner6 = FakeRunner(mode="cleanup_unconfirmed")
        coordinator6 = new_coordinator(args.problem, args.context, root / "t6", runner6, 106)
        error6 = expect_category(coordinator6.run, "ATTEMPT_CONTRACT_INVALID", "T6 cleanup unconfirmed")
        require("terminal evidence is incomplete" in str(error6) and
                contract.validate_batch(coordinator6.batch_dir)["recovery_required"],
                "T6 cleanup evidence was trusted")
        print("PASS T6_cleanup_unconfirmed_rejected")

        # T7: interruption after durable QUERY_INTENT is retained and never retried.
        runner7 = FakeRunner(mode="interrupt")
        coordinator7 = new_coordinator(args.problem, args.context, root / "t7", runner7, 107)
        expect_category(coordinator7.run, "COORDINATOR_FAILURE", "T7 runner interruption")
        state7 = contract.validate_batch(coordinator7.batch_dir)
        require(state7["recovery_required"] and len(runner7.calls) == 1 and
                any(event["event_type"] == "QUERY_INTENT" for event in contract._load_events(coordinator7.batch_dir)),
                "T7 intent or recovery state was lost")
        expect_category(C3BatchCoordinator(args.problem, args.context, coordinator7.batch_dir, runner7).run,
                        "BATCH_NOT_FRESH", "T7 automatic retry")
        require(len(runner7.calls) == 1, "T7 automatically retried")
        print("PASS T7_interruption_requires_recovery")

        # T8: published directory without ledger commit is an immutable orphan.
        runner8 = FakeRunner(); coordinator8 = new_coordinator(args.problem, args.context, root / "t8", runner8, 108)
        original_append = contract.append_event
        def interrupt_commit(batch_dir, event_type, attempt_id=None, relation_identity=None):
            if event_type == "ATTEMPT_COMMITTED":
                raise ContractError("injected post-publish ledger interruption")
            return original_append(batch_dir, event_type, attempt_id, relation_identity)
        contract.append_event = interrupt_commit
        try:
            expect_category(coordinator8.run, "ATTEMPT_PUBLISH_FAILED", "T8 post-publish interruption")
        finally:
            contract.append_event = original_append
        state8 = contract.validate_batch(coordinator8.batch_dir)
        require(state8["status"] == "RECOVERY_REQUIRED" and len(state8["orphan_published_attempt_ids"]) == 1 and
                (coordinator8.batch_dir / "attempts" / state8["orphan_published_attempt_ids"][0]).is_dir(),
                "T8 orphan attempt was not retained")
        print("PASS T8_published_attempt_without_ledger_commit")

    print(json.dumps({"status": "PASS", "evidence_type": "SYNTHETIC_TEST",
                      **{f"T{i}": "PASS" for i in range(1, 9)},
                      "F1": "PASS", "F2": "PASS",
                      "qualification": "C3_2_2_B_OFFLINE_COORDINATOR_READY",
                      "real_ros_verified": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
