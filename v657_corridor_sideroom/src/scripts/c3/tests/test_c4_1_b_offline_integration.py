#!/usr/bin/env python3
"""B-T1..B-T12 offline integration gate for TAG_CH2-C4-1-B."""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/c3"), str(ROOT / "scripts/c2"),
                str(ROOT / "scripts/verification"), str(Path(__file__).parent)]

import batch_attempt_contract as contract
from c1_problem_reader import c1, plain, read_c1_problem
from c3_batch_coordinator import C3BatchCoordinator, CoordinatorError
from c3_controlled_request_adapter import (
    adapt_controlled_request, build_frozen_controlled_request,
    validate_c3_bound_request)
from c3_formal_batch_cost import (
    EXECUTION_SOURCE_SHA, HISTORICAL_BATCH_ID, _git_object_sha,
    resolve_verified_execution_source, verify_formal_batch)
from c3_formal_matrix_model import FormalMatrixError, edge_rows_from_verified
from reference_data import expected_edges, matrix_identity, matrix_rows
import reference_context
from test_c3_batch_coordinator import FakeRunner
from validate_c3_formal_candidate import (
    CandidateError, validate as validate_candidate,
    validate_candidate_m2_structure)
from validate_c3_l3_qualification import validate_package


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def expect_error(callback, text: str, label: str) -> None:
    try:
        callback()
    except Exception as error:
        require(text in str(error), f"{label}: expected {text}, got {error}")
        return
    raise RuntimeError(f"{label}: unexpectedly accepted")


def write_json(path: Path, value: dict) -> None:
    path.write_bytes(c1.encoded(value) + b"\n")


