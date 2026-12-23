#!/usr/bin/env python3
"""T1-T11 offline acceptance for TAG_CH2-C4-1-A.

M=3/4 inputs in this file are SYNTHETIC_OFFLINE_FIXTURE only.  This test never
starts ROS and never invokes the real-action CLI entry point.
"""
from __future__ import annotations

import copy
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/c3"), str(ROOT / "scripts/c2"),
                str(ROOT / "scripts/verification")]

from c3_c3_full_m2_action import validate_formal_m2_plan
from c3_formal_batch_cost import (
    EXECUTION_SOURCE_SHA, HISTORICAL_BATCH_ID, FormalBatchError,
    _git_object_sha, _validate_proof, resolve_verified_execution_source,
    verify_formal_batch,
)
from reference_data import expected_edges, matrix_identity, matrix_rows
from validate_c3_formal_candidate import (
    validate as validate_candidate, validate_candidate_m2_structure)
from validate_c3_l3_qualification import validate_package, validate_structure


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def expect_error(callback, category: str) -> None:
    try:
        callback()
    except Exception as error:
        require(category in str(error), f"expected {category}, got {error}")
    else:
        raise RuntimeError(f"expected rejection: {category}")


def plan_fixture(m: int, permuted_indexes: bool = False):
    edges = sorted(expected_edges(m))
    indexes = list(range(m * m))
    if permuted_indexes:
        indexes = indexes[1:] + indexes[:1]
    relations = [
        {"source_node_id": edge[0], "target_node_id": edge[1],
         "relation_index": indexes[sequence], "planned_sequence": sequence}
        for sequence, edge in enumerate(edges)
    ]
    problem = SimpleNamespace(
        problem_id="1" * 64,
        loaded={"candidates": {"candidates": [{} for _ in range(m)]}},
    )
    plan = {"problem_id": problem.problem_id, "node_count": m + 1,
            "legal_relation_count": m * m, "ordered_relations": relations}
    requests = [
        {"source_node_id": relation["source_node_id"],
         "target_node_id": relation["target_node_id"],
         "relation_index": relation["relation_index"],
         "attempt_sequence": relation["planned_sequence"],
         "query_id": relation["planned_sequence"] + 1}
        for relation in relations
    ]
    return problem, plan, requests


def edge_rows(m: int) -> list[dict]:
    return [
        {"source_node_id": source, "target_node_id": target,
         "relation_identity": hashlib.sha256(f"{source}->{target}".encode()).hexdigest(),
         "final_status": "SUCCESS", "l2_query_validity": "L2_QUERY_VALID",
         "reference_cost": float(source * 100 + target)}
        for source, target in sorted(expected_edges(m))
    ]


