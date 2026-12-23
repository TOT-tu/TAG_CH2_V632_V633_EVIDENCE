#!/usr/bin/env python3
"""Prepare, or explicitly execute, one fresh complete C3 M² real batch."""
from __future__ import annotations

import argparse
import csv
import json
import hashlib
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3")]

from c3_g3_single_real_action import (IMAGE_ID, git_state,
    proof_source_identity_preflight, require, save, sha)
from reference_data import expected_edges
from c4_1_c2_verify_1_single_action import validate_passive_graph_evidence

def run_coordinator_after_prepare(coordinator, *, graph_passed, h0_after_passed,
                                  planner_active, final_identity_passed,
                                  max_action_submissions=None):
    gates={"graph":graph_passed,"h0_after":h0_after_passed,
           "planner_active":planner_active,"final_identity":final_identity_passed}
    failed=[name for name,value in gates.items() if value is not True]
    if failed: raise RuntimeError("PREPARE_GATE_BLOCKED:"+",".join(failed))
    if max_action_submissions is not None:
        require(max_action_submissions == coordinator.plan["legal_relation_count"],
                "ACTION_BUDGET_MISMATCH")
    return coordinator.run(max_relations=max_action_submissions)


def write_relation_summary(path: Path, diagnostic: dict) -> None:
    """Write relation rows from structured diagnostics using the standard CSV writer."""
    fields = ["relation_index", "query_id", "source_node_id", "target_node_id",
              "attempt_id", "relation_state", "real_action_submitted",
              "action_terminal_confirmed", "effective_query_status", "query_validity",
              "path_point_count", "reference_cost", "h0_restore_status",
              "audit_sha256", "pre_query_qualification_sha256", "probe_log_sha256"]
    with Path(path).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for relation in diagnostic.get("relation_results", []):
            writer.writerow({field: relation.get(field, "") for field in fields})