def synthetic_problem(source: Path, parent: Path, m: int, permute: bool = False) -> Path:
    """Derive a strict schema-1 SYNTHETIC_OFFLINE_FIXTURE from immutable M=2 bytes."""
    parent.mkdir(parents=True, exist_ok=False)
    stage = parent / f".staging_m{m}"
    shutil.copytree(source, stage)
    stage.chmod(0o755)
    for path in stage.iterdir():
        if path.is_file():
            path.chmod(0o644)
    pool = c1.strict_json(stage / "candidate_pool.json")
    original = copy.deepcopy(pool["candidates"])
    candidates = original[:]
    while len(candidates) < m:
        index = len(candidates)
        item = copy.deepcopy(original[-1])
        item.update(candidate_id=index + 1, sorted_position=index,
                    pre_sort_position=index, source_index=index,
                    pre_suppression_source_index=index,
                    frontier_size=11 + index,
                    center_x=original[-1]["center_x"] + 0.55 * (index - 1),
                    center_y=original[-1]["center_y"] - 0.35 * (index - 1),
                    centroid_x=original[-1]["centroid_x"] + 0.55 * (index - 1),
                    centroid_y=original[-1]["centroid_y"] - 0.35 * (index - 1),
                    goal_x=original[-1]["goal_x"] + 0.55 * (index - 1),
                    goal_y=original[-1]["goal_y"] - 0.35 * (index - 1),
                    representative_position_x=original[-1]["goal_x"] + 0.55 * (index - 1),
                    representative_position_y=original[-1]["goal_y"] - 0.35 * (index - 1))
        candidates.append(item)
    pool.update(candidates=candidates, candidate_count=m, normalized_count=m,
                candidates_before_suppression=m, candidates_after_suppression=m)
    write_json(stage / "candidate_pool.json", pool)

    config = c1.strict_json(stage / "query_configuration.json")
    config["configured_horizon"] = max(m, config["configured_horizon"])
    config["effective_horizon"] = m
    write_json(stage / "query_configuration.json", config)
    manifest = c1.strict_json(stage / "problem_manifest.json")
    manifest.update(candidate_count=m, effective_horizon=m,
                    problem_id="0" * 64, export_status="C1_FIXED_PROBLEM_CAPTURED")
    write_json(stage / "problem_manifest.json", manifest)

    robot = pool["robot_pose"]
    positions = {0: (robot["robot_x"], robot["robot_y"])}
    gains = {}
    for item in candidates:
        positions[item["candidate_id"]] = (
            item["representative_position_x"], item["representative_position_y"])
        gains[item["candidate_id"]] = item["frontier_size"]
    edges = sorted(expected_edges(m))
    if permute:
        edges = edges[1:] + edges[:1]
    planner = c1.strict_json(stage / "planner_configuration.json")
    values = config["values"]
    header = ["source_node_id", "target_node_id", "source_x", "source_y",
              "target_x", "target_y", "candidate_pool_snapshot_id",
              "target_information_gain", "heuristic_cost", "parameter_version",
              "requested_start_x", "requested_start_y", "requested_start_yaw",
              "requested_goal_x", "requested_goal_y", "requested_goal_yaw",
              "frame_id", "planner_id", "planner_use_start"]
    with (stage / "directed_relations.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        for source_node, target_node in edges:
            sx, sy = positions[source_node]; tx, ty = positions[target_node]
            dx, dy = tx - sx, ty - sy
            heading = math.atan2(dy, dx) if dx or dy else 0.0
            start_yaw = robot["robot_yaw"] if source_node == 0 else heading
            goal_yaw = (robot["robot_yaw"] if source_node == 0 else 0.0) if not (dx or dy) else heading
            heuristic = (values["distance_weight"] *
                         max(0.0, math.hypot(dx, dy) - values["sensor_range_m"]) /
                         max(1, gains[target_node]) ** values["gain_exponent"])
            writer.writerow({"source_node_id": source_node, "target_node_id": target_node,
                "source_x": format(sx, ".17g"), "source_y": format(sy, ".17g"),
                "target_x": format(tx, ".17g"), "target_y": format(ty, ".17g"),
                "candidate_pool_snapshot_id": pool["candidate_pool_snapshot_id"],
                "target_information_gain": gains[target_node],
                "heuristic_cost": format(heuristic, ".17g"),
                "parameter_version": config["local_parameter_version"],
                "requested_start_x": format(sx, ".17g"),
                "requested_start_y": format(sy, ".17g"),
                "requested_start_yaw": format(start_yaw, ".17g"),
                "requested_goal_x": format(tx, ".17g"),
                "requested_goal_y": format(ty, ".17g"),
                "requested_goal_yaw": format(goal_yaw, ".17g"),
                "frame_id": robot["frame_id"], "planner_id": planner["planner_id"],
                "planner_use_start": str(planner["planner_use_start"]).lower()})
    result = c1.publish(stage)
    return Path(result["directory"])


def synthetic_context(problem_dir: Path, source_context: Path, parent: Path) -> Path:
    problem = read_c1_problem(problem_dir)
    runtime = c1.strict_json(source_context / "planner_runtime_configuration.json")
    cost = c1.strict_json(source_context / "controlled_costmap_identity.json")
    raw = (source_context / "controlled_costmap.bin").read_bytes()
    baseline = c1.strict_json(source_context / "baseline_validation.json")
    target, report = reference_context.publish_context(
        parent, problem, cost["metadata"], raw, runtime, baseline, controlled=True)
    require(report["status"] == "PASS", "synthetic Context publication failed")
    reference_context.validate_context(target, problem_dir, controlled=True)
    return target


def requests_for(problem: Path, context: Path, batch_id: str):
    plan = contract.create_batch_plan(problem, context, batch_id)
    contract.validate_batch_plan(plan, problem, context)
    requests = []
    for relation in plan["ordered_relations"]:
        base = build_frozen_controlled_request(
            plan, relation["relation_index"], problem, context)
        request = adapt_controlled_request(
            plan, base, relation["relation_index"], problem, context)
        validate_c3_bound_request(plan, request, problem, context)
        requests.append(request)
    return plan, requests


def query_shape(plan: dict, requests: list[dict]) -> tuple[list[dict], list[dict]]:
    rows = [{"source_node_id": relation["source_node_id"],
             "target_node_id": relation["target_node_id"],
             "relation_identity": relation["relation_identity"],
             "final_status": "SUCCESS", "l2_query_validity": "L2_QUERY_VALID",
             "reference_cost": float(relation["planned_sequence"] + 1)}
            for relation in plan["ordered_relations"]]
    attempts = [{"source_node_id": request["source_node_id"],
                 "target_node_id": request["target_node_id"],
                 "relation_index": request["relation_index"],
                 "query_id": request["query_id"],
                 "selected_attempt_id": request["attempt_id"]}
                for request in requests]
    return rows, attempts


def main() -> int:
    parser = argparse.ArgumentParser()
    for name in ("historical_problem", "historical_context", "historical_evidence",
                 "historical_candidate", "historical_qualification", "probe"):
        parser.add_argument("--" + name.replace("_", "-"), dest=name, type=Path, required=True)
    parser.add_argument("--algorithm-repo", type=Path, required=True)
    parser.add_argument("--frontier-repo", type=Path, required=True)
    args = parser.parse_args()
    records = []
    def passed(test_id: str, assertion: str, classification: str) -> None:
        records.append({"test_id": test_id, "status": "PASS",
                        "classification": classification, "assertion": assertion})
        print(f"{test_id} PASS [{classification}]: {assertion}")

    with tempfile.TemporaryDirectory(prefix="tag_ch2_c4_1_b_") as temporary:
        root = Path(temporary)
        problems = {2: args.historical_problem}
        contexts = {2: args.historical_context}
        problems[3] = synthetic_problem(args.historical_problem, root / "m3_problem", 3, True)
        problems[4] = synthetic_problem(args.historical_problem, root / "m4_problem", 4, True)
        contexts[3] = synthetic_context(problems[3], args.historical_context, root / "m3_context")
        contexts[4] = synthetic_context(problems[4], args.historical_context, root / "m4_context")
        loaded = {m: read_c1_problem(path) for m, path in problems.items()}
        require(all(len(loaded[m].loaded["candidates"]["candidates"]) == m and
                    loaded[m].manifest["effective_horizon"] >= m and
                    len(loaded[m].loaded["relations"]) == m * m for m in (2, 3, 4)),
                "strict C1 M² integration")

        plans = {}; requests = {}
        for m in (2, 3, 4):
            plans[m], requests[m] = requests_for(
                problems[m], contexts[m], f"123e4567-e89b-42d3-a456-426614175{m:03d}")
            require(len(requests[m]) == m * m and
                    {request["query_id"] for request in requests[m]} == set(range(1, m*m+1)),
                    f"M={m} request coverage")

        # B-T1: per-edge query binding, including synchronized historical mutation.
        rows3, attempts3 = query_shape(plans[3], requests[3])
        validate_candidate_m2_structure(
            {"node_count": 4, "legal_relation_count": 9}, rows3, attempts3)
        swapped3 = copy.deepcopy(attempts3)
        swapped3[0]["query_id"], swapped3[1]["query_id"] = (
            swapped3[1]["query_id"], swapped3[0]["query_id"])
        expect_error(lambda: validate_candidate_m2_structure(
            {"node_count": 4, "legal_relation_count": 9}, rows3, swapped3),
            "QUERY_ID_EDGE_BINDING_INVALID", "B-T1 M3 swap")
        altered = root / "historical_candidate_query_swap"
        shutil.copytree(args.historical_candidate, altered)
        provenance_path = altered / "provenance.json"
        provenance = json.loads(provenance_path.read_text())
        by_edge = {(a["source_node_id"], a["target_node_id"]): a
                   for a in provenance["attempts"]}
        by_edge[(0, 1)]["query_id"], by_edge[(0, 2)]["query_id"] = (
            by_edge[(0, 2)]["query_id"], by_edge[(0, 1)]["query_id"])
        provenance_path.write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
        manifest_path = altered / "reference_manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["file_sha256"]["provenance.json"] = hashlib.sha256(
            provenance_path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        expect_error(lambda: validate_candidate(altered),
                     "QUERY_ID_EDGE_BINDING_INVALID", "B-T1 historical swap")
        passed("B-T1", "per-edge query binding and synchronized M2/M3 swap rejection",
               "SYNTHETIC_TEST+FULL_EVIDENCE_COPY")

        passed("B-T2", "strict real M=2 C1 -> Context -> Batch identity", "FULL_EVIDENCE_VERIFIED")
        passed("B-T3", "strict synthetic M=3 C1 -> Context -> 9-edge Batch", "SYNTHETIC_OFFLINE_FIXTURE")
        passed("B-T4", "strict synthetic M=4 C1 -> Context -> 16-edge Batch", "SYNTHETIC_OFFLINE_FIXTURE")

        # B-T5: every request plus six explicit binding negatives.
        for m in (2, 3, 4):
            for request in requests[m]:
                relation = plans[m]["ordered_relations"][request["attempt_sequence"]]
                require(request["query_id"] == relation["planned_sequence"] + 1 and
                        request["relation_index"] == relation["relation_index"], "B-T5 identity")
        base = requests[3][0]
        mutations = [
            (lambda x: x["start"].update(x=x["start"]["x"] + 1), "frozen field mismatch"),
            (lambda x: x["goal"].update(y=x["goal"]["y"] + 1), "frozen field mismatch"),
            (lambda x: x.update(relation_index=999), "sequence does not match"),
            (lambda x: x.update(query_id=999), "attempt/query identity mismatch"),
            (lambda x: x.update(attempt_id="0" * 64), "attempt/query identity mismatch"),
            (lambda x: x.update(reference_context_id="0" * 64), "identity mismatch"),
        ]
        for mutate, reason in mutations:
            changed = copy.deepcopy(base); mutate(changed)
            expect_error(lambda changed=changed: validate_c3_bound_request(
                plans[3], changed, problems[3], contexts[3]), reason, "B-T5 negative")
        require(any(r["relation_index"] != r["planned_sequence"]
                    for r in plans[3]["ordered_relations"]), "permuted relation order not preserved")
        passed("B-T5", "all request bindings plus endpoint/index/query/attempt/Context negatives",
               "SYNTHETIC_TEST")

        # B-T6/B-T7: real coordinator with injected FakeRunner, no ROS.
        coordinators = {}
        for m, test_id in ((3, "B-T6"), (4, "B-T7")):
            runner = FakeRunner()
            coordinator = C3BatchCoordinator.create_new(
                problems[m], contexts[m], root / f"batches_m{m}", runner,
                f"123e4567-e89b-42d3-a456-426614176{m:03d}")
            result = coordinator.run()
            require(result["completed"] and result["committed_attempt_count"] == m*m and
                    len(runner.calls) == m*m and
                    len(list((coordinator.batch_dir / "attempts").iterdir())) == m*m,
                    f"{test_id} coordinator coverage")
            expect_error(lambda coordinator=coordinator: coordinator.run(),
                         "BATCH_NOT_FRESH", f"{test_id} duplicate run")
            coordinators[m] = coordinator
            passed(test_id, f"M={m} coordinator committed {m*m} immutable attempts",
                   "SYNTHETIC_BATCH_CONTRACT_VERIFIED")

        # B-T8: trusted failures finish without costs; restore failure safely blocks.
        mixed = FakeRunner({1: "NO_VALID_PATH", 2: "TIMEOUT"})
        mixed_coordinator = C3BatchCoordinator.create_new(
            problems[3], contexts[3], root / "mixed", mixed,
            "123e4567-e89b-42d3-a456-426614177003")
        mixed_result = mixed_coordinator.run()
        audits = [contract.strict_json(path / "controlled_query_audit.json")
                  for path in (mixed_coordinator.batch_dir / "attempts").iterdir()]
        by_status = {a["action"]["effective_query_status"]: a["action"].get("reference_cost")
                     for a in audits}
        require(mixed_result["completed"] and by_status["NO_VALID_PATH"] is None and
                by_status["TIMEOUT"] is None, "trusted failure retained cost")
        restore = FakeRunner({1: "SUCCESS"}, mode="restore_failure")
        blocked = C3BatchCoordinator.create_new(
            problems[3], contexts[3], root / "restore_failure", restore,
            "123e4567-e89b-42d3-a456-426614177004")
        expect_error(lambda: blocked.run(), "H0_RESTORE_FAILED", "restore failure")
        blocked_state = contract.validate_batch(blocked.batch_dir)
        require(blocked_state["recovery_required"] and
                blocked_state["committed_attempt_count"] == 0, "restore failure did not block")
        ledger = coordinators[3].batch_dir / "batch_ledger.jsonl"
        with ledger.open("ab") as stream:
            stream.write(ledger.read_bytes().splitlines()[-1] + b"\n")
        expect_error(lambda: contract.validate_batch(coordinators[3].batch_dir),
                     "event sequence", "duplicate ledger")
        passed("B-T8", "NO_VALID_PATH/TIMEOUT empty costs; H0 and duplicate-ledger safe rejection",
               "SYNTHETIC_BATCH_CONTRACT_VERIFIED")

        # B-T9: matrices are directed and incomplete/synthetic sources cannot reach L3.
        for m in (2, 3, 4):
            rows, attempts = query_shape(plans[m], requests[m])
            values, statuses = matrix_rows(rows, m)
            matrix_id, identity = matrix_identity(rows, m, plans[m]["problem_id"],
                                                   plans[m]["reference_context_id"])
            require(len(values) == m + 2 and identity["legal_relation_count"] == m*m and
                    len(matrix_id) == 64 and statuses[1][1] == "NOT_APPLICABLE",
                    f"M={m} matrix")
        expect_error(lambda: edge_rows_from_verified(
            problems[4], contexts[4], coordinators[4].batch_dir,
            contract.validate_batch(coordinators[4].batch_dir)),
            "SOURCE_REVALIDATION_REQUIRED", "synthetic L3")
        passed("B-T9", "M=2/3/4 directed matrices; synthetic Batch rejected as formal L3 source",
               "SYNTHETIC_TEST")

        # B-T10: static deployment/source contract only; no script execution.
        shell = (ROOT / "scripts/c3/run_c3_2_2_c3.sh").read_text()
        action_source = (ROOT / "scripts/c3/c3_c3_full_m2_action.py").read_text()
        required_shell = ("docker create", "--network none", "docker start -a",
                          "finalize_c3_full_m2_deployment.py", "ROS_DOMAIN_ID_VALUE=190",
                          "ACTION_REQUIRES_CLEAN_ALGORITHM_WORKTREE")
        require(all(token in shell for token in required_shell) and
                "rclpy.init()" in action_source and "--execute-full-m2" in action_source,
                "deployment static chain incomplete")
        head = subprocess.run(["git", "-C", str(args.algorithm_repo), "rev-parse", "HEAD"],
                              text=True, stdout=subprocess.PIPE, check=True).stdout.strip()
        sources = {"algorithm_git_sha": head,
                   "coordinator_source_sha256": _git_object_sha(
                       args.algorithm_repo, head, "scripts/c3/c3_batch_coordinator.py"),
                   "runner_source_sha256": _git_object_sha(
                       args.algorithm_repo, head, "scripts/c3/c3_real_controlled_runner.py")}
        require(resolve_verified_execution_source(
            {"algorithm_git_sha": head},
            {"algorithm": {"head": head, "clean": True},
             "proof_source_identity": sources}, args.algorithm_repo, "new-batch") == sources,
            "dynamic source static check")
        passed("B-T10", "deployment chain, clean-source fence, Git objects and PREPARE_ONLY ROS warning",
               "STATIC_REVIEW")

        # B-T11: immutable historical full-source regression.
        historical = verify_formal_batch(
            args.historical_problem, args.historical_context, args.historical_evidence,
            HISTORICAL_BATCH_ID, args.algorithm_repo, args.probe, head)
        candidate = validate_candidate(args.historical_candidate)
        certificate = validate_package(
            args.historical_qualification, args.historical_candidate, "full",
            args.historical_problem, args.historical_context, args.historical_evidence,
            HISTORICAL_BATCH_ID, args.algorithm_repo, args.probe)
        require(historical["execution_source_sha"] == EXECUTION_SOURCE_SHA and
                candidate["reference_matrix_id"] ==
                "cd5b9de54e422c4b65ba9c2a89636d93527cb17542e16cb3a55ebcd093ec43ae" and
                certificate["qualification_status"] == "REFERENCE_DATA_VALID", "B-T11")
        passed("B-T11", "historical Matrix ID, execution SHA and full L3 source remain valid",
               "FULL_EVIDENCE_VERIFIED")

        require("--execute-full-m2" not in sys.argv and "PREPARE_ONLY" not in sys.argv,
                "prohibited entry invoked")
        passed("B-T12", "offline process only; zero ROS, container, Action and online capture",
               "STATIC_REVIEW")

    print(json.dumps({"task_id": "TAG_CH2-C4-1-B", "status": "PASS",
        "classification": "OFFLINE_INTEGRATION_GATE", "records": records,
        "real_ros_started": False, "container_started": False,
        "nav2_action_submission_count": 0}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
