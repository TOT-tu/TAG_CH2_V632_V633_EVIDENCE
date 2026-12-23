#!/usr/bin/env python3
"""Prepare, or explicitly execute, one fresh C3 real controlled query.

The default PREPARE_ONLY mode never creates a batch and never calls the
coordinator.  EXECUTE_ONE_ACTION is selected only by --execute-one-action and
is permanently bounded to coordinator.run(max_relations=1).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3")]

G2_SOURCE_SHA = "e9364aa61663fdf27c3d31c8ae003c07daaae05c"
IMAGE_ID = "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59"


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def save(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")


def git_state(repository: Path, expected_sha: str, require_clean: bool) -> dict:
    command = ["git", "-c", f"safe.directory={repository}", "-C", str(repository)]
    head = subprocess.check_output(command + ["rev-parse", "HEAD"], text=True).strip()
    status = subprocess.check_output(
        command + ["status", "--porcelain", "--untracked-files=all"], text=True).splitlines()
    require(head == expected_sha, f"GIT_HEAD_MISMATCH: {repository}")
    if require_clean:
        require(not status, f"GIT_WORKTREE_NOT_CLEAN: {repository}")
    return {"path": str(repository), "head": head, "clean": not status, "status": status}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--expected-probe-sha", required=True)
    parser.add_argument("--algorithm-repo", type=Path, required=True)
    parser.add_argument("--algorithm-sha", required=True)
    parser.add_argument("--frontier-repo", type=Path, required=True)
    parser.add_argument("--frontier-sha", required=True)
    parser.add_argument("--deployment-image-id", required=True)
    parser.add_argument("--execute-one-action", action="store_true")
    return parser


def mode_from_args(args: argparse.Namespace) -> str:
    return "EXECUTE_ONE_ACTION" if args.execute_one_action else "PREPARE_ONLY"


def validate_first_relation(plan: dict) -> dict:
    require(plan.get("legal_relation_count") == 4, "UNEXPECTED_RELATION_COUNT")
    first = plan["ordered_relations"][0]
    require(first["planned_sequence"] == 0, "FIRST_RELATION_SEQUENCE_INVALID")
    return first


def proof_source_identity_preflight(expected_algorithm_sha: str) -> dict:
    """Call the exact Execution Proof source identity function before ROS/batch work."""
    try:
        from c3_execution_proof import _source_identity
        record = _source_identity()
    except Exception as error:
        raise RuntimeError(
            f"PROOF_SOURCE_IDENTITY_PREFLIGHT_FAILED: {type(error).__name__}: {error}") from error
    expected = {
        "algorithm_git_sha": expected_algorithm_sha,
        "coordinator_source_sha256": sha(ROOT / "scripts/c3/c3_batch_coordinator.py"),
        "runner_source_sha256": sha(ROOT / "scripts/c3/c3_real_controlled_runner.py"),
    }
    require(record == expected, "PROOF_SOURCE_IDENTITY_PREFLIGHT_FAILED: identity mismatch")
    return record


def summarize_batch_state(batch_dir: Path | None) -> dict:
    """Read only persisted ledger/audit/attempt facts; never repairs a batch."""
    if batch_dir is None:
        return {"query_intent_recorded": False, "query_submission_observed": False,
                "action_terminal_confirmed": False, "effective_query_status": "NOT_VERIFIED",
                "attempt_committed": False, "recovery_required": False,
                "batch_stopped": False, "batch_completed": False,
                "real_action_submitted": False, "real_ros_verified": False}
    import batch_attempt_contract as contract
    batch_dir = Path(batch_dir)
    plan = contract.strict_json(batch_dir / "batch_manifest.json")
    events = contract._load_events(batch_dir)
    event_types = [item["event_type"] for item in events]
    replay = contract.replay_events(plan, events)
    intent = "QUERY_INTENT" in event_types
    submission_event = "QUERY_SUBMISSION_OBSERVED" in event_types
    committed_event = "ATTEMPT_COMMITTED" in event_types
    audit_paths = list((batch_dir / "work").glob("*/controlled_query_audit.json"))
    audit = contract.strict_json(audit_paths[0]) if len(audit_paths) == 1 else None
    audit_submitted = bool(audit and audit.get("submission_count") == 1 and
                           audit.get("action", {}).get("submission") == "SUBMITTED")
    if submission_event and audit_submitted:
        submitted: bool | str = True
    elif not intent:
        submitted = False
    else:
        submitted = "NOT_VERIFIED"
    attempts = list((batch_dir / "attempts").glob("*/attempt_manifest.json"))
    attempt_committed = committed_event and len(attempts) == 1
    real_verified = False
    if attempt_committed:
        manifest = contract.strict_json(attempts[0])
        proof_path = attempts[0].parent / "execution_proof.json"
        proof = contract.strict_json(proof_path) if proof_path.is_file() else {}
        real_verified = (manifest.get("evidence_type") == "REAL_ROS_VERIFIED" and
                         proof.get("execution_verification_status") ==
                         "CONTROLLED_EXECUTION_VERIFIED" and
                         proof.get("formal_qualification") == "SOURCE_BOUND")
    validation = contract.validate_batch(batch_dir)
    states = list(validation["relation_states"].values())
    return {"query_intent_recorded": intent,
            "query_submission_observed": submission_event,
            "action_terminal_confirmed": (audit.get("action", {}).get(
                "action_terminal_confirmed") if audit else "NOT_VERIFIED"),
            "effective_query_status": (audit.get("action", {}).get(
                "effective_query_status", "NOT_VERIFIED") if audit else "NOT_VERIFIED"),
            "attempt_committed": attempt_committed,
            "recovery_required": validation["recovery_required"],
            "batch_stopped": replay["stopped"], "batch_completed": validation["completed"],
            "real_action_submitted": submitted, "real_ros_verified": real_verified,
            "committed_relation_count": states.count("COMMITTED"),
            "not_queried_relation_count": states.count("NOT_QUERIED"),
            "batch_validation_status": validation["status"]}


def build_execution_index(batch_dir: Path, context: Path) -> dict:
    """Index immutable and working evidence after the coordinator validated it."""
    attempts = [path for path in (batch_dir / "attempts").iterdir() if path.is_dir()]
    require(len(attempts) == 1, "EXECUTION_ATTEMPT_COUNT_INVALID")
    attempt = attempts[0]
    manifest = json.loads((attempt / "attempt_manifest.json").read_text())
    proof = json.loads((attempt / "execution_proof.json").read_text())
    require(manifest.get("evidence_type") == "REAL_ROS_VERIFIED" and
            proof.get("execution_verification_status") == "CONTROLLED_EXECUTION_VERIFIED" and
            proof.get("formal_qualification") == "SOURCE_BOUND",
            "REAL_EXECUTION_QUALIFICATION_INVALID")
    work = batch_dir / "work" / manifest["attempt_id"]
    files = {
        "request_sha256": attempt / "controlled_request.json",
        "audit_sha256": attempt / "controlled_query_audit.json",
        "execution_proof_sha256": attempt / "execution_proof.json",
        "pre_query_qualification_sha256": work / "pre_query_qualification.json",
        "probe_log_sha256": work / "probe.log",
        "context_manifest_sha256": context / "context_manifest.json",
    }
    require(all(path.is_file() and not path.is_symlink() for path in files.values()),
            "EXECUTION_EVIDENCE_FILE_MISSING")
    return {"schema": "tag_ch2_c3_2_2_c2_g3_execution_index_v1",
            "batch_id": manifest["batch_id"], "attempt_id": manifest["attempt_id"],
            "query_id": manifest["query_id"],
            "reference_context_id": manifest["reference_context_id"],
            "evidence_type": manifest["evidence_type"],
            "execution_verification_status": proof["execution_verification_status"],
            "formal_qualification": proof["formal_qualification"],
            **{name: sha(path) for name, path in files.items()}}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    mode = mode_from_args(args)
    require(args.deployment_image_id == IMAGE_ID, "DEPLOYMENT_IMAGE_ID_MISMATCH")
    require(args.probe.is_file() and not args.probe.is_symlink(), "PROBE_MISSING_OR_UNSAFE")
    require(sha(args.probe) == args.expected_probe_sha, "PROBE_SHA_MISMATCH")
    source = {
        "algorithm": git_state(args.algorithm_repo.resolve(), args.algorithm_sha,
                               require_clean=args.execute_one_action),
        "frontier": git_state(args.frontier_repo.resolve(), args.frontier_sha,
                              require_clean=args.execute_one_action),
        "g2_probe_source_sha": G2_SOURCE_SHA,
    }
    source["proof_source_identity"] = proof_source_identity_preflight(args.algorithm_sha)
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / "source_identity.json", source)

    import rclpy
    import batch_attempt_contract as contract
    from c1_problem_reader import read_c1_problem, c1
    from c3_batch_coordinator import C3BatchCoordinator
    from c3_controlled_request_adapter import (adapt_controlled_request,
        build_frozen_controlled_request, validate_c3_bound_request)
    from c3_real_controlled_runner import C3RealControlledQueryRunner
    from fixed_map_source import restore_occupancy
    from planner_environment import ControlledPlannerEnvironment
    from reference_context import content_payload, identity, validate_context

    problem = read_c1_problem(args.problem)
    restore_occupancy(problem)
    rclpy.init()
    environment = None
    coordinator = None
    result = {"schema": "tag_ch2_c3_2_2_c2_g3_prep_v1", "mode": mode,
              "status": "INCOMPLETE", "evidence_type": "REAL_ZERO_ACTION_PREFLIGHT"
              if mode == "PREPARE_ONLY" else "REAL_ACTION_EVIDENCE",
              "l3_granted": False, "problem_id": problem.problem_id,
              **summarize_batch_state(None)}
    pending_error = None
    try:
        environment = ControlledPlannerEnvironment(problem, args.output / "run", args.probe)
        before, graph = environment.start()
        context, context_report = environment.establish(before, graph, controlled=True)
        validate_context(context, problem.directory, controlled=True)
        runtime, qualification = environment._controlled_pre_query_qualification(context)
        observed = environment.implementation()
        require(observed == runtime["implementation"] and
                identity(observed) == runtime["implementation_identity"],
                "PLANNER_IMPLEMENTATION_MISMATCH")
        first_meta, first_raw = environment.get_costmap()
        environment.spin(0.4)
        second_meta, second_raw = environment.get_costmap()
        expected_cost = contract.strict_json(context / "controlled_costmap_identity.json")
        first_id = identity(content_payload(first_meta, first_raw))
        second_id = identity(content_payload(second_meta, second_raw))
        require(first_raw == second_raw and first_id == second_id == expected_cost["content_id"],
                "H0_PREFLIGHT_MISMATCH")

        plan = contract.create_batch_plan(problem.directory, context, str(uuid.uuid4()))
        contract.validate_batch_plan(plan, problem.directory, context)
        first = validate_first_relation(plan)
        base = build_frozen_controlled_request(plan, first["relation_index"], problem.directory, context)
        request = adapt_controlled_request(plan, base, first["relation_index"], problem.directory, context)
        validate_c3_bound_request(plan, request, problem.directory, context)
        require(request["attempt_sequence"] == 0 and request["query_id"] == 1,
                "FIRST_REQUEST_IDENTITY_INVALID")
        runner = C3RealControlledQueryRunner(environment=environment, executable=args.probe,
                                             deployment_image_id=args.deployment_image_id,
                                             outer_timeout=90.0)
        require(type(runner) is C3RealControlledQueryRunner, "REAL_RUNNER_TYPE_INVALID")
        preview = {"classification": "NON_EXECUTED_PREFLIGHT", "plan": plan,
                   "first_relation": first, "request": request}
        save(args.output / "non_executed_preview.json", preview)
        result.update({"reference_context_id": plan["reference_context_id"],
                       "context_directory": str(context), "context_validation": context_report,
                       "pre_query_qualification": qualification,
                       "planner_implementation_identity": runtime["implementation_identity"],
                       "planner_configuration_identity": runtime["configuration_identity"],
                       "probe_sha256": sha(args.probe), "h0_preflight": "PASS",
                       "first_relation": first, "runner_type": type(runner).__name__,
                       "runner_outer_timeout": runner.outer_timeout,
                       "coordinator_limit": 1})
        if mode == "PREPARE_ONLY":
            result.update({"status": "PASS", "batch_created": False,
                           "coordinator_run_called": False,
                           "real_action_submitted": False})
        else:
            coordinator = C3BatchCoordinator.create_new(
                problem.directory, context, args.output / "batches", runner)
            batch_result = coordinator.run(max_relations=1)
            ledger_state = contract.replay_events(
                coordinator.plan, contract._load_events(coordinator.batch_dir))
            require(batch_result["committed_attempt_count"] == 1 and
                    sum(value == "NOT_QUERIED" for value in
                        batch_result["relation_states"].values()) == 3 and
                    ledger_state["stopped"] and not batch_result["completed"] and
                    not batch_result["recovery_required"], "SINGLE_ACTION_BATCH_RESULT_INVALID")
            evidence_index = build_execution_index(coordinator.batch_dir, context)
            save(args.output / "execution_evidence_index.json", evidence_index)
            result.update({"status": "PASS", "batch_created": True,
                           "coordinator_run_called": True,
                           "batch_result": batch_result,
                           "batch_directory": str(coordinator.batch_dir),
                           "execution_evidence_index": evidence_index})
    except Exception as error:
        pending_error = error
        result.update({"status": "FAIL", "error": f"{type(error).__name__}: {error}"})
    finally:
        if coordinator is not None:
            try:
                result.update(summarize_batch_state(coordinator.batch_dir))
            except Exception as summary_error:
                result["state_summary_error"] = (
                    f"{type(summary_error).__name__}: {summary_error}")
        if environment is not None:
            try:
                environment.close()
                result["cleanup"] = environment.cleanup_report
            except Exception as cleanup_error:
                result.update({"status": "FAIL",
                               "cleanup_error": f"{type(cleanup_error).__name__}: {cleanup_error}"})
                if pending_error is None:
                    pending_error = cleanup_error
        problem.assert_source_unchanged()
        save(args.output / "preflight_result.json", result)
        if rclpy.ok():
            rclpy.shutdown()
    print(json.dumps(result, indent=2, sort_keys=True))
    if pending_error is not None:
        raise pending_error
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
