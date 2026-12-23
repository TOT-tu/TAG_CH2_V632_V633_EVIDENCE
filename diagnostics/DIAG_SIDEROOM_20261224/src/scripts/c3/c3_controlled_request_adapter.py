"""C3-2.2-A adapter for binding a validated C2 controlled request to an attempt.

The adapter only copies and validates frozen C2 request data.  It does not
recompute a relation, risk, cost, or any Action result.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from batch_attempt_contract import attempt_identity, fail, strict_json, validate_batch_plan
from c1_problem_reader import c1, plain, read_c1_problem
import reference_context
from reference_data import binary64_equal


C3_BINDING_SCHEMA = "tag_ch2_c3_attempt_binding_v1"


def _binary64_field(actual: Any, expected: Any, field: str) -> None:
    if not binary64_equal(actual, expected):
        fail(f"C2 request frozen field mismatch: {field}")


def _exact_json(actual: Any, expected: Any, field: str) -> None:
    if type(actual) is not type(expected):
        fail(f"C2 request frozen field mismatch: {field}")
    if isinstance(expected, float):
        _binary64_field(actual, expected, field)
    elif isinstance(expected, dict):
        if actual.keys() != expected.keys():
            fail(f"C2 request frozen field mismatch: {field}")
        for key in expected:
            _exact_json(actual[key], expected[key], f"{field}.{key}")
    elif isinstance(expected, list):
        if len(actual) != len(expected):
            fail(f"C2 request frozen field mismatch: {field}")
        for index, value in enumerate(expected):
            _exact_json(actual[index], value, f"{field}[{index}]")
    elif actual != expected:
        fail(f"C2 request frozen field mismatch: {field}")


def _frozen_request_fields(plan: dict[str, Any], relation_index: int,
                           problem_dir: Path, context_dir: Path) -> dict[str, Any]:
    problem_dir = Path(problem_dir)
    context_dir = Path(context_dir)
    validate_batch_plan(plan, problem_dir, context_dir)
    problem = read_c1_problem(problem_dir)
    try:
        reference_context.validate_context(context_dir, problem.directory, controlled=True)
    except Exception as error:
        fail(f"C2 context validation failed: {error}")
    if type(relation_index) is not int or relation_index < 0:
        fail("relation_index must be a non-negative integer")
    relations = [plain(value) for value in problem.loaded["relations"]]
    if relation_index >= len(relations):
        fail("relation_index is not in the frozen C1 relation table")
    relation = relations[relation_index]
    planned = next((item for item in plan["ordered_relations"]
                    if item["relation_index"] == relation_index), None)
    if planned is None:
        fail("relation_index is not in the validated C3 batch plan")
    manifest = strict_json(context_dir / "context_manifest.json")
    cost = strict_json(context_dir / "controlled_costmap_identity.json")
    runtime = strict_json(context_dir / "planner_runtime_configuration.json")
    values = plain(problem.loaded["configuration"]["values"])
    source_planner = plain(problem.loaded["configuration"]["source_identity"]["planner"])
    expected_identity = c1.sha(c1.encoded(relation))
    fields = {
        "problem_id": problem.problem_id,
        "reference_context_id": manifest["reference_context_id"],
        "baseline_hash": cost["content_id"],
        "baseline_frame_id": cost["metadata"]["frame_id"],
        "baseline_geometry": cost["metadata"]["geometry"],
        "planner_configuration_identity": runtime["configuration_identity"],
        "relation_identity": expected_identity,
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
    }
    if (planned["relation_identity"] != expected_identity or
            planned["source_node_id"] != fields["source_node_id"] or
            planned["target_node_id"] != fields["target_node_id"]):
        fail("validated C3 plan does not match frozen C1 relation")
    problem.assert_source_unchanged()
    return {"relation": relation, "planned": planned, "fields": fields}


def build_frozen_controlled_request(plan: dict[str, Any], relation_index: int,
                                    problem_dir: Path, context_dir: Path) -> dict[str, Any]:
    """Build the C2-shaped request fields solely from strict frozen sources."""
    frozen = _frozen_request_fields(plan, relation_index, problem_dir, context_dir)
    relation = frozen["relation"]
    request = json.loads(json.dumps(frozen["fields"], ensure_ascii=False, allow_nan=False))
    request["query_id"] = int(relation["source_node_id"]) * 100 + int(relation["target_node_id"]) + 1
    return request


def verify_frozen_controlled_request(plan: dict[str, Any], request: dict[str, Any],
                                     relation_index: int, problem_dir: Path,
                                     context_dir: Path) -> dict[str, Any]:
    """Verify a request against strict C1/C2 sources; never dispatch an Action."""
    frozen = _frozen_request_fields(plan, relation_index, problem_dir, context_dir)
    for field, value in frozen["fields"].items():
        if field not in request:
            fail(f"C2 request missing frozen field: {field}")
        _exact_json(request[field], value, field)
    return frozen


def adapt_controlled_request(plan: dict[str, Any], c2_request: dict[str, Any],
                             relation_index: int, problem_dir: Path,
                             context_dir: Path) -> dict[str, Any]:
    """Return ordinary-JSON C3 request metadata bound before Action submission."""
    if not isinstance(c2_request, dict):
        fail("C2 controlled request must be an object")
    verified = verify_frozen_controlled_request(
        plan, c2_request, relation_index, problem_dir, context_dir)
    relation = verified["planned"]
    c3_fields = ("c3_attempt_binding_schema", "batch_id", "relation_index",
                 "attempt_sequence", "attempt_id")
    supplied = [field for field in c3_fields if field in c2_request]
    if supplied:
        fail("C2 request must not contain partial or caller-supplied C3 binding")
    sequence = relation["planned_sequence"]
    identity = attempt_identity(plan, relation_index, sequence, 1, sequence + 1)
    output = json.loads(json.dumps(c2_request, ensure_ascii=False, allow_nan=False))
    output.update({
        "c3_attempt_binding_schema": C3_BINDING_SCHEMA,
        "batch_id": plan["batch_id"],
        "relation_index": relation_index,
        "attempt_sequence": sequence,
        "attempt_id": identity["attempt_id"],
        "query_id": sequence + 1,
    })
    return output


def validate_c3_bound_request(plan: dict[str, Any], request: dict[str, Any],
                              problem_dir: Path, context_dir: Path) -> dict[str, Any]:
    """Validate the binding fields without changing ordinary C2 request values."""
    if not isinstance(request, dict):
        fail("C3 controlled request must be an object")
    required = ("c3_attempt_binding_schema", "batch_id", "relation_index", "attempt_sequence", "attempt_id")
    if any(field not in request for field in required):
        fail("C3 request binding is incomplete")
    if request["c3_attempt_binding_schema"] != C3_BINDING_SCHEMA or request["batch_id"] != plan["batch_id"]:
        fail("C3 request binding schema or batch identity mismatch")
    relation_index = request["relation_index"]
    relation = next((item for item in plan["ordered_relations"]
                     if item["relation_index"] == relation_index), None)
    if relation is None or request["attempt_sequence"] != relation["planned_sequence"]:
        fail("C3 request sequence does not match planned relation")
    expected = attempt_identity(plan, relation_index, relation["planned_sequence"], 1,
                                relation["planned_sequence"] + 1)
    if request["attempt_id"] != expected["attempt_id"] or request.get("query_id") != relation["planned_sequence"] + 1:
        fail("C3 request attempt/query identity mismatch")
    for field in ("problem_id", "reference_context_id", "relation_identity", "source_node_id", "target_node_id"):
        if request.get(field) != (plan[field] if field in ("problem_id", "reference_context_id")
                                  else relation[field]):
            fail(f"C3 request identity mismatch: {field}")
    verify_frozen_controlled_request(plan, request, relation_index, problem_dir, context_dir)
    return request
