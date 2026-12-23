#!/usr/bin/env python3
"""Strict C1/C2 frozen request binding and historical C2 compatibility tests."""
from __future__ import annotations

import argparse
import copy
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "c3"))
sys.path.insert(0, str(ROOT / "c2"))
from batch_attempt_contract import ContractError, create_batch_plan
from c1_problem_reader import c1, plain, read_c1_problem
from c3_controlled_request_adapter import adapt_controlled_request, validate_c3_bound_request


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def expect_fail(fn, reason: str, label: str) -> None:
    try:
        fn()
    except (ContractError, ValueError) as error:
        require(reason in str(error), f"{label}: wrong failure: {error}")
    else:
        raise RuntimeError(f"{label}: unexpectedly accepted")


def frozen_request(problem_dir: Path, context_dir: Path, relation_index: int) -> dict:
    problem = read_c1_problem(problem_dir)
    relation = plain(problem.loaded["relations"][relation_index])
    values = plain(problem.loaded["configuration"]["values"])
    source_planner = plain(problem.loaded["configuration"]["source_identity"]["planner"])
    manifest = c1.strict_json(context_dir / "context_manifest.json")
    cost = c1.strict_json(context_dir / "controlled_costmap_identity.json")
    runtime = c1.strict_json(context_dir / "planner_runtime_configuration.json")
    return {
        "problem_id": problem.problem_id,
        "reference_context_id": manifest["reference_context_id"],
        "baseline_hash": cost["content_id"],
        "baseline_frame_id": cost["metadata"]["frame_id"],
        "baseline_geometry": cost["metadata"]["geometry"],
        "planner_configuration_identity": runtime["configuration_identity"],
        "relation_identity": c1.sha(c1.encoded(relation)),
        "source_node_id": int(relation["source_node_id"]),
        "target_node_id": int(relation["target_node_id"]),
        "start": {"x": relation["requested_start_x"], "y": relation["requested_start_y"],
                  "yaw": relation["requested_start_yaw"], "frame_id": relation["frame_id"]},
        "goal": {"x": relation["requested_goal_x"], "y": relation["requested_goal_y"],
                 "yaw": relation["requested_goal_yaw"], "frame_id": relation["frame_id"]},
        "action_name": "/reference" + source_planner["action_name"],
        "planner_id": relation["planner_id"],
        "use_start": relation["planner_use_start"] == "true",
        "target_information_gain": relation["target_information_gain"],
        "heuristic_cost": relation["heuristic_cost"],
        "unified_cost": {"w_d": values["distance_weight"], "r_s": values["sensor_range_m"],
                         "gamma": values["gain_exponent"], "epsilon": values["cost_epsilon"]},
        "query_id": int(relation["source_node_id"]) * 100 + int(relation["target_node_id"]) + 1,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174099")
    relation = plan["ordered_relations"][0]
    relation_index = relation["relation_index"]
    c2 = frozen_request(args.problem, args.context, relation_index)
    bound = adapt_controlled_request(plan, c2, relation_index, args.problem, args.context)
    require(bound["c3_attempt_binding_schema"] == "tag_ch2_c3_attempt_binding_v1" and
            bound["batch_id"] == plan["batch_id"] and bound["attempt_sequence"] == 0 and
            bound["query_id"] == 1 and bound["source_node_id"] == relation["source_node_id"] and
            bound["target_node_id"] == relation["target_node_id"] and
            isinstance(bound["start"]["x"], float),
            "F1 valid frozen request binding and ordinary JSON floats")
    require(validate_c3_bound_request(plan, bound, args.problem, args.context) is bound,
            "F1 valid frozen request validation")

    negatives = [
        ("start.x", lambda value: value["start"].__setitem__("x", value["start"]["x"] + 1.0)),
        ("goal.yaw", lambda value: value["goal"].__setitem__("yaw", value["goal"]["yaw"] + 1.0)),
        ("unified_cost.w_d", lambda value: value["unified_cost"].__setitem__("w_d", value["unified_cost"]["w_d"] * 10.0)),
        ("planner_configuration_identity", lambda value: value.__setitem__("planner_configuration_identity", "f" * 64)),
        ("baseline_hash", lambda value: value.__setitem__("baseline_hash", "e" * 64)),
        ("baseline_geometry.width", lambda value: value["baseline_geometry"].__setitem__("width", value["baseline_geometry"]["width"] + 1)),
    ]
    for label, mutate in negatives:
        bad = copy.deepcopy(c2); mutate(bad)
        expect_fail(lambda bad=bad: adapt_controlled_request(
            plan, bad, relation_index, args.problem, args.context),
            f"frozen field mismatch: {label}", f"F1 negative {label}")

    partial = copy.deepcopy(c2); partial["batch_id"] = "x"
    expect_fail(lambda: adapt_controlled_request(
        plan, partial, relation_index, args.problem, args.context),
        "partial or caller-supplied C3 binding", "partial C3 binding")
    bad_bound = copy.deepcopy(bound); bad_bound["attempt_id"] = "f" * 64
    expect_fail(lambda: validate_c3_bound_request(
        plan, bad_bound, args.problem, args.context),
        "attempt/query identity mismatch", "C3 attempt mismatch")

    require("c3_attempt_binding_schema" not in c2 and "batch_id" not in c2,
            "historical C2 request was mutated")
    print("PASS F1_valid_actual_C1_C2_frozen_request")
    for label, _ in negatives:
        print("PASS F1_reject_" + label)
    print("PASS T9_c3_identity_binding")
    print("PASS T10_historical_c2_compatibility")
    print("PASS T11_ordinary_json_evidence_values")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
