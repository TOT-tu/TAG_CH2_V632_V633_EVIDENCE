#!/usr/bin/env python3
"""T1-T13 for TAG_CH2-C3-3-A using the real Batch only through read-only/copies."""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "c3"), str(ROOT / "c2"), str(ROOT / "verification")]

import batch_attempt_contract as contract
from c3_controlled_request_adapter import validate_c3_bound_request
from c3_formal_batch_cost import (
    EXECUTION_SOURCE_SHA, FormalBatchError, compare_independent_success,
    evaluate_action, sha256_bytes, verify_formal_batch,
)
from c1_problem_reader import plain, read_c1_problem


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def mutate(path: Path, callback) -> None:
    value = json.loads(path.read_text())
    callback(value)
    write_json(path, value)


def expect_formal_failure(args, evidence: Path, category: str) -> None:
    context = evidence / "run/environment/contexts" / f"reference_context_{args.context_id}"
    try:
        verify_formal_batch(args.problem, context, evidence, args.batch_id,
                            args.algorithm_repo, args.probe, args.verification_sha)
    except FormalBatchError as error:
        require(error.category == category or category in str(error),
                f"expected {category}, got {error.category}: {error}")
    else:
        raise RuntimeError(f"expected formal failure {category}")


def first_attempt(evidence: Path, batch_id: str) -> Path:
    root = evidence / "run/batches" / f"batch_{batch_id}" / "attempts"
    return sorted(path for path in root.iterdir() if path.is_dir())[0]


