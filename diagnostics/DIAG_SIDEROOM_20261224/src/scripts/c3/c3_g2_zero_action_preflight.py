#!/usr/bin/env python3
"""G2 controlled-context and zero-action preflight.

This intentionally never starts the probe and never creates an Action client.
It only establishes the owned fixed planner context and validates an in-memory
C3 request binding before any batch/attempt publication.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "c2"))
sys.path.insert(0, str(ROOT / "scripts" / "c3"))

import rclpy
from batch_attempt_contract import create_batch_plan, validate_batch_plan
from c1_problem_reader import read_c1_problem, plain, c1
from c3_controlled_request_adapter import (adapt_controlled_request,
                                           build_frozen_controlled_request,
                                           validate_c3_bound_request)
from planner_environment import ControlledPlannerEnvironment
from reference_context import content_payload, identity, validate_context


def write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--problem", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--controlled-executable", type=Path, required=True)
    args = ap.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    problem = read_c1_problem(args.problem)
    rclpy.init()
    environment = None
    result = {
        "schema": "tag_ch2_c3_2_2_c2_g2_zero_action_v1",
        "status": "INCOMPLETE",
        "evidence_type": "REAL_ROS_VERIFIED",
        "problem_id": problem.problem_id,
        "compute_path_action_submitted": False,
        "navigate_action_submitted": "NOT_VERIFIED",
        "clear_service_calls": "NOT_VERIFIED",
        "independent_action_traffic_observed": "NOT_VERIFIED",
        "real_action_submitted": False,
    }
    try:
        environment = ControlledPlannerEnvironment(
            problem, args.output / "environment", args.controlled_executable)
        before, graph = environment.start()
        target, context_report = environment.establish(before, graph, controlled=True)
        target = Path(target)
        result.update({
            "context_directory": str(target),
            "reference_context_id": json.loads((target / "context_manifest.json").read_text())["reference_context_id"],
            "context_validation": validate_context(target, problem.directory, controlled=True),
            "context_establish_report": context_report,
        })
        runtime_identity, qualification = environment._controlled_pre_query_qualification(target)
        result["pre_query_qualification"] = qualification
        result["planner_implementation_identity"] = runtime_identity["implementation_identity"]

        # Two read-only observations prove the H0 content identity remains stable.
        first_meta, first_raw = environment.get_costmap()
        environment.spin(0.4)
        second_meta, second_raw = environment.get_costmap()
        first_id = identity(content_payload(first_meta, first_raw))
        second_id = identity(content_payload(second_meta, second_raw))
        target_cost = json.loads((target / "controlled_costmap_identity.json").read_text())
        result["h0_preflight"] = {
            "status": "PASS" if first_id == second_id == target_cost["content_id"] else "FAIL",
            "target_content_id": target_cost["content_id"],
            "first_content_id": first_id,
            "second_content_id": second_id,
            "metadata_equal": first_meta == second_meta,
        }
        if result["h0_preflight"]["status"] != "PASS":
            raise RuntimeError("H0 content identity changed during preflight")

        # Build and validate only an in-memory request. No batch/ledger is published.
        plan = create_batch_plan(problem.directory, target, str(uuid.uuid4()))
        validate_batch_plan(plan, problem.directory, target)
        relation_index = plan["ordered_relations"][0]["relation_index"]
        c2_request = build_frozen_controlled_request(plan, relation_index, problem.directory, target)
        c3_request = adapt_controlled_request(plan, c2_request, relation_index,
                                              problem.directory, target)
        validate_c3_bound_request(plan, c3_request, problem.directory, target)
        write(args.output / "non_executed_frozen_request.json", c3_request)
        result.update({
            "c3_frozen_request_preflight": "PASS",
            "request_sha256": c1.sha(c1.encoded(c3_request)),
            "batch_published": False,
            "attempt_published": False,
            "compute_path_submission_count": 0,
            "zero_action_code_path_verified": True,
            "status": "PASS",
        })
    except Exception as exc:
        result.update({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        if environment is not None:
            try:
                environment.close()
                result["cleanup"] = environment.cleanup_report
            except Exception as exc:
                result.update({"status": "FAIL", "cleanup_error": f"{type(exc).__name__}: {exc}"})
        problem.assert_source_unchanged()
        write(args.output / "zero_action_result.json", result)
        if rclpy.ok():
            rclpy.shutdown()
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
