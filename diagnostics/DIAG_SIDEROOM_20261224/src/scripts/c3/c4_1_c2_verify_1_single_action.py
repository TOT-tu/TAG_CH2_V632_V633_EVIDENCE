#!/usr/bin/env python3
"""Run PREPARE_ONLY or exactly one real controlled query for relation 0->2.

This entry point deliberately does not create a C3 batch/coordinator and has
no retry path.  The request is still bound to the formal C3 M^2 plan so that
the selected relation index and query identity cannot be guessed.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3")]

from c3_g3_single_real_action import IMAGE_ID, git_state, proof_source_identity_preflight, require, save, sha


def execution_observation_to_json(observation) -> dict:
    """Convert the actual immutable Runner observation to JSON-safe values."""
    from controlled_execution_observation import PreboundQueryExecution
    if not isinstance(observation, PreboundQueryExecution):
        raise TypeError("execution observation must be PreboundQueryExecution")
    result = {}
    for field in dataclasses.fields(observation):
        value = getattr(observation, field.name)
        result[field.name] = str(value) if isinstance(value, Path) else value
    return result


def build_execution_proof_from_runner(execution, proof_builder, *proof_args):
    """Validate real RunnerResult semantics and pass its exact observation to Proof."""
    from c3_batch_coordinator import RunnerResult
    from controlled_execution_observation import PreboundQueryExecution
    if type(execution) is not RunnerResult:
        raise TypeError("execution result must be RunnerResult")
    observation = execution.execution_observation
    if type(observation) is not PreboundQueryExecution:
        raise TypeError("execution observation must be PreboundQueryExecution")
    require(execution.returncode == 0 and observation.execution_status == "NORMAL_EXIT",
            "REAL_PROBE_EXECUTION_NOT_NORMAL")
    return observation, proof_builder(*proof_args, observation)


def classify_graph_observation_from_payload(observation: dict, expected: dict) -> str:
    """Mirror tag_ch2_graph_confirmation.cpp without trusting self-reported status."""
    publishers = observation.get("map_publishers")
    if not isinstance(publishers, list):
        raise RuntimeError("GRAPH_PUBLISHERS_INVALID")
    if observation.get("map_publisher_count") != len(publishers):
        raise RuntimeError("GRAPH_PUBLISHER_COUNT_MISMATCH")
    services = observation.get("service_identity_checks")
    counts = observation.get("service_counts")
    if not isinstance(services, dict) or not isinstance(counts, dict):
        raise RuntimeError("GRAPH_SERVICE_AUDIT_MISSING")
    keys = ("get_costmap", "clear_entirely_global_costmap", "compute_path_to_pose_send_goal")
    checks = [services.get(key) for key in keys]
    if any(not isinstance(check, dict) for check in checks):
        raise RuntimeError("GRAPH_SERVICE_AUDIT_MISSING")
    if (any(check.get("identity_conflict") is True for check in checks) or
            any(counts.get(key, 0) > 1 for key in
                ("get_costmap_services", "clear_services", "send_goal_services"))):
        return "GRAPH_SERVICE_IDENTITY_MISMATCH"
    if not publishers:
        return "GRAPH_NOT_YET_DISCOVERED"
    if len(publishers) > 1:
        return "GRAPH_DUPLICATE_SOURCE"
    actual = publishers[0]
    for key in ("topic_type", "reliability", "durability", "gid"):
        if actual.get(key) != expected.get(key):
            return "GRAPH_SOURCE_IDENTITY_MISMATCH"
    name_pending = actual.get("node_name") == "_NODE_NAME_UNKNOWN_"
    namespace_pending = actual.get("node_namespace") == "_NODE_NAMESPACE_UNKNOWN_"
    if ((actual.get("node_name") != expected.get("node_name") and not name_pending) or
            (actual.get("node_namespace") != expected.get("node_namespace") and not namespace_pending)):
        return "GRAPH_SOURCE_IDENTITY_MISMATCH"
    pending = (any(check.get("discovered") is not True for check in checks) or
               any(counts.get(key, 0) == 0 for key in
                   ("get_costmap_services", "clear_services", "send_goal_services")) or
               any(check.get("owned") is not True for check in checks))
    if pending:
        return ("GRAPH_SOURCE_METADATA_PENDING" if name_pending or namespace_pending
                else "GRAPH_SERVICE_NOT_YET_DISCOVERED")
    valid = (counts.get("get_costmap_services") == 1 and
             counts.get("clear_services") == 1 and
             counts.get("send_goal_services") == 1 and
             all(check.get("owned") is True and check.get("identity_conflict") is False
                 for check in checks))
    if not valid:
        return "GRAPH_SERVICE_IDENTITY_MISMATCH"
    return "GRAPH_SOURCE_METADATA_PENDING" if name_pending or namespace_pending else "GRAPH_VALID"


def validate_passive_graph_evidence(qualification: dict, graph_result: dict,
                                    expected_timeout_ms: int | None = None,
                                    expected_classification_version: str | None = None,
                                    expected_graph_config: dict | None = None) -> dict:
    """Independently validate the complete Passive Probe observation sequence."""
    require(graph_result.get("status") == "PASS", "GRAPH_AUDIT_NOT_PASS")
    require(graph_result.get("graph_confirmation") == "GRAPH_CONFIRMED", "GRAPH_NOT_CONFIRMED")
    require(graph_result.get("action_submission_count") == 0, "GRAPH_ACTION_COUNT_NOT_ZERO")
    detail = graph_result.get("graph_confirmation_detail")
    require(isinstance(detail, dict), "GRAPH_CONFIRMATION_DETAIL_MISSING")
    observations = detail.get("observations")
    require(isinstance(observations, list) and observations, "GRAPH_OBSERVATIONS_MISSING")
    expected = qualification["graph"]["map_publishers"]
    require(isinstance(expected, list) and len(expected) == 1, "QUALIFICATION_PUBLISHER_NOT_UNIQUE")
    expected = expected[0]
    previous_time = -1
    pending_count = 0
    valid_times = []
    first_stable = None
    confirmation_elapsed = None
    confirmation_index = None
    identity_match = True
    service_match = True
    fatal_seen = False
    for observation_index, row in enumerate(observations):
        require(isinstance(row, dict), "GRAPH_OBSERVATION_NOT_OBJECT")
        elapsed = row.get("relative_steady_time_ms")
        require(type(elapsed) is int and elapsed >= 0 and elapsed >= previous_time,
                "GRAPH_OBSERVATION_TIME_INVALID")
        previous_time = elapsed
        publishers = row.get("map_publishers")
        require(isinstance(publishers, list), "GRAPH_PUBLISHERS_INVALID")
        actual_status = classify_graph_observation_from_payload(row, expected)
        status = row.get("observation_status")
        require(status == actual_status, "GRAPH_STATUS_PAYLOAD_MISMATCH")
        if actual_status in ("GRAPH_SOURCE_IDENTITY_MISMATCH", "GRAPH_DUPLICATE_SOURCE",
                             "GRAPH_SERVICE_IDENTITY_MISMATCH"):
            fatal_seen = True
            identity_match &= actual_status != "GRAPH_SOURCE_IDENTITY_MISMATCH"
            service_match &= actual_status != "GRAPH_SERVICE_IDENTITY_MISMATCH"
        if actual_status == "GRAPH_SOURCE_METADATA_PENDING":
            pending_count += 1
        if actual_status == "GRAPH_VALID":
            valid_times.append(elapsed)
            if first_stable is None:
                first_stable = elapsed
            if (confirmation_elapsed is None and len(valid_times) >= 2 and
                    valid_times[-1] - valid_times[0] >= 100):
                confirmation_elapsed = valid_times[-1]
                confirmation_index = observation_index
        else:
            # Stability must be measured on one uninterrupted valid streak.
            valid_times = []
            first_stable = None
    require(not fatal_seen, "GRAPH_FATAL_OBSERVATION_PRESENT")
    require(identity_match and service_match, "GRAPH_IDENTITY_OR_SERVICE_MISMATCH")
    require(detail.get("metadata_pending_observation_count") == pending_count,
            "GRAPH_PENDING_COUNT_MISMATCH")
    require(detail.get("observation_count") == len(observations), "GRAPH_OBSERVATION_COUNT_MISMATCH")
    require(detail.get("status") == "GRAPH_CONFIRMED", "GRAPH_DETAIL_STATUS_MISMATCH")
    timeout_ms = expected_timeout_ms
    if timeout_ms is None:
        timeout_ms = graph_result.get("graph_timeout_ms", 3000)
    require(type(timeout_ms) is int and timeout_ms > 0, "GRAPH_TIMEOUT_CONFIG_INVALID")
    if expected_classification_version is not None:
        require(graph_result.get("graph_classification_version") == expected_classification_version or
                detail.get("graph_classification_version") == expected_classification_version,
                "GRAPH_CLASSIFICATION_VERSION_MISMATCH")
    if expected_graph_config is not None:
        for key, value in expected_graph_config.items():
            require(graph_result.get(key, detail.get(key)) == value,
                    "GRAPH_CONFIGURATION_MISMATCH:" + str(key))
    require(type(detail.get("elapsed_ms")) is int and 0 <= detail["elapsed_ms"] <= timeout_ms,
            "GRAPH_CONFIRMATION_DEADLINE_INVALID")
    require(confirmation_index == len(observations)-1,
            "GRAPH_OBSERVATION_AFTER_FIRST_CONFIRMATION")
    require(confirmation_elapsed is not None and confirmation_elapsed == detail["elapsed_ms"],
            "GRAPH_STABILITY_INTERVAL_INVALID")
    require(detail.get("last_observation_status") == "GRAPH_VALID", "GRAPH_LAST_STATUS_INVALID")
    require(observations[-1].get("relative_steady_time_ms") == detail.get("elapsed_ms"),
            "GRAPH_OBSERVATION_AFTER_CONFIRMATION")
    return {
        "qualification_sha256": None,
        "graph_audit_sha256": None,
        "observation_count": len(observations),
        "metadata_pending_observation_count": pending_count,
        "first_stable_valid_elapsed_ms": first_stable,
        "confirmation_elapsed_ms": confirmation_elapsed,
        "graph_timeout_ms": timeout_ms,
        "identity_match": identity_match,
        "service_identity_match": service_match,
        "status": "PASS",
    }


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--problem", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--probe", type=Path, required=True)
    p.add_argument("--expected-probe-sha", required=True)
    p.add_argument("--algorithm-repo", type=Path, required=True)
    p.add_argument("--algorithm-sha", required=True)
    p.add_argument("--frontier-repo", type=Path, required=True)
    p.add_argument("--frontier-sha", required=True)
    p.add_argument("--deployment-image-id", required=True)
    p.add_argument("--passive-probe", type=Path)
    p.add_argument("--expected-passive-probe-sha")
    p.add_argument("--require-complete-preflight", action="store_true")
    p.add_argument("--execute-one-action", action="store_true")
    return p


def _relation(plan: dict) -> dict:
    matches = [r for r in plan["ordered_relations"]
               if r.get("source_node_id") == 0 and r.get("target_node_id") == 2]
    require(len(matches) == 1, "FORMAL_0_TO_2_RELATION_NOT_UNIQUE")
    return matches[0]


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    mode = "EXECUTE_ONE_ACTION" if args.execute_one_action else "PREPARE_ONLY"
    if mode == "EXECUTE_ONE_ACTION":
        require(args.require_complete_preflight and args.passive_probe is not None,
                "ACTION_REQUIRES_COMPLETE_PREFLIGHT")
    require(args.deployment_image_id == IMAGE_ID, "DEPLOYMENT_IMAGE_ID_MISMATCH")
    require(args.probe.is_file() and not args.probe.is_symlink(), "PROBE_MISSING_OR_UNSAFE")
    require(sha(args.probe) == args.expected_probe_sha, "PROBE_SHA_MISMATCH")
    if args.passive_probe is not None or args.expected_passive_probe_sha is not None:
        require(args.passive_probe is not None and args.expected_passive_probe_sha,
                "PASSIVE_GRAPH_ARGUMENTS_INCOMPLETE")
        require(args.passive_probe.is_file() and not args.passive_probe.is_symlink(),
                "PASSIVE_PROBE_MISSING_OR_UNSAFE")
        require(sha(args.passive_probe) == args.expected_passive_probe_sha,
                "PASSIVE_PROBE_SHA_MISMATCH")
    source = {
        "algorithm": git_state(args.algorithm_repo.resolve(), args.algorithm_sha,
                                require_clean=args.execute_one_action),
        "frontier": git_state(args.frontier_repo.resolve(), args.frontier_sha,
                               require_clean=args.execute_one_action),
        "proof_source_identity": proof_source_identity_preflight(args.algorithm_sha),
    }
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / "source_identity.json", source)

    import rclpy
    import batch_attempt_contract as contract
    from c1_problem_reader import read_c1_problem
    from c3_controlled_request_adapter import (adapt_controlled_request,
        build_frozen_controlled_request, validate_c3_bound_request)
    from c3_execution_proof import build_verified_execution_proof
    from c3_real_controlled_runner import C3RealControlledQueryRunner
    from fixed_map_source import restore_occupancy
    from planner_environment import ControlledPlannerEnvironment
    from reference_context import content_payload, identity, validate_context
    from reference_data import independent_path_cost

    problem = read_c1_problem(args.problem)
    restore_occupancy(problem)
    rclpy.init()
    environment = None
    pending_error = None
    result: dict = {
        "schema": "tag_ch2_c4_1_c2_verify_1_single_action_v1",
        "mode": mode, "status": "INCOMPLETE", "evidence_type":
            "REAL_ZERO_ACTION_PREFLIGHT" if mode == "PREPARE_ONLY" else "REAL_ROS_VERIFIED",
        "problem_id": problem.problem_id, "selected_edge": "0->2",
        "action_submission_count": 0, "runner_invocation_count": 0, "real_action_submitted": False,
        "l3_granted": False, "formal_reference_matrix": False,
    }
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
        first_id = identity(content_payload(first_meta, first_raw))
        second_id = identity(content_payload(second_meta, second_raw))
        require(first_raw == second_raw and first_id == second_id == expected_cost["content_id"],
                "H0_PREFLIGHT_MISMATCH")

        plan = contract.create_batch_plan(problem.directory, context, str(uuid.uuid4()))
        contract.validate_batch_plan(plan, problem.directory, context)
        relation = _relation(plan)
        base = build_frozen_controlled_request(
            plan, relation["relation_index"], problem.directory, context)
        request = adapt_controlled_request(
            plan, base, relation["relation_index"], problem.directory, context)
        validate_c3_bound_request(plan, request, problem.directory, context)
        require(request["source_node_id"] == 0 and request["target_node_id"] == 2,
                "REQUEST_EDGE_MISMATCH")

        bundle = args.output / "diagnostic_request_bundle"
        work = bundle / "work" / request["attempt_id"]
        work.mkdir(parents=True)
        contract.write_json(bundle / "batch_manifest.json", plan)
        request_path = work / "controlled_request.json"
        request_path.write_bytes(contract.evidence_json_bytes(request))
        qualification_path = args.output / "pre_query_qualification.json"
        save(qualification_path, qualification)
        qualification_sha = sha(qualification_path)
        audit_path = work / "controlled_query_audit.json"
        require(not audit_path.exists(), "AUDIT_PATH_PREEXISTS")
        save(args.output / "non_executed_preview.json", {
            "classification": "NON_EXECUTED_PREFLIGHT", "selected_relation": relation,
            "request": request, "plan": plan,
        })
        result.update({
            "reference_context_id": plan["reference_context_id"],
            "context_directory": str(context), "context_validation": context_report,
            "pre_query_qualification": qualification,
            "planner_implementation_identity": runtime["implementation_identity"],
            "planner_configuration_identity": runtime["configuration_identity"],
            "probe_sha256": sha(args.probe), "h0_preflight": "PASS",
            "selected_relation": relation, "relation_index": relation["relation_index"],
            "planned_sequence": relation["planned_sequence"], "query_id": request["query_id"],
            "attempt_id": request["attempt_id"], "batch_id": plan["batch_id"],
            "request_path": str(request_path), "audit_path": str(audit_path),
            "runner_type": "C3RealControlledQueryRunner", "action_submission_count": 0,
        })
        if args.passive_probe is not None:
                graph_output = args.output / "zero_action_graph_result.json"
                command = [str(args.passive_probe), "--ros-args",
                           "-p", "qualification_file:=" + str(qualification_path),
                           "-p", "output_file:=" + str(graph_output)]
                completed = subprocess.run(
                    command, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True,
                    timeout=15.0, check=False)
                (args.output / "passive_graph_probe.log").write_text(completed.stdout)
                require(graph_output.is_file() and not graph_output.is_symlink(),
                        "PASSIVE_GRAPH_AUDIT_MISSING")
                graph_result = contract.strict_json(graph_output)
                require(completed.returncode == 0 and graph_result.get("status") == "PASS" and
                        graph_result.get("graph_confirmation") == "GRAPH_CONFIRMED" and
                        graph_result.get("action_submission_count") == 0,
                        "PASSIVE_GRAPH_CONFIRMATION_FAILED")
                require(sha(qualification_path) == qualification_sha,
                        "QUALIFICATION_CHANGED_DURING_PASSIVE_GRAPH")
                graph_check = validate_passive_graph_evidence(qualification, graph_result)
                graph_check["qualification_sha256"] = qualification_sha
                graph_check["graph_audit_sha256"] = sha(graph_output)
                save(args.output / "graph_independent_check.json", graph_check)
                after_meta, after_raw = environment.get_costmap()
                expected_cost = contract.strict_json(context / "controlled_costmap_identity.json")
                after_id = identity(content_payload(after_meta, after_raw))
                h0_after = (after_raw == first_raw and after_id == expected_cost["content_id"] and
                            after_meta["frame_id"] == first_meta["frame_id"] and
                            after_meta["geometry"] == first_meta["geometry"])
                h0_summary = {"h0_before_graph": "PASS", "h0_after_graph": "PASS" if h0_after else "FAIL",
                              "first_before_id": first_id, "second_before_id": second_id,
                              "after_graph_id": after_id, "expected_id": expected_cost["content_id"],
                              "raw_bytes_equal": after_raw == first_raw,
                              "geometry_equal": after_meta["geometry"] == first_meta["geometry"]}
                save(args.output / "h0_check_summary.json", h0_summary)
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
                result.update({"passive_probe_sha256": sha(args.passive_probe),
                               "passive_graph_command": command,
                               "passive_graph_returncode": completed.returncode,
                               "passive_graph_result": graph_result,
                               "passive_graph_audit_path": str(graph_output),
                               "qualification_sha256": qualification_sha,
                               "complete_preflight_status": "PASS",
                               "graph_independent_check": graph_check,
                               "h0_after_graph": "PASS",
                               "planner_active_after_graph": True,
                               "graph_identity_after_probe": True})
        if mode == "PREPARE_ONLY":
            result["status"] = "PASS"
        else:
            require(result.get("complete_preflight_status") == "PASS",
                    "COMPLETE_PREFLIGHT_NOT_PASSED")
            runner = C3RealControlledQueryRunner(
                environment=environment, executable=args.probe,
                deployment_image_id=args.deployment_image_id, outer_timeout=90.0)
            result["runner_invocation_count"] = 1
            execution = runner.run(request_path, audit_path, context)
            observation = execution.execution_observation
            result.update({
                "runner_returncode": execution.returncode,
                "execution_observation": execution_observation_to_json(observation),
                "execution_status": observation.execution_status,
            })
            require(audit_path.is_file() and not audit_path.is_symlink(), "AUDIT_MISSING")
            audit = contract.strict_json(audit_path)
            result["audit_sha256"] = sha(audit_path)
            action = audit.get("action", {})
            submission_count = audit.get("submission_count")
            require(type(submission_count) is int and submission_count == 1,
                    "ACTION_SUBMISSION_COUNT_NOT_ONE")
            result["action_submission_count"] = submission_count
            result["real_action_submitted"] = True
            result["action_terminal_confirmed"] = action.get("action_terminal_confirmed")
            result["effective_query_status"] = action.get("effective_query_status")
            result["query_validity"] = action.get("query_validity")
            proof_observation, proof = build_execution_proof_from_runner(
                execution, build_verified_execution_proof,
                plan, request_path, audit_path, problem.directory, context)
            require(proof_observation is observation, "EXECUTION_OBSERVATION_IDENTITY_CHANGED")
            save(work / "execution_proof.json", proof)
            result["execution_proof_path"] = str(work / "execution_proof.json")
            result["execution_proof_status"] = proof["execution_verification_status"]
            result["formal_qualification"] = proof["formal_qualification"]
            if action.get("effective_query_status") == "SUCCESS":
                config = problem.loaded["configuration"]["values"]
                independent = independent_path_cost(request, action, config)
                result["independent_cost"] = independent
                result["reported_reference_cost"] = action.get("reference_cost")
                require(abs(float(action["reference_cost"]) - independent["reference_cost"]) <=
                        max(float(config["cost_epsilon"]), 1e-9),
                        "INDEPENDENT_COST_MISMATCH")
                result["independent_cost_validation"] = "PASS"
            else:
                result["independent_cost_validation"] = "NOT_APPLICABLE_NON_SUCCESS"
            result["status"] = "PASS"
    except Exception as error:
        pending_error = error
        result.update({"status": "FAIL", "error": f"{type(error).__name__}: {error}"})
    finally:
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
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    if pending_error is not None:
        raise pending_error
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