def package_fixture(root: Path, m: int) -> Path:
    package = root / f"package_m{m}"; package.mkdir()
    ids = {"problem_id": "1" * 64, "reference_context_id": "2" * 64,
           "batch_id": "synthetic-batch", "reference_matrix_id": "3" * 64}
    candidate_files = {"edge_reference_costs.csv", "reference_matrix.csv",
                       "reference_status_matrix.csv", "reference_manifest.json",
                       "provenance.json", "validation_report.json"}
    attempts = [{"source_node_id": edge[0], "target_node_id": edge[1],
        "relation_index": sequence, "query_id": sequence + 1,
        "relation_identity": hashlib.sha256(f"relation:{edge}".encode()).hexdigest(),
        "attempt_id": hashlib.sha256(f"attempt:{edge}".encode()).hexdigest()}
        for sequence, edge in enumerate(sorted(expected_edges(m)))]
    evidence = {"problem_id": ids["problem_id"],
                "reference_context_id": ids["reference_context_id"],
                "batch_id": ids["batch_id"], "attempts": attempts}
    report = {"reference_matrix_id": ids["reference_matrix_id"]}
    (package / "evidence_index.json").write_text(json.dumps(evidence, sort_keys=True) + "\n")
    (package / "verification_report.json").write_text(json.dumps(report, sort_keys=True) + "\n")
    qualification = {
        **ids, "qualification_status": "SYNTHETIC_STRUCTURE_ONLY",
        "execution_source_sha": "4" * 40, "builder_source_sha": "5" * 40,
        "verifier_source_sha": "6" * 40, "python_version": sys.version.split()[0],
        "schema_version": 1, "task_id": "synthetic",
        "candidate_file_sha256": {name: "0" * 64 for name in candidate_files},
        "evidence_index_sha256": hashlib.sha256(
            (package / "evidence_index.json").read_bytes()).hexdigest(),
        "verification_report_sha256": hashlib.sha256(
            (package / "verification_report.json").read_bytes()).hexdigest(),
    }
    (package / "l3_qualification.json").write_text(
        json.dumps(qualification, sort_keys=True) + "\n")
    return package


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--historical-problem", type=Path, required=True)
    parser.add_argument("--historical-context", type=Path, required=True)
    parser.add_argument("--historical-evidence", type=Path, required=True)
    parser.add_argument("--historical-candidate", type=Path, required=True)
    parser.add_argument("--historical-qualification", type=Path, required=True)
    parser.add_argument("--historical-probe", type=Path, required=True)
    args = parser.parse_args()
    records: list[dict] = []
    def passed(name: str, assertion: str) -> None:
        records.append({"test": name, "status": "PASS", "assertion": assertion})
        print(f"{name} PASS: {assertion}")

    # T1-T4: production plan validator, including the three distinct indexes.
    for m, name in ((2, "T1"), (3, "T2"), (4, "T3")):
        problem, plan, requests = plan_fixture(m)
        result = validate_formal_m2_plan(problem, plan, requests)
        require(result["legal_relation_count"] == m * m and
                result["edges"] == sorted(expected_edges(m)) and
                result["query_ids"] == list(range(1, m * m + 1)), name)
        passed(name, f"SYNTHETIC_OFFLINE_FIXTURE M={m}, directed M² plan")
    problem, plan, requests = plan_fixture(3, permuted_indexes=True)
    validate_formal_m2_plan(problem, plan, requests)
    require(any(r["relation_index"] != r["planned_sequence"] for r in plan["ordered_relations"]), "T4")
    bad = copy.deepcopy(requests); bad[0]["attempt_sequence"] += 1
    expect_error(lambda: validate_formal_m2_plan(problem, plan, bad), "FORMAL_REQUEST_IDENTITY_INVALID")
    passed("T4", "C1 relation_index remains distinct from planned_sequence/query_id")

    repo = ROOT
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          text=True, stdout=subprocess.PIPE, check=True).stdout.strip()
    resolved = {"algorithm_git_sha": head,
                "coordinator_source_sha256": _git_object_sha(repo, head, "scripts/c3/c3_batch_coordinator.py"),
                "runner_source_sha256": _git_object_sha(repo, head, "scripts/c3/c3_real_controlled_runner.py")}
    deployment = {"algorithm_git_sha": head}
    source = {"algorithm": {"head": head, "clean": True}, "proof_source_identity": resolved}
    require(resolve_verified_execution_source(deployment, source, repo, "new-batch") == resolved, "T5")
    passed("T5", "dynamic deployment/source/Git object identity is SOURCE_CONTENT_BOUND")

    # T6: categories for every required source mutation.
    altered = copy.deepcopy(source); altered["algorithm"]["head"] = "0" * 40
    expect_error(lambda: resolve_verified_execution_source(deployment, altered, repo, "new-batch"),
                 "EXECUTION_SOURCE_IDENTITY_MISMATCH")
    for field in ("coordinator_source_sha256", "runner_source_sha256"):
        altered = copy.deepcopy(source); altered["proof_source_identity"][field] = "0" * 64
        expect_error(lambda altered=altered: resolve_verified_execution_source(
            deployment, altered, repo, "new-batch"), "SOURCE_IDENTITY_INVALID")
    missing_deployment = {"algorithm_git_sha": "0" * 40}
    missing_source = {"algorithm": {"head": "0" * 40, "clean": True},
                      "proof_source_identity": {}}
    expect_error(lambda: resolve_verified_execution_source(
        missing_deployment, missing_source, repo, "new-batch"),
        "EXECUTION_SOURCE_OBJECT_UNAVAILABLE")
    manifest = {key: value for key, value in (("batch_id", "b"), ("attempt_id", "a"),
        ("relation_index", 0), ("relation_identity", "r"), ("query_id", 1),
        ("problem_id", "p"), ("reference_context_id", "c"))}
    proof = {**manifest, "request_sha256": "rq", "audit_sha256": "au",
             "algorithm_git_sha": "0" * 40,
             "coordinator_source_sha256": resolved["coordinator_source_sha256"],
             "runner_source_sha256": resolved["runner_source_sha256"],
             "docker_image_id": "img", "deployment_image_id": "img",
             "planner_implementation_identity": "ii",
             "planner_configuration_identity": "ci", "probe_binary_sha256": "pb",
             "pre_query_qualification_sha256": "pq", "probe_returncode": 0,
             "execution_status": "NORMAL_EXIT",
             "execution_verification_status": "CONTROLLED_EXECUTION_VERIFIED",
             "formal_qualification": "SOURCE_BOUND"}
    expect_error(lambda: _validate_proof(
        proof, "x", manifest, "rq", "au", {}, "pq", "pb", repo,
        {"docker_image_id": "img"}, {},
        {"implementation": {"image_id": "img"}, "implementation_identity": "ii",
         "configuration_identity": "ci"}, resolved), "EXECUTION_PROOF_SOURCE_MISMATCH")
    passed("T6", "deployment, Proof, coordinator, runner, and missing-commit mutations rejected")

    expect_error(lambda: resolve_verified_execution_source(
        deployment, source, repo, HISTORICAL_BATCH_ID), "HISTORICAL_EXECUTION_SOURCE_MISMATCH")
    historical = {"algorithm_git_sha": EXECUTION_SOURCE_SHA,
                  "coordinator_source_sha256": _git_object_sha(repo, EXECUTION_SOURCE_SHA, "scripts/c3/c3_batch_coordinator.py"),
                  "runner_source_sha256": _git_object_sha(repo, EXECUTION_SOURCE_SHA, "scripts/c3/c3_real_controlled_runner.py")}
    require(resolve_verified_execution_source(
        {"algorithm_git_sha": EXECUTION_SOURCE_SHA},
        {"algorithm": {"head": EXECUTION_SOURCE_SHA, "clean": True},
         "proof_source_identity": historical}, repo, HISTORICAL_BATCH_ID) == historical, "T7")
    passed("T7", "historical Batch remains frozen to b5652490")

    # T8: canonical matrix model and dynamic L3 structure validator.
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c4_1_a_") as temporary:
        root = Path(temporary)
        for m in (2, 3, 4):
            rows = edge_rows(m); values, statuses = matrix_rows(rows, m)
            require(len(values) == m + 2 and all(len(row) == m + 2 for row in values), "T8 matrix")
            require(values[0][0] == "node_id" and statuses[1][1] == "NOT_APPLICABLE", "T8 N/A")
            require(values[1][2] != values[2][1] if m >= 2 else True, "T8 directed")
            matrix_id, identity = matrix_identity(rows, m, "1" * 64, "2" * 64)
            require(identity["legal_relation_count"] == m * m and len(matrix_id) == 64, "T8 identity")
            shape_attempts = [{"source_node_id": edge[0], "target_node_id": edge[1],
                "relation_index": sequence, "query_id": sequence + 1,
                "selected_attempt_id": hashlib.sha256(f"shape:{edge}".encode()).hexdigest()}
                for sequence, edge in enumerate(sorted(expected_edges(m)))]
            validate_candidate_m2_structure(
                {"node_count": m + 1, "legal_relation_count": m * m}, rows, shape_attempts)
            package = package_fixture(root, m)
            validate_structure(package)
        passed("T8", "M=2/3/4 matrices and dynamic L3 structure packages")

        # T9: invalid edge sets and incomplete/failed costs cannot form a complete finite matrix.
        problem, plan, requests = plan_fixture(3)
        for mutate, category in (
            (lambda p: p["ordered_relations"].pop(), "FORMAL_M2_PLAN_INVALID"),
            (lambda p: p["ordered_relations"].__setitem__(1, copy.deepcopy(p["ordered_relations"][0])), "FORMAL_M2_PLAN_INVALID"),
            (lambda p: p["ordered_relations"][0].update(target_node_id=0), "FORMAL_M2_PLAN_INVALID"),
            (lambda p: p["ordered_relations"][0].update(source_node_id=1,target_node_id=1), "FORMAL_M2_PLAN_INVALID"),
            (lambda p: p["ordered_relations"][0].update(target_node_id=99), "FORMAL_M2_PLAN_INVALID"),
        ):
            changed = copy.deepcopy(plan); mutate(changed)
            expect_error(lambda changed=changed: validate_formal_m2_plan(problem, changed, requests), category)
        failed = edge_rows(3); failed[0].update(final_status="TIMEOUT", l2_query_validity="L2_QUERY_INVALID", reference_cost="")
        values, _ = matrix_rows(failed, 3)
        require(values[1][2] == "" and sum(row["reference_cost"] != "" for row in failed) < 9, "T9 failed")
        heuristic_filled = copy.deepcopy(failed); heuristic_filled[0]["reference_cost"] = 1234.0
        require(not (heuristic_filled[0]["final_status"] == "SUCCESS" and
                     heuristic_filled[0]["l2_query_validity"] == "L2_QUERY_VALID"), "T9 heuristic")
        t9_root = root / "t9"; t9_root.mkdir()
        valid_attempts = [{"source_node_id": edge[0], "target_node_id": edge[1],
            "relation_index": sequence, "query_id": sequence + 1,
            "selected_attempt_id": hashlib.sha256(f"t9:{edge}".encode()).hexdigest()}
            for sequence, edge in enumerate(sorted(expected_edges(3)))]
        shape_manifest = {"node_count": 4, "legal_relation_count": 9}
        expect_error(lambda: validate_candidate_m2_structure(
            shape_manifest, failed, valid_attempts),
            "formal candidate contains non-success or invalid-cost edge")
        expect_error(lambda: validate_candidate_m2_structure(
            shape_manifest, heuristic_filled, valid_attempts),
            "formal candidate contains non-success or invalid-cost edge")
        expect_error(lambda: validate_candidate_m2_structure(
            shape_manifest, edge_rows(3), valid_attempts[:-1]), "provenance coverage mismatch")
        package = package_fixture(t9_root, 3)
        evidence_path = package / "evidence_index.json"
        evidence = json.loads(evidence_path.read_text()); evidence["attempts"].pop()
        evidence_path.write_text(json.dumps(evidence, sort_keys=True) + "\n")
        qualification_path = package / "l3_qualification.json"
        qualification = json.loads(qualification_path.read_text())
        qualification["evidence_index_sha256"] = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
        qualification_path.write_text(json.dumps(qualification, sort_keys=True) + "\n")
        expect_error(lambda: validate_structure(package), "ATTEMPT_COVERAGE_INVALID")
        passed("T9", "missing/duplicate/illegal edges and incomplete failed costs rejected")

    # T10: production validators recompute the immutable historical M=2 chain.
    historical_result = verify_formal_batch(
        args.historical_problem, args.historical_context, args.historical_evidence,
        HISTORICAL_BATCH_ID, repo, args.historical_probe, head)
    candidate_result = validate_candidate(args.historical_candidate)
    full_result = validate_package(
        args.historical_qualification, args.historical_candidate, "full",
        args.historical_problem, args.historical_context, args.historical_evidence,
        HISTORICAL_BATCH_ID, repo, args.historical_probe)
    require(historical_result["execution_source_sha"] == EXECUTION_SOURCE_SHA and
            candidate_result["reference_matrix_id"] ==
            "cd5b9de54e422c4b65ba9c2a89636d93527cb17542e16cb3a55ebcd093ec43ae" and
            full_result["qualification_status"] == "REFERENCE_DATA_VALID", "T10")
    known_candidate = json.loads(
        (args.historical_qualification / "l3_qualification.json").read_text())[
            "candidate_file_sha256"]
    require(all(hashlib.sha256((args.historical_candidate / name).read_bytes()).hexdigest() == digest
                for name, digest in known_candidate.items()), "T10 candidate SHA")
    known_package = {
        "l3_qualification.json": "ab86b9e378ed4f9fae05346fed4286aed7e8d735757259049c58ef9d9dfce2be",
        "evidence_index.json": "7e4b73173bca3eb6cf5f546983b34276f366f50ab72ea8827d9804e688dda4e7",
        "verification_report.json": "efd8e82d98dc3ff45b8f662d8c43ceb3c0d1fd991d9e01214a73bff83019d60e",
    }
    require(all(hashlib.sha256((args.historical_qualification / name).read_bytes()).hexdigest() == digest
                for name, digest in known_package.items()), "T10 package SHA")
    passed("T10", "historical M=2 full evidence, matrix ID, six candidate and three R3 SHA")
    require("--execute-full-m2" not in sys.argv, "T11")
    passed("T11", "offline-only test; zero ROS/Nav2 Action execution")
    print(json.dumps({"status": "PASS", "classification": "SYNTHETIC_TEST",
                      "records": records}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