def inputs(attempt: Path) -> tuple[dict, dict, dict]:
    manifest = json.loads((attempt / "attempt_manifest.json").read_text())
    request = json.loads((attempt / "controlled_request.json").read_text())
    audit = json.loads((attempt / "controlled_query_audit.json").read_text())
    return manifest, request, audit


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["PYTHONPYCACHEPREFIX"] = "/tmp/tag_ch2_c3_3_a_pycache"
    return subprocess.run(command, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, check=False, env=environment)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--context-id", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--algorithm-repo", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--verification-sha", required=True)
    parser.add_argument("--t13-log", type=Path, required=True,
                        help="current-source host-Python run_c3_1_checks.sh log")
    args = parser.parse_args()
    records: list[dict] = []

    def passed(name: str, assertion: str) -> None:
        records.append({"test": name, "status": "PASS", "assertion": assertion})

    # T1: the exact real Batch is accepted and all four costs are recomputed.
    result = verify_formal_batch(args.problem, args.context, args.evidence, args.batch_id,
                                 args.algorithm_repo, args.probe, args.verification_sha)
    require(result["status"] == "C3_3_A_FORMAL_BATCH_COST_RECOMPUTED" and
            len(result["relations"]) == 4 and
            all(item["cost_comparison_pass"] for item in result["relations"]), "T1")
    passed("T1", "specified real four-relation Batch and all independent costs")

    problem = read_c1_problem(args.problem)
    config = plain(problem.loaded["configuration"]["values"])
    _, original_request, original_audit = inputs(first_attempt(args.evidence, args.batch_id))

    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_3_a_") as temporary:
        temp = Path(temporary)

        # T2: immutable bytes reject path mutation; direct calculation catches it without SHA.
        altered = temp / "t2"; shutil.copytree(args.evidence, altered)
        audit_path = first_attempt(altered, args.batch_id) / "controlled_query_audit.json"
        mutate(audit_path, lambda value: value["action"]["raw_path"][1].update(x=999.0))
        expect_formal_failure(args, altered, "BATCH_CONTRACT_INVALID")
        action = copy.deepcopy(original_audit["action"]); action["raw_path"][1]["x"] += 0.5
        try: compare_independent_success(original_request, action, config)
        except FormalBatchError as error: require(error.category == "INDEPENDENT_COST_MISMATCH", "T2 direct")
        else: raise RuntimeError("T2 direct numeric mutation accepted")
        passed("T2", "raw SHA binding and direct path geometry comparison")

        # T3: immutable bytes and direct saved-cost comparison both reject mutation.
        altered = temp / "t3"; shutil.copytree(args.evidence, altered)
        audit_path = first_attempt(altered, args.batch_id) / "controlled_query_audit.json"
        mutate(audit_path, lambda value: value["action"].update(reference_cost=999.0))
        expect_formal_failure(args, altered, "BATCH_CONTRACT_INVALID")
        action = copy.deepcopy(original_audit["action"]); action["reference_cost"] += 0.25
        try: compare_independent_success(original_request, action, config)
        except FormalBatchError as error: require(error.category == "INDEPENDENT_COST_MISMATCH", "T3 direct")
        else: raise RuntimeError("T3 direct reported cost mutation accepted")
        passed("T3", "raw SHA binding and direct recomputed/reported cost comparison")

        # T4: production frozen-request validator rejects endpoint/gain changes.
        plan = json.loads((args.evidence / "run/batches" / f"batch_{args.batch_id}" /
                           "batch_manifest.json").read_text())
        for field in ("endpoint", "gain"):
            changed = copy.deepcopy(original_request)
            if field == "endpoint": changed["goal"]["x"] += 0.25
            else: changed["target_information_gain"] += 1.0
            try: validate_c3_bound_request(plan, changed, args.problem, args.context)
            except Exception as error: require("frozen field mismatch" in str(error), f"T4 {field}")
            else: raise RuntimeError(f"T4 {field} accepted")
        passed("T4", "production C1 frozen request binding rejects endpoint/gain mutation")

        # T5: Batch Context identity mutation is rejected against strict C1/C2.
        altered = temp / "t5"; shutil.copytree(args.evidence, altered)
        manifest = altered / "run/batches" / f"batch_{args.batch_id}" / "batch_manifest.json"
        mutate(manifest, lambda value: value.update(reference_context_id="0" * 64))
        expect_formal_failure(args, altered, "BATCH_CONTRACT_INVALID")
        passed("T5", "Batch/Context strict source identity")

        # T6: Proof bytes and qualification SHA are immutable/bound.
        altered = temp / "t6"; shutil.copytree(args.evidence, altered)
        proof = first_attempt(altered, args.batch_id) / "execution_proof.json"
        mutate(proof, lambda value: value.update(pre_query_qualification_sha256="0" * 64))
        expect_formal_failure(args, altered, "BATCH_CONTRACT_INVALID")
        passed("T6", "Proof SHA and qualification binding")

        # T7: missing committed Attempt is rejected.
        altered = temp / "t7"; shutil.copytree(args.evidence, altered)
        shutil.rmtree(first_attempt(altered, args.batch_id))
        expect_formal_failure(args, altered, "BATCH_CONTRACT_INVALID")
        passed("T7", "ledger M² coverage rejects missing Attempt")

        # T8: copied/reused Attempt cannot become another immutable relation.
        altered = temp / "t8"; shutil.copytree(args.evidence, altered)
        attempt = first_attempt(altered, args.batch_id)
        shutil.copytree(attempt, attempt.parent / ("f" * 64))
        expect_formal_failure(args, altered, "BATCH_CONTRACT_INVALID")
        passed("T8", "orphan/copy and relation identity uniqueness")

        # T9: production attempt contract rejects SUCCESS with Planner error 208.
        manifest_value, request_value, audit_value = inputs(first_attempt(args.evidence, args.batch_id))
        proof_value = json.loads((first_attempt(args.evidence, args.batch_id) / "execution_proof.json").read_text())
        audit_value["action"]["observed_planner_error_code"] = 208
        audit_bytes = contract.evidence_json_bytes(audit_value)
        manifest_value["audit_sha256"] = sha256_bytes(audit_bytes)
        proof_value["audit_sha256"] = manifest_value["audit_sha256"]
        proof_bytes = contract.evidence_json_bytes(proof_value)
        manifest_value["execution_proof_sha256"] = sha256_bytes(proof_bytes)
        try:
            contract.validate_attempt_contract(
                manifest_value, request_value, audit_value,
                contract.evidence_json_bytes(request_value), audit_bytes,
                proof_value, proof_bytes)
        except Exception as error: require("SUCCESS contradicts" in str(error), "T9 category")
        else: raise RuntimeError("T9 contradictory terminal accepted")
        passed("T9", "production Action terminal/error contract")

        # T10: trusted synthetic NO_VALID_PATH and TIMEOUT preserve status and null cost.
        for status, terminal, code in (("NO_VALID_PATH", "ABORTED", 208),
                                       ("TIMEOUT", "ABORTED", 207)):
            audit = copy.deepcopy(original_audit); action = audit["action"]
            action.update(effective_query_status=status, status=status,
                          observed_action_terminal=terminal, raw_action_terminal=terminal,
                          observed_planner_error_code=code, planner_error_code=code,
                          query_validity="L2_BASELINE_VERIFIED", reference_cost=None,
                          raw_path=[], path_point_count=0, path_validity="INVALID",
                          path_polyline_length_m=None, path_start=None, path_goal=None,
                          start_endpoint_deviation_m=None, goal_endpoint_deviation_m=None,
                          refined_length_m=None, unified_cost=None)
            fixture = {"evidence_type": "SYNTHETIC_TEST", "audit": audit}
            require(fixture["evidence_type"] == "SYNTHETIC_TEST", "T10 fixture label")
            observed, metrics = evaluate_action(original_request, fixture["audit"], config)
            require(observed == status and metrics is None, f"T10 {status}")
        passed("T10", "SYNTHETIC_TEST trusted failure semantics produce null cost")

        # T11: missing file and symlink are rejected as unsafe immutable evidence.
        altered = temp / "t11_missing"; shutil.copytree(args.evidence, altered)
        (first_attempt(altered, args.batch_id) / "execution_proof.json").unlink()
        expect_formal_failure(args, altered, "BATCH_CONTRACT_INVALID")
        altered = temp / "t11_link"; shutil.copytree(args.evidence, altered)
        path = first_attempt(altered, args.batch_id) / "execution_proof.json"
        target = path.parent / "controlled_request.json"; path.unlink(); path.symlink_to(target.name)
        expect_formal_failure(args, altered, "BATCH_CONTRACT_INVALID")
        passed("T11", "missing and symlinked formal evidence")

        # T12: fixed historical verifier rejects absent/FAIL/mismatched Docker cleanup evidence.
        verifier = ROOT / "verification/check_c3_2_2_c3.py"
        base = ["python3", str(verifier), "--algorithm-sha", EXECUTION_SOURCE_SHA,
                "--frontier-sha", "37db975e0ec26cba504a194b0d5dad2a22d6d012",
                "--probe-sha", "b18d5f54275b32b258b2fe7bbad9c5f1f24bbb4ecf1d3f2dfe7688ec54df2700"]
        for name, edit, reason in (
                ("missing", lambda root: (root / "container_cleanup_status.txt").unlink(),
                 "DOCKER_CLEANUP_STATUS_MISSING"),
                ("failed", lambda root: (root / "container_cleanup_status.txt").write_text("FAIL\n"),
                 "DOCKER_CLEANUP_STATUS_INVALID"),
                ("exit", lambda root: (root / "container_exit_code.txt").write_text("9\n"),
                 "DOCKER_CONTAINER_EXIT_MISMATCH")):
            altered = temp / f"t12_{name}"; shutil.copytree(args.evidence, altered); edit(altered)
            execution = run(base + ["--evidence", str(altered)])
            require(execution.returncode != 0 and reason in execution.stdout,
                    f"T12 {name}: {execution.stdout}")
        passed("T12", "Docker cleanup missing/FAIL/exit mismatch gates")

        # T13 is executed on the host Python used to freeze the C3-1 matrix ID.
        # Consume its current-run log; do not reinterpret an old PASS record.
        c3_1_sources = [
            ROOT / "c3/reference_data.py", ROOT / "c3/build_reference_dataset.py",
            ROOT / "c3/tests/test_reference_data.py",
            ROOT / "verification/validate_c3_reference.py",
            ROOT / "verification/run_c3_1_checks.sh",
        ]
        require(args.t13_log.stat().st_mtime_ns >= max(path.stat().st_mtime_ns for path in c3_1_sources),
                "T13 log predates current C3-1 sources")
        log = args.t13_log.read_text()
        require('"T7":"PASS"' in log and
                '"matrix_id": "9251eb3412af0561e386f59be98ec877160325c6c3984abf3716180eac5f6d6a"' in log and
                log.rstrip().endswith('{"T7":"PASS","gate":"run_c3_1_checks.sh","status":"PASS"}'),
                f"T13 current host regression evidence invalid:\n{log}")
        passed("T13", "current-source host C3-1 gate and C++/Python golden parity")

    problem.assert_source_unchanged()
    output = {"task_id": "TAG_CH2-C3-3-A", "status": "PASS",
              "tests": records, "formal_result": result}
    print(json.dumps(output, indent=2, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
