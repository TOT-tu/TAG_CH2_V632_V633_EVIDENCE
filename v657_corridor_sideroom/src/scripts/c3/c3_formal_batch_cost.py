#!/usr/bin/env python3
"""Read-only C3 formal Batch evidence binding and independent path-cost recomputation."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/verification")]

import batch_attempt_contract as contract
from c1_problem_reader import plain, read_c1_problem
from c3_controlled_request_adapter import validate_c3_bound_request
from c3_evidence_qualification import validate_safety_evidence
from reference_data import close, expected_edges, independent_path_cost, validate_action_contract
import reference_context


TASK_ID = "TAG_CH2-C3-3-A"
SUCCESS_STATUS = "C3_3_A_FORMAL_BATCH_COST_RECOMPUTED"
EXECUTION_SOURCE_SHA = "b5652490787fffc110811031a4e97b86069ad2e6"
HISTORICAL_BATCH_ID = "d77dd6dc-a5e3-4039-9ef8-f6d40c31f076"
TOLERANCE = {"absolute": 1e-9, "relative": 1e-9}


class FormalBatchError(RuntimeError):
    def __init__(self, category: str, detail: str):
        super().__init__(f"{category}: {detail}")
        self.category = category
        self.detail = detail


def reject(category: str, detail: str) -> None:
    raise FormalBatchError(category, detail)


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def safe_file(path: Path, root: Path, category: str) -> Path:
    path = Path(path)
    root = Path(root).resolve()
    if path.is_symlink() or not path.is_file():
        reject(category, f"missing, symlink, or non-regular file: {path}")
    resolved = path.resolve()
    if resolved != root and root not in resolved.parents:
        reject(category, f"file escapes evidence root: {path}")
    return resolved


def strict_json_file(path: Path, root: Path, category: str) -> tuple[dict, bytes]:
    resolved = safe_file(path, root, category)
    payload = resolved.read_bytes()
    try:
        value = contract.strict_json_bytes(payload, str(path))
    except Exception as error:
        reject(category, str(error))
    if not isinstance(value, dict):
        reject(category, f"JSON object required: {path}")
    return value, payload


def evidence_inventory(evidence_root: Path, batch_dir: Path, context_dir: Path) -> dict[str, str]:
    """Hash the immutable formal inputs without following symlinks."""
    evidence_root = Path(evidence_root).resolve()
    roots = [Path(batch_dir), Path(context_dir)]
    fixed = [
        evidence_root / "deployment_identity.json",
        evidence_root / "container_state.json",
        evidence_root / "container_cleanup_status.txt",
        evidence_root / "container_exit_code.txt",
        evidence_root / "container_id.txt",
        evidence_root / "run/run_result.json",
        evidence_root / "run/source_identity.json",
        evidence_root / "run/c3_full_m2_query_diagnostic.json",
    ]
    paths: list[Path] = fixed[:]
    for base in roots:
        if base.is_symlink() or not base.is_dir():
            reject("UNSAFE_EVIDENCE", f"unsafe input directory: {base}")
        for path in base.rglob("*"):
            if path.is_symlink():
                reject("UNSAFE_EVIDENCE", f"symlink in formal evidence: {path}")
            if path.is_file():
                paths.append(path)
    inventory: dict[str, str] = {}
    for path in sorted(set(paths), key=lambda value: str(value)):
        resolved = safe_file(path, evidence_root, "UNSAFE_EVIDENCE")
        key = str(resolved.relative_to(evidence_root))
        inventory[key] = sha256_bytes(resolved.read_bytes())
    return inventory


def _git_object_sha(repo: Path, revision: str, relative: str) -> str:
    process = subprocess.run(
        ["git", "-c", f"safe.directory={repo}", "-C", str(repo),
         "show", f"{revision}:{relative}"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if process.returncode != 0:
        reject("EXECUTION_SOURCE_OBJECT_UNAVAILABLE",
               process.stderr.decode(errors="replace").strip())
    return sha256_bytes(process.stdout)


def resolve_verified_execution_source(deployment: dict, source_identity: dict,
                                      algorithm_repo: Path, batch_id: str) -> dict[str, str]:
    """Resolve the execution commit from immutable deployment/source records."""
    deployment_sha = deployment.get("algorithm_git_sha")
    source_sha = source_identity.get("algorithm", {}).get("head")
    if (not isinstance(deployment_sha, str) or
            re.fullmatch(r"[0-9a-f]{40}", deployment_sha) is None):
        reject("EXECUTION_SOURCE_SHA_INVALID", repr(deployment_sha))
    if deployment_sha != source_sha or source_identity.get("algorithm", {}).get("clean") is not True:
        reject("EXECUTION_SOURCE_IDENTITY_MISMATCH", "deployment/source identity")
    if batch_id == HISTORICAL_BATCH_ID and deployment_sha != EXECUTION_SOURCE_SHA:
        reject("HISTORICAL_EXECUTION_SOURCE_MISMATCH", deployment_sha)
    commit = subprocess.run(
        ["git", "-c", f"safe.directory={algorithm_repo}", "-C", str(algorithm_repo),
         "cat-file", "-e", f"{deployment_sha}^{{commit}}"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if commit.returncode != 0:
        reject("EXECUTION_SOURCE_OBJECT_UNAVAILABLE", deployment_sha)
    resolved = {
        "algorithm_git_sha": deployment_sha,
        "coordinator_source_sha256": _git_object_sha(
            algorithm_repo, deployment_sha, "scripts/c3/c3_batch_coordinator.py"),
        "runner_source_sha256": _git_object_sha(
            algorithm_repo, deployment_sha, "scripts/c3/c3_real_controlled_runner.py"),
    }
    if source_identity.get("proof_source_identity") != resolved:
        reject("SOURCE_IDENTITY_INVALID", "recorded source bytes differ from Git objects")
    return resolved


def _relation_set(problem: Any) -> tuple[list[dict], set[tuple[int, int]]]:
    relations = [plain(value) for value in problem.loaded["relations"]]
    m = len(problem.loaded["candidates"]["candidates"])
    expected = expected_edges(m)
    observed = {(int(item["source_node_id"]), int(item["target_node_id"])) for item in relations}
    if len(relations) != m * m or len(observed) != len(relations) or observed != expected:
        reject("C1_RELATION_COVERAGE_INVALID", "strict C1 relations are not the expected directed M² set")
    return relations, expected


def compare_independent_success(request: dict, action: dict, config: dict) -> dict:
    """Recompute only from request/path/config, then compare saved numeric outputs."""
    metrics = independent_path_cost(request, action, config)
    comparisons = {
        "path_point_count": action.get("path_point_count") == metrics["path_point_count"],
        "path_polyline_length_m": close(action.get("path_polyline_length_m"), metrics["path_polyline_length_m"]),
        "start_endpoint_deviation_m": close(action.get("start_endpoint_deviation_m"), metrics["start_endpoint_deviation_m"]),
        "goal_endpoint_deviation_m": close(action.get("goal_endpoint_deviation_m"), metrics["goal_endpoint_deviation_m"]),
        "refined_length_m": close(action.get("refined_length_m"), metrics["refined_length_m"]),
        "reference_cost": close(action.get("reference_cost"), metrics["reference_cost"]),
    }
    unified = action.get("unified_cost")
    if not isinstance(unified, dict):
        reject("INDEPENDENT_COST_MISMATCH", "saved unified_cost is absent")
    comparisons.update({
        "lower_length": close(unified.get("lower_length"), metrics["lower_length_m"]),
        "lower_cost": close(unified.get("lower_cost"), metrics["lower_cost"]),
        "refined_length": close(unified.get("refined_length"), metrics["refined_length_m"]),
        "refined_cost": close(unified.get("refined_cost"), metrics["reference_cost"]),
    })
    raw_path = action.get("raw_path")
    if isinstance(raw_path, list) and raw_path:
        comparisons["path_start"] = action.get("path_start") == raw_path[0]
        comparisons["path_goal"] = action.get("path_goal") == raw_path[-1]
    failed = sorted(name for name, passed in comparisons.items() if not passed)
    if failed:
        reject("INDEPENDENT_COST_MISMATCH", ", ".join(failed))
    return metrics


def evaluate_action(request: dict, audit: dict, config: dict) -> tuple[str, dict | None]:
    """Apply the stored Action/safety contract; trusted failures have null cost."""
    try:
        validate_safety_evidence(audit)
    except Exception as error:
        reject("ACTION_EVIDENCE_INVALID", str(error))
    action = audit.get("action", {})
    status = action.get("effective_query_status")
    try:
        validate_action_contract(action, status)
    except Exception as error:
        reject("ACTION_EVIDENCE_INVALID", str(error))
    if status == "SUCCESS":
        return status, compare_independent_success(request, action, config)
    if status in ("NO_VALID_PATH", "TIMEOUT"):
        return status, None
    reject("ACTION_STATUS_UNSUPPORTED", repr(status))


def _validate_prequalification(qualification: dict, proof: dict, request_sha: str,
                               context_manifest: dict, runtime: dict,
                               probe_sha: str) -> None:
    expected_image = runtime["implementation"]["image_id"]
    expectations = {
        "status": "PASS",
        "context_id": context_manifest["reference_context_id"],
        "configuration_identity_expected": runtime["configuration_identity"],
        "configuration_identity_observed": runtime["configuration_identity"],
        "planner_parameters_match": True,
        "implementation_identity_expected": runtime["implementation_identity"],
        "implementation_identity_observed": runtime["implementation_identity"],
        "docker_image_id": expected_image,
        "deployment_image_id": expected_image,
        "deployment_image_record_source": "DEPLOYMENT_LAUNCHER_RECORD",
        "probe_binary_sha256": probe_sha,
        "request_sha256": request_sha,
        "instance_ownership": "VERIFIED",
        "implementation_identity": "MATCHED",
    }
    for field, value in expectations.items():
        if qualification.get(field) != value:
            reject("PRE_QUERY_QUALIFICATION_INVALID", field)
    try:
        reference_context.validate_ownership(qualification.get("graph"))
    except Exception as error:
        reject("PRE_QUERY_QUALIFICATION_INVALID", f"graph: {error}")
    if any(proof.get(field) is not True for field in (
            "runtime_configuration_checked", "instance_ownership_checked",
            "context_implementation_matched")):
        reject("EXECUTION_PROOF_RUNTIME_INVALID", "runtime checks are incomplete")


def _validate_proof(proof: dict, proof_sha: str, manifest: dict, request_sha: str,
                    audit_sha: str, qualification: dict, qualification_sha: str,
                    probe_sha: str, algorithm_repo: Path, deployment: dict,
                    context_manifest: dict, runtime: dict,
                    expected_sources: dict[str, str]) -> None:
    for field in ("batch_id", "attempt_id", "relation_index", "relation_identity", "query_id",
                  "problem_id", "reference_context_id"):
        if proof.get(field) != manifest.get(field):
            reject("EXECUTION_PROOF_IDENTITY_MISMATCH", field)
    expected = {
        "request_sha256": request_sha,
        "audit_sha256": audit_sha,
        "algorithm_git_sha": expected_sources["algorithm_git_sha"],
        "coordinator_source_sha256": expected_sources["coordinator_source_sha256"],
        "runner_source_sha256": expected_sources["runner_source_sha256"],
        "docker_image_id": runtime["implementation"]["image_id"],
        "deployment_image_id": deployment["docker_image_id"],
        "planner_implementation_identity": runtime["implementation_identity"],
        "planner_configuration_identity": runtime["configuration_identity"],
        "probe_binary_sha256": probe_sha,
        "pre_query_qualification_sha256": qualification_sha,
        "probe_returncode": 0,
        "execution_status": "NORMAL_EXIT",
        "execution_verification_status": "CONTROLLED_EXECUTION_VERIFIED",
        "formal_qualification": "SOURCE_BOUND",
    }
    for field, value in expected.items():
        if proof.get(field) != value:
            reject("EXECUTION_PROOF_SOURCE_MISMATCH", field)
    if manifest.get("execution_proof_sha256") != proof_sha:
        reject("EXECUTION_PROOF_SHA_MISMATCH", "manifest/proof bytes")
    _validate_prequalification(qualification, proof, request_sha, context_manifest, runtime, probe_sha)


def verify_formal_batch(problem_dir: Path, context_dir: Path, evidence_root: Path,
                        batch_id: str, algorithm_repo: Path, probe: Path,
                        verification_source_sha: str) -> dict:
    evidence_root = Path(evidence_root).resolve()
    context_dir = Path(context_dir).resolve()
    batch_dir = evidence_root / "run/batches" / f"batch_{batch_id}"
    algorithm_repo = Path(algorithm_repo).resolve()
    probe = Path(probe).resolve()
    if batch_dir.is_symlink() or not batch_dir.is_dir():
        reject("BATCH_NOT_FOUND", str(batch_dir))
    try:
        problem = read_c1_problem(problem_dir)
        context_report = reference_context.validate_context(
            context_dir, problem.directory, require_report=True, controlled=True)
    except Exception as error:
        reject("SOURCE_BINDING_INVALID", str(error))
    if evidence_root not in context_dir.parents:
        reject("CONTEXT_SOURCE_INVALID", "Context is not inside the specified run evidence")
    plan, _ = strict_json_file(batch_dir / "batch_manifest.json", evidence_root, "BATCH_EVIDENCE_INVALID")
    if plan.get("batch_id") != batch_id:
        reject("BATCH_ID_MISMATCH", repr(plan.get("batch_id")))
    try:
        contract.validate_batch_plan(plan, problem.directory, context_dir)
        ledger_path = safe_file(batch_dir / "batch_ledger.jsonl", evidence_root,
                                "BATCH_EVIDENCE_INVALID")
        ledger_events = [contract.strict_json_bytes(line, "batch ledger event")
                         for line in ledger_path.read_bytes().splitlines() if line.strip()]
        replayed = contract.replay_events(plan, ledger_events)
        batch_result = contract.validate_batch(batch_dir)
    except Exception as error:
        reject("BATCH_CONTRACT_INVALID", str(error))
    if (batch_result.get("status") != "PASS" or not batch_result.get("completed") or
            batch_result.get("recovery_required") or replayed.get("completed") is not True or
            replayed.get("recovery_required") is not False):
        reject("BATCH_NOT_COMPLETE", repr(batch_result))
    relations, expected = _relation_set(problem)
    if (plan.get("problem_id") != problem.problem_id or
            plan.get("reference_context_id") != context_report["reference_context_id"] or
            plan.get("legal_relation_count") != len(expected) or
            plan.get("node_count") != len(problem.loaded["candidates"]["candidates"]) + 1 or
            batch_result.get("committed_attempt_count") != len(expected)):
        reject("BATCH_SOURCE_IDENTITY_INVALID", "C1/C2/M² identity mismatch")

    inventory_before = evidence_inventory(evidence_root, batch_dir, context_dir)
    deployment, _ = strict_json_file(evidence_root / "deployment_identity.json", evidence_root,
                                     "DEPLOYMENT_IDENTITY_INVALID")
    source_identity, _ = strict_json_file(evidence_root / "run/source_identity.json", evidence_root,
                                          "SOURCE_IDENTITY_INVALID")
    run_result, _ = strict_json_file(evidence_root / "run/run_result.json", evidence_root,
                                     "RUN_RESULT_INVALID")
    diagnostic, _ = strict_json_file(evidence_root / "run/c3_full_m2_query_diagnostic.json", evidence_root,
                                     "DIAGNOSTIC_INVALID")
    if deployment.get("network_mode") != "none" or deployment.get("container_exit_code") != 0:
        reject("DEPLOYMENT_IDENTITY_INVALID", "execution source/container identity")
    verified_sources = resolve_verified_execution_source(
        deployment, source_identity, algorithm_repo, batch_id)
    deployment_sha = sha256_bytes((evidence_root / "deployment_identity.json").read_bytes())
    if diagnostic.get("deployment_identity_sha256") != deployment_sha:
        reject("DIAGNOSTIC_INVALID", "deployment identity SHA binding")
    if (run_result.get("batch_result", {}).get("batch_id") != batch_id or
            run_result.get("batch_result", {}).get("status") != "PASS" or
            run_result.get("diagnostic", {}).get("batch_stopped") is not True or
            run_result.get("diagnostic", {}).get("batch_completed") is not True):
        reject("RUN_RESULT_INVALID", "formal Batch completion is absent")
    if (diagnostic.get("batch_id") != batch_id or diagnostic.get("batch_completed") is not True or
            diagnostic.get("batch_stopped") is not True or diagnostic.get("recovery_required") is not False):
        reject("DIAGNOSTIC_INVALID", "formal Batch completion/recovery state")
    context_manifest, _ = strict_json_file(context_dir / "context_manifest.json", evidence_root,
                                           "CONTEXT_EVIDENCE_INVALID")
    runtime, _ = strict_json_file(context_dir / "planner_runtime_configuration.json", evidence_root,
                                  "CONTEXT_EVIDENCE_INVALID")
    probe_path = safe_file(probe, probe.parent, "PROBE_IDENTITY_INVALID")
    probe_sha = sha256_bytes(probe_path.read_bytes())
    if (probe_sha != deployment.get("probe_sha256") or
            runtime.get("implementation", {}).get("binaries", {}).get(probe.name) != probe_sha or
            deployment.get("docker_image_id") != runtime.get("implementation", {}).get("image_id")):
        reject("PROBE_IDENTITY_INVALID", "probe or image differs from Context/deployment")

    config = plain(problem.loaded["configuration"]["values"])
    attempt_root = batch_dir / "attempts"
    committed = sorted(path for path in attempt_root.iterdir() if path.is_dir() and not path.is_symlink())
    if len(committed) != len(expected):
        reject("ATTEMPT_COVERAGE_INVALID", f"expected {len(expected)}, got {len(committed)}")
    diagnostics = {item["attempt_id"]: item for item in diagnostic.get("relation_results", [])}
    results: list[dict] = []
    observed_edges: set[tuple[int, int]] = set()
    observed_queries: set[int] = set()
    for attempt_dir in committed:
        manifest, _ = strict_json_file(attempt_dir / "attempt_manifest.json", evidence_root,
                                       "ATTEMPT_EVIDENCE_INVALID")
        request, request_bytes = strict_json_file(attempt_dir / "controlled_request.json", evidence_root,
                                                  "ATTEMPT_EVIDENCE_INVALID")
        audit, audit_bytes = strict_json_file(attempt_dir / "controlled_query_audit.json", evidence_root,
                                              "ATTEMPT_EVIDENCE_INVALID")
        proof, proof_bytes = strict_json_file(attempt_dir / "execution_proof.json", evidence_root,
                                              "ATTEMPT_EVIDENCE_INVALID")
        work = batch_dir / "work" / manifest.get("attempt_id", "")
        qualification, qualification_bytes = strict_json_file(
            work / "pre_query_qualification.json", evidence_root, "PRE_QUERY_QUALIFICATION_INVALID")
        probe_log = safe_file(work / "probe.log", evidence_root, "PROBE_LOG_INVALID")
        request_sha = sha256_bytes(request_bytes); audit_sha = sha256_bytes(audit_bytes)
        proof_sha = sha256_bytes(proof_bytes); qualification_sha = sha256_bytes(qualification_bytes)
        if (safe_file(work / "controlled_request.json", evidence_root, "WORK_EVIDENCE_INVALID").read_bytes() != request_bytes or
                safe_file(work / "controlled_query_audit.json", evidence_root, "WORK_EVIDENCE_INVALID").read_bytes() != audit_bytes):
            reject("WORK_EVIDENCE_MISMATCH", manifest["attempt_id"])
        try:
            validate_c3_bound_request(plan, request, problem.directory, context_dir)
        except Exception as error:
            reject("C1_REQUEST_BINDING_INVALID", str(error))
        _validate_proof(proof, proof_sha, manifest, request_sha, audit_sha,
                        qualification, qualification_sha, probe_sha, algorithm_repo,
                        deployment, context_manifest, runtime, verified_sources)
        try:
            validate_safety_evidence(audit)
        except Exception as error:
            reject("ACTION_EVIDENCE_INVALID", str(error))
        diag = diagnostics.get(manifest["attempt_id"])
        if not isinstance(diag, dict):
            reject("DIAGNOSTIC_ATTEMPT_MISSING", manifest["attempt_id"])
        if (diag.get("request_sha256") != request_sha or diag.get("audit_sha256") != audit_sha or
                diag.get("execution_proof_sha256") != proof_sha or
                diag.get("pre_query_qualification_sha256") != qualification_sha or
                diag.get("probe_log_sha256") != sha256_bytes(probe_log.read_bytes())):
            reject("DIAGNOSTIC_EVIDENCE_BINDING_INVALID", manifest["attempt_id"])
        edge = (manifest["source_node_id"], manifest["target_node_id"])
        if edge not in expected or edge in observed_edges or manifest["query_id"] in observed_queries:
            reject("ATTEMPT_UNIQUENESS_INVALID", repr(edge))
        observed_edges.add(edge); observed_queries.add(manifest["query_id"])
        status, metrics = evaluate_action(request, audit, config)
        reported = audit["action"].get("reference_cost")
        independent = metrics["reference_cost"] if metrics is not None else None
        difference = abs(independent - float(reported)) if independent is not None else None
        results.append({
            "source_node_id": edge[0], "target_node_id": edge[1],
            "relation_index": manifest["relation_index"],
            "relation_identity": manifest["relation_identity"],
            "attempt_id": manifest["attempt_id"], "query_id": manifest["query_id"],
            "effective_query_status": status,
            "query_validity": audit["action"].get("query_validity"),
            "request_sha256": request_sha, "audit_sha256": audit_sha,
            "execution_proof_sha256": proof_sha,
            "pre_query_qualification_sha256": qualification_sha,
            "probe_log_sha256": sha256_bytes(probe_log.read_bytes()),
            "path_point_count": metrics["path_point_count"] if metrics else None,
            "independent_path_polyline_length_m": metrics["path_polyline_length_m"] if metrics else None,
            "independent_start_deviation_m": metrics["start_endpoint_deviation_m"] if metrics else None,
            "independent_goal_deviation_m": metrics["goal_endpoint_deviation_m"] if metrics else None,
            "independent_refined_length_m": metrics["refined_length_m"] if metrics else None,
            "independent_lower_length_m": metrics["lower_length_m"] if metrics else None,
            "independent_lower_cost": metrics["lower_cost"] if metrics else None,
            "independent_reference_cost": independent,
            "reported_reference_cost": reported,
            "absolute_cost_difference": difference,
            "cost_tolerance": TOLERANCE,
            "cost_comparison_pass": metrics is None or close(independent, reported),
        })
    if observed_edges != expected:
        reject("ATTEMPT_COVERAGE_INVALID", "directed M² set differs from C1")
    inventory_after = evidence_inventory(evidence_root, batch_dir, context_dir)
    if inventory_before != inventory_after:
        reject("SOURCE_CHANGED_DURING_VERIFICATION", "formal evidence bytes changed")
    problem.assert_source_unchanged()
    return {
        "schema": "tag_ch2_c3_3_a_independent_cost_result_v1",
        "task_id": TASK_ID, "status": SUCCESS_STATUS,
        "problem_id": problem.problem_id,
        "reference_context_id": context_report["reference_context_id"],
        "batch_id": batch_id,
        "execution_source_sha": verified_sources["algorithm_git_sha"],
        "verification_source_sha": verification_source_sha,
        "legal_relation_count": len(expected),
        "committed_relation_count": len(results),
        "source_binding_status": "PASS",
        "attempt_evidence_status": "PASS",
        "independent_cost_status": "PASS",
        "evidence_inventory_sha256": sha256_bytes(json.dumps(
            inventory_after, sort_keys=True, separators=(",", ":")).encode()),
        "evidence_file_count": len(inventory_after),
        "evidence_inventory": inventory_after,
        "relations": sorted(results, key=lambda item: item["relation_index"]),
        "real_ros_reexecuted": False,
        "formal_reference_matrix_generated": False,
        "l3_granted": False,
        "offline_boundary": "saved evidence revalidated; historical unrecorded ROS behavior not independently observed",
    }
