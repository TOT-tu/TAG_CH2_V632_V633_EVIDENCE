#!/usr/bin/env python3
"""C3 T1-T6 synthetic full-M² scheduling and diagnostic tests."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "c3"), str(ROOT / "c2"), str(Path(__file__).parent)]

import batch_attempt_contract as contract
from c3_batch_coordinator import C3BatchCoordinator, CoordinatorError, RunnerResult
from c3_c3_full_m2_action import parser
from c3_full_m2_diagnostic import build_full_m2_diagnostic, sha256
from test_c3_batch_coordinator import FakeRunner


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def expect_category(function, category: str) -> None:
    try:
        function()
    except CoordinatorError as error:
        require(error.category == category, f"wrong category: {error}")
        return
    raise RuntimeError(f"expected {category}")


class SecondH0FailureRunner(FakeRunner):
    def run(self, request_path: Path, audit_path: Path, context_dir: Path) -> RunnerResult:
        result = super().run(request_path, audit_path, context_dir)
        request = contract.strict_json(request_path)
        if request["attempt_sequence"] == 1:
            audit = contract.strict_json(audit_path)
            audit["restore"]["second_equal_h0"] = False
            audit_path.write_bytes(contract.evidence_json_bytes(audit))
        return result


class SecondProofSourceFailureRunner(FakeRunner):
    def run(self, request_path: Path, audit_path: Path, context_dir: Path) -> RunnerResult:
        result = super().run(request_path, audit_path, context_dir)
        request = contract.strict_json(request_path)
        if request["attempt_sequence"] == 1:
            return RunnerResult(result.returncode, result.audit_path,
                                {"invalid_execution_source": True})
        return result


def coordinator(problem: Path, context: Path, root: Path, runner: FakeRunner,
                suffix: str) -> C3BatchCoordinator:
    return C3BatchCoordinator.create_new(
        problem, context, root, runner, f"123e4567-e89b-42d3-a456-42661417{suffix}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--problem", type=Path, required=True)
    ap.add_argument("--context", type=Path, required=True)
    args = ap.parse_args()
    results = {}
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_full_m2_") as temporary:
        root = Path(temporary)

        run1 = FakeRunner()
        c1 = coordinator(args.problem, args.context, root / "t1", run1, "7001")
        state1 = c1.run(max_relations=None)
        edges = [(call["request"]["source_node_id"], call["request"]["target_node_id"])
                 for call in run1.calls]
        require(edges == [(0, 1), (0, 2), (1, 2), (2, 1)] and
                state1["committed_attempt_count"] == 4 and state1["completed"] and
                not state1["recovery_required"], "T1 full M2 did not complete")
        results["T1"] = "PASS"; print("PASS T1_full_four_relation_synthetic_schedule")

        run2 = FakeRunner({1: "NO_VALID_PATH", 2: "TIMEOUT"})
        c2 = coordinator(args.problem, args.context, root / "t2", run2, "7002")
        state2 = c2.run(max_relations=None)
        diagnostic2 = build_full_m2_diagnostic(c2.batch_dir, "a" * 40, 1.25, False)
        statuses = [item["effective_query_status"] for item in diagnostic2["relation_results"]]
        costs = [item["reference_cost"] for item in diagnostic2["relation_results"]]
        require(state2["completed"] and statuses == ["SUCCESS", "NO_VALID_PATH", "TIMEOUT", "SUCCESS"]
                and costs[0] == 1.25 and costs[1:3] == [None, None] and costs[3] == 1.25,
                "T2 trusted mixed results invalid")
        results["T2"] = "PASS"; print("PASS T2_success_no_path_timeout_mixed")

        run3 = SecondH0FailureRunner()
        c3 = coordinator(args.problem, args.context, root / "t3", run3, "7003")
        expect_category(lambda: c3.run(max_relations=None), "H0_RESTORE_FAILED")
        state3 = contract.validate_batch(c3.batch_dir)
        diagnostic3 = build_full_m2_diagnostic(c3.batch_dir, "a" * 40, None, False)
        require(len(run3.calls) == 2 and state3["committed_attempt_count"] == 1 and
                state3["recovery_required"] and
                list(state3["relation_states"].values()).count("NOT_QUERIED") == 2 and
                diagnostic3["attempted_relation_count"] == 2 and
                diagnostic3["action_submission_count"] == 2 and
                diagnostic3["committed_relation_count"] == 1 and
                diagnostic3["not_queried_count"] == 2,
                "T3 did not stop after second H0 failure")
        results["T3"] = "PASS"; print("PASS T3_second_relation_h0_failure_stops_following")

        run4 = SecondProofSourceFailureRunner()
        c4 = coordinator(args.problem, args.context, root / "t4", run4, "7004")
        expect_category(lambda: c4.run(max_relations=None), "EXECUTION_SOURCE_UNVERIFIED")
        state4 = contract.validate_batch(c4.batch_dir)
        diagnostic4 = build_full_m2_diagnostic(c4.batch_dir, "a" * 40, None, False)
        require(len(run4.calls) == 2 and state4["committed_attempt_count"] == 1 and
                state4["recovery_required"] and
                list(state4["relation_states"].values()).count("NOT_QUERIED") == 2 and
                diagnostic4["attempted_relation_count"] == 2 and
                diagnostic4["action_submission_count"] == 2,
                "T4 did not stop after second proof-source failure")
        results["T4"] = "PASS"; print("PASS T4_second_relation_proof_failure_stops_following")

        plan = contract.create_batch_plan(
            args.problem, args.context, "123e4567-e89b-42d3-a456-426614177005")
        require(plan["node_count"] == 3 and plan["legal_relation_count"] == 4 and
                [(item["source_node_id"], item["target_node_id"], item["planned_sequence"] + 1)
                 for item in plan["ordered_relations"]] ==
                [(0, 1, 1), (0, 2, 2), (1, 2, 3), (2, 1, 4)] and
                len({item["relation_identity"] for item in plan["ordered_relations"]}) == 4,
                "T5 directed identities/query IDs invalid")
        source = (ROOT / "c3" / "c3_c3_full_m2_action.py").read_text()
        require(source.count("run_coordinator_after_prepare(") == 2 and
                '"attempt_id": request["attempt_id"]' not in source and
                parser().parse_args(["--problem", "/p", "--output", "/o", "--probe", "/x",
                    "--expected-probe-sha", "0", "--algorithm-repo", "/a",
                    "--algorithm-sha", "1", "--frontier-repo", "/f",
                    "--frontier-sha", "2", "--deployment-image-id", "3",
                    "--passive-probe", "/y", "--expected-passive-probe-sha", "4"]).execute_full_m2 is False,
                "T5 full execution entry is not safely bounded")
        results["T5"] = "PASS"; print("PASS T5_direction_query_identity_and_safe_default")

        require(diagnostic2["diagnostic_only"] and not diagnostic2["formal_reference_matrix"] and
                not diagnostic2["l3_granted"] and diagnostic2["action_submission_count"] == 4 and
                diagnostic2["committed_relation_count"] == 4 and
                diagnostic2["valid_finite_reference_cost_count"] == 2 and
                diagnostic2["no_valid_path_count"] == diagnostic2["timeout_count"] == 1 and
                diagnostic2["relation_results"] == sorted(
                    diagnostic2["relation_results"],
                    key=lambda item: (item["source_node_id"], item["target_node_id"])),
                "T6 diagnostic counts/order invalid")
        for item in diagnostic2["relation_results"]:
            attempt = c2.batch_dir / "attempts" / item["attempt_id"]
            require(item["request_sha256"] == sha256(attempt / "controlled_request.json") and
                    item["audit_sha256"] == sha256(attempt / "controlled_query_audit.json"),
                    "T6 diagnostic SHA mismatch")
        results["T6"] = "PASS"; print("PASS T6_diagnostic_values_status_and_sha")

    print(json.dumps({"task_id": "TAG_CH2-C3-2-2-C3", "status": "PASS",
                      "evidence_type": "SYNTHETIC_TEST", "results": results,
                      "real_action_submitted": False, "l3_granted": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