def export_batch_evidence(batch_dir: Path, output: Path) -> None:
    """Copy small original batch evidence before environment cleanup, preserving bytes."""
    destination = Path(output) / "exported_attempts"
    destination.mkdir(parents=True, exist_ok=True)
    files = [Path(batch_dir) / "batch_manifest.json", Path(batch_dir) / "batch_ledger.jsonl"]
    for source in files:
        if source.is_file() and not source.is_symlink():
            shutil.copyfile(source, destination / source.name)
    for attempt in sorted((Path(batch_dir) / "attempts").glob("*")):
        if not attempt.is_dir():
            continue
        work = Path(batch_dir) / "work" / attempt.name
        target = destination / attempt.name
        target.mkdir(parents=True, exist_ok=True)
        for relative in ("attempt_manifest.json", "controlled_request.json",
                         "execution_proof.json", "controlled_query_audit.json"):
            source = attempt / relative
            if source.is_file() and not source.is_symlink():
                files.append(source)
                shutil.copyfile(source, target / relative)
        for relative in ("pre_query_qualification.json", "probe.log",
                         "probe_liveness_before.json", "probe_liveness_after.json"):
            source = work / relative
            if source.is_file() and not source.is_symlink():
                files.append(source)
                shutil.copyfile(source, target / relative)
    manifest = []
    for source in files:
        if source.is_file() and not source.is_symlink():
            manifest.append({"original_path": str(source),
                             "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
    save(Path(output) / "evidence_export_manifest.json", {
        "type": "ORIGINAL_EVIDENCE_EXPORT", "files": manifest})


def apply_partial_execution_summary(result: dict, diagnostic: dict | None,
                                    evidence_status: str = "CONFIRMED",
                                    evidence_error: str | None = None) -> dict:
    """Bind exception summaries to observed submission evidence, never guesses zero."""
    result["coordinator_invoked"] = True
    if diagnostic is not None and evidence_status == "CONFIRMED":
        count = diagnostic.get("action_submission_count")
        if isinstance(count, int) and count >= 0:
            result["action_submission_count"] = count
            result["submission_evidence_status"] = "CONFIRMED"
            result["partial_execution_observed"] = count > 0
            result["real_action_submitted"] = count > 0
            return result
    result["action_submission_count"] = None
    result["submission_evidence_status"] = "UNKNOWN"
    result["partial_execution_observed"] = None
    result["real_action_submitted"] = None
    if evidence_error:
        result["submission_evidence_error"] = evidence_error
    return result


def record_coordinator_exception(result: dict, coordinator, diagnostic_loader) -> dict:
    """Run the production exception-summary path with authoritative evidence."""
    if coordinator is None:
        return result
    try:
        partial = diagnostic_loader(coordinator)
        result["diagnostic"] = partial
        apply_partial_execution_summary(result, partial)
    except Exception as error:
        result["diagnostic_error"] = f"{type(error).__name__}: {error}"
        apply_partial_execution_summary(result, None, "UNKNOWN", result["diagnostic_error"])
    return result


def validate_formal_m2_plan(problem, plan: dict, requests: list[dict]) -> dict:
    """Pure validation of the strict-C1 M² plan and request identities."""
    m = len(problem.loaded["candidates"]["candidates"])
    expected = sorted(expected_edges(m))
    ordered = plan.get("ordered_relations", [])
    edges = [(item.get("source_node_id"), item.get("target_node_id")) for item in ordered]
    require(plan.get("problem_id") == problem.problem_id, "FORMAL_PROBLEM_ID_MISMATCH")
    require(plan.get("node_count") == m + 1 and
            plan.get("legal_relation_count") == m * m and edges == expected,
            "FORMAL_M2_PLAN_INVALID")
    require([item.get("planned_sequence") for item in ordered] == list(range(m * m)),
            "FORMAL_PLANNED_SEQUENCE_INVALID")
    require({item.get("relation_index") for item in ordered} == set(range(m * m)) and
            all(type(item.get("relation_index")) is int for item in ordered),
            "FORMAL_RELATION_INDEX_INVALID")
    require(len(requests) == m * m, "FORMAL_REQUEST_COVERAGE_INVALID")
    query_ids = []
    for relation, request in zip(ordered, requests):
        require(request.get("relation_index") == relation.get("relation_index") and
                request.get("attempt_sequence") == relation.get("planned_sequence") and
                request.get("query_id") == relation.get("planned_sequence") + 1 and
                (request.get("source_node_id"), request.get("target_node_id")) ==
                (relation.get("source_node_id"), relation.get("target_node_id")),
                "FORMAL_REQUEST_IDENTITY_INVALID")
        query_ids.append(request["query_id"])
    require(set(query_ids) == set(range(1, m * m + 1)) and len(query_ids) == len(set(query_ids)),
            "FORMAL_QUERY_ID_SEQUENCE_INVALID")
    return {"status": "PASS", "candidate_count": m,
            "legal_relation_count": m * m, "edges": expected, "query_ids": query_ids}


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--problem", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--probe", type=Path, required=True)
    result.add_argument("--expected-probe-sha", required=True)
    result.add_argument("--algorithm-repo", type=Path, required=True)
    result.add_argument("--algorithm-sha", required=True)
    result.add_argument("--frontier-repo", type=Path, required=True)
    result.add_argument("--frontier-sha", required=True)
    result.add_argument("--deployment-image-id", required=True)
    result.add_argument("--passive-probe", type=Path, required=True)
    result.add_argument("--expected-passive-probe-sha", required=True)
    result.add_argument("--complete-preflight-required", action="store_true")
    result.add_argument("--execute-full-m2", action="store_true")
    result.add_argument("--max-action-submissions", type=int, default=None)
    result.add_argument("--batch-deadline-s", type=float, default=None)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    mode = "EXECUTE_FULL_M2" if args.execute_full_m2 else "PREPARE_ONLY"
    require(args.deployment_image_id == IMAGE_ID, "DEPLOYMENT_IMAGE_ID_MISMATCH")
    require(args.probe.is_file() and not args.probe.is_symlink(), "PROBE_MISSING_OR_UNSAFE")
    require(sha(args.probe) == args.expected_probe_sha, "PROBE_SHA_MISMATCH")
    require(args.passive_probe.is_file() and not args.passive_probe.is_symlink(),
            "PASSIVE_PROBE_MISSING_OR_UNSAFE")
    require(sha(args.passive_probe) == args.expected_passive_probe_sha,
            "PASSIVE_PROBE_SHA_MISMATCH")
    require(args.complete_preflight_required, "COMPLETE_PREFLIGHT_REQUIRED")
    source = {
        "algorithm": git_state(args.algorithm_repo.resolve(), args.algorithm_sha,
                               require_clean=args.execute_full_m2),
        "frontier": git_state(args.frontier_repo.resolve(), args.frontier_sha,
                              require_clean=args.execute_full_m2),
    }
    source["proof_source_identity"] = proof_source_identity_preflight(args.algorithm_sha)
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / "source_identity.json", source)

    import rclpy
    import batch_attempt_contract as contract
    from c1_problem_reader import read_c1_problem
    from c3_batch_coordinator import C3BatchCoordinator
    from c3_controlled_request_adapter import (adapt_controlled_request,
        build_frozen_controlled_request, validate_c3_bound_request)
    from c3_full_m2_diagnostic import build_full_m2_diagnostic
    from c3_real_controlled_runner import C3RealControlledQueryRunner
    from fixed_map_source import restore_occupancy
    from planner_environment import ControlledPlannerEnvironment
    from reference_context import content_payload, identity, validate_context

    problem = read_c1_problem(args.problem)
    restore_occupancy(problem)
    rclpy.init()
    environment = coordinator = None
    pending_error = None
    result = {"schema": "tag_ch2_c3_2_2_c3_run_v1", "mode": mode,
              "status": "INCOMPLETE", "problem_id": problem.problem_id,
              "batch_created": False, "coordinator_run_called": False,
              "coordinator_invoked": False, "action_submission_count": 0,
              "submission_evidence_status": "CONFIRMED",
              "partial_execution_observed": False, "runner_invocation_count": 0,
              "real_action_submitted": False, "l3_granted": False}
    try:
        environment = ControlledPlannerEnvironment(problem, args.output / "environment", args.probe)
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
        require(first_raw == second_raw and
                identity(content_payload(first_meta, first_raw)) ==
                identity(content_payload(second_meta, second_raw)) == expected_cost["content_id"],
                "H0_PREFLIGHT_MISMATCH")

        qualification_path = args.output / "preflight_qualification.json"
        save(qualification_path, qualification)
        qualification_sha = sha(qualification_path)
        graph_output = args.output / "zero_action_graph_result.json"
        passive_command = [str(args.passive_probe), "--ros-args",
                           "-p", "qualification_file:=" + str(qualification_path),
                           "-p", "output_file:=" + str(graph_output)]
        passive = subprocess.run(passive_command, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True,
                                 timeout=15.0, check=False)
        (args.output / "passive_graph_probe.log").write_text(passive.stdout)
        require(passive.returncode == 0 and graph_output.is_file(),
                "PASSIVE_GRAPH_CONFIRMATION_FAILED")
        graph_result = contract.strict_json(graph_output)
        require(sha(qualification_path) == qualification_sha,
                "QUALIFICATION_CHANGED_DURING_PASSIVE_GRAPH")
        graph_check = validate_passive_graph_evidence(
            qualification, graph_result, expected_timeout_ms=10000,
            expected_classification_version="SERVICE_DISCOVERY_V2")
        graph_check["qualification_sha256"] = qualification_sha
        graph_check["graph_audit_sha256"] = sha(graph_output)
        save(args.output / "graph_independent_check.json", graph_check)
        after_meta, after_raw = environment.get_costmap()
        after_id = identity(content_payload(after_meta, after_raw))
        h0_after = (after_raw == first_raw and after_id == expected_cost["content_id"] and
                    after_meta["frame_id"] == first_meta["frame_id"] and
                    after_meta["geometry"] == first_meta["geometry"])
        save(args.output / "h0_check_summary.json", {
            "h0_before_graph": "PASS", "h0_after_graph": "PASS" if h0_after else "FAIL",
            "first_before_id": identity(content_payload(first_meta, first_raw)),
            "second_before_id": identity(content_payload(second_meta, second_raw)),
            "after_graph_id": after_id, "expected_id": expected_cost["content_id"],
            "raw_bytes_equal": after_raw == first_raw,
            "geometry_equal": after_meta["geometry"] == first_meta["geometry"]})
        require(h0_after, "H0_AFTER_GRAPH_MISMATCH")
        planner_active = environment.state("/reference/planner_server") == 3
        graph_after = environment.graph()
        from reference_context import validate_ownership as validate_graph_ownership
        validate_graph_ownership(graph_after)
        expected_pub = qualification["graph"]["map_publishers"][0]
        actual_pubs = graph_after.get("map_publishers", [])
        graph_identity_after = len(actual_pubs) == 1 and all(
            actual_pubs[0].get(k) == expected_pub.get(k)
            for k in ("node_name", "node_namespace", "topic_type", "reliability", "durability", "gid"))
        post_graph = {"planner_active_after_graph": planner_active,
                      "graph_identity_after_probe": graph_identity_after,
                      "graph": graph_after,
                      "qualification_sha256_before": qualification_sha,
                      "qualification_sha256_after": sha(qualification_path)}
        save(args.output / "post_graph_environment_check.json", post_graph)
        require(planner_active and graph_identity_after and
                post_graph["qualification_sha256_before"] == post_graph["qualification_sha256_after"],
                "POST_GRAPH_ENVIRONMENT_CHECK_FAILED")
        result.update({"complete_preflight_status": "PASS",
                       "passive_probe_sha256": sha(args.passive_probe),
                       "passive_graph_result": graph_result,
                       "graph_independent_check": graph_check,
                       "h0_after_graph": "PASS",
                       "planner_active_after_graph": True,
                       "graph_identity_after_probe": True})

        plan = contract.create_batch_plan(problem.directory, context, str(uuid.uuid4()))
        contract.validate_batch_plan(plan, problem.directory, context)
        requests = []
        for relation in plan["ordered_relations"]:
            base = build_frozen_controlled_request(
                plan, relation["relation_index"], problem.directory, context)
            request = adapt_controlled_request(
                plan, base, relation["relation_index"], problem.directory, context)
            validate_c3_bound_request(plan, request, problem.directory, context)
            requests.append({"relation_index": relation["relation_index"],
                             "attempt_sequence": request["attempt_sequence"],
                             "source_node_id": relation["source_node_id"],
                             "target_node_id": relation["target_node_id"],
                             "query_id": request["query_id"]})
        plan_validation = validate_formal_m2_plan(problem, plan, requests)
        runner = C3RealControlledQueryRunner(
            environment=environment, executable=args.probe,
            deployment_image_id=args.deployment_image_id, outer_timeout=90.0)
        require(type(runner) is C3RealControlledQueryRunner, "REAL_RUNNER_TYPE_INVALID")
        save(args.output / "non_executed_preview.json", {
            "classification": "NON_EXECUTED_PREFLIGHT", "plan": plan, "requests": requests})
        result.update({"reference_context_id": plan["reference_context_id"],
                       "context_directory": str(context), "context_validation": context_report,
                       "pre_query_qualification": qualification,
                       "planner_implementation_identity": runtime["implementation_identity"],
                       "planner_configuration_identity": runtime["configuration_identity"],
                       "probe_sha256": sha(args.probe), "h0_preflight": "PASS",
                       "planned_relations": requests, "runner_type": type(runner).__name__,
                       "runner_outer_timeout": runner.outer_timeout,
                       "plan_validation": plan_validation})
        if mode == "PREPARE_ONLY":
            result.update({"status": "PASS", "real_action_submitted": False})
        else:
            coordinator = C3BatchCoordinator.create_new(
                problem.directory, context, args.output / "batches", runner,
                deadline_s=args.batch_deadline_s)
            result.update({"batch_created": True, "coordinator_invoked": True,
                           "batch_directory": str(coordinator.batch_dir)})
            started = time.monotonic()
            result["coordinator_run_called"] = True
            # One coordinator call drives one runner invocation per started
            # relation; keep these counters distinct in the final evidence.
            result["coordinator_run_count"] = 1
            batch_result = run_coordinator_after_prepare(
                coordinator, graph_passed=True, h0_after_passed=h0_after,
                planner_active=planner_active, final_identity_passed=graph_identity_after,
                max_action_submissions=args.max_action_submissions)
            query_wall_time_s = time.monotonic() - started
            diagnostic = build_full_m2_diagnostic(
                coordinator.batch_dir, args.algorithm_sha, query_wall_time_s, require_real=True,
                runner_invocation_count=coordinator.runner_invocation_count)
            expected_count = plan["legal_relation_count"]
            require(batch_result["committed_attempt_count"] == expected_count and
                    batch_result["completed"] and not batch_result["recovery_required"] and
                    diagnostic["action_submission_count"] == expected_count and
                    diagnostic["not_queried_count"] == 0,
                    "FULL_M2_BATCH_RESULT_INVALID")
            save(args.output / "c3_full_m2_query_diagnostic.json", diagnostic)
            result["runner_invocation_count"] = coordinator.runner_invocation_count
            diagnostic["runner_invocation_count"] = coordinator.runner_invocation_count
            write_relation_summary(args.output / "relation_summary.csv", diagnostic)
            result.update({"status": "PASS", "coordinator_run_called": True,
                           "action_submission_count": diagnostic["action_submission_count"],
                           "submission_evidence_status": "CONFIRMED",
                           "partial_execution_observed": True,
                           "real_action_submitted": True, "real_ros_verified": True,
                           "batch_result": batch_result, "query_wall_time_s": query_wall_time_s,
                           "diagnostic": diagnostic})
    except Exception as error:
        pending_error = error
        result.update({"status": "FAIL", "error": f"{type(error).__name__}: {error}"})
        if coordinator is not None:
            def load_partial(current):
                partial = build_full_m2_diagnostic(
                    current.batch_dir, args.algorithm_sha, None, require_real=False,
                    runner_invocation_count=current.runner_invocation_count)
                save(args.output / "c3_full_m2_query_diagnostic.json", partial)
                write_relation_summary(args.output / "relation_summary.csv", partial)
                return partial
            record_coordinator_exception(result, coordinator, load_partial)
    finally:
        if coordinator is not None:
            try:
                export_batch_evidence(coordinator.batch_dir, args.output)
            except Exception as export_error:
                result["evidence_export_error"] = f"{type(export_error).__name__}: {export_error}"
                result["status"] = "FAIL"
                if pending_error is None:
                    pending_error = export_error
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
        save(args.output / "run_result.json", result)
        if rclpy.ok():
            rclpy.shutdown()
    print(json.dumps(result, indent=2, sort_keys=True))
    if pending_error is not None:
        raise pending_error
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
