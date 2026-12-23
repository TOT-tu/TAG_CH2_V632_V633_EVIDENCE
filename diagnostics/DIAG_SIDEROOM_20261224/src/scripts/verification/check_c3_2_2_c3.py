#!/usr/bin/env python3
"""Strict read-only verifier for one C3 full-M² real evidence directory."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c3"), str(ROOT / "scripts/c2")]

import batch_attempt_contract as contract
from c3_full_m2_diagnostic import build_full_m2_diagnostic, sha256


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def validate_docker_cleanup(evidence: Path, deployment: dict) -> dict:
    """Validate recorded cleanup, and observe removal when Docker is available."""
    cleanup_path = evidence / "container_cleanup_status.txt"
    require(cleanup_path.is_file() and not cleanup_path.is_symlink(),
            "DOCKER_CLEANUP_STATUS_MISSING")
    require(cleanup_path.read_text().strip() == "PASS", "DOCKER_CLEANUP_STATUS_INVALID")
    container_id_path = evidence / "container_id.txt"
    exit_code_path = evidence / "container_exit_code.txt"
    state_path = evidence / "container_state.json"
    require(all(path.is_file() and not path.is_symlink() for path in
                (container_id_path, exit_code_path, state_path)),
            "DOCKER_CONTAINER_EVIDENCE_MISSING")
    container_id = container_id_path.read_text().strip()
    try:
        recorded_exit = int(exit_code_path.read_text().strip())
        states = json.loads(state_path.read_text())
    except (ValueError, json.JSONDecodeError) as error:
        raise RuntimeError("DOCKER_CONTAINER_EVIDENCE_INVALID") from error
    require(isinstance(states, list) and len(states) == 1 and isinstance(states[0], dict),
            "DOCKER_CONTAINER_STATE_INVALID")
    state = states[0]
    state_exit = state.get("State", {}).get("ExitCode")
    require(container_id and container_id == deployment.get("container_id") == state.get("Id"),
            "DOCKER_CONTAINER_ID_MISMATCH")
    require(recorded_exit == deployment.get("container_exit_code") == state_exit == 0,
            "DOCKER_CONTAINER_EXIT_MISMATCH")

    live_observation = "NOT_CHECKED"
    docker = shutil.which("docker")
    if docker:
        daemon = subprocess.run([docker, "info"], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, check=False)
        if daemon.returncode == 0:
            inspect = subprocess.run([docker, "container", "inspect", container_id],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                     text=True, check=False)
            require(inspect.returncode != 0, "DOCKER_CONTAINER_STILL_EXISTS")
            require("No such object" in inspect.stderr or "No such container" in inspect.stderr,
                    "DOCKER_LIVE_CHECK_FAILED")
            live_observation = "REMOVAL_INDEPENDENTLY_OBSERVED"
    return {
        "recorded_cleanup_status": "PASS",
        "container_id": container_id,
        "container_exit_code": recorded_exit,
        "live_container_observation": live_observation,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--algorithm-sha", required=True)
    parser.add_argument("--frontier-sha", required=True)
    parser.add_argument("--probe-sha", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    run = evidence / "run"
    result = json.loads((run / "run_result.json").read_text())
    deployment = json.loads((evidence / "deployment_identity.json").read_text())
    diagnostic_path = run / "c3_full_m2_query_diagnostic.json"
    diagnostic = json.loads(diagnostic_path.read_text())
    require(deployment["algorithm_git_sha"] == args.algorithm_sha and
            deployment["frontier_git_sha"] == args.frontier_sha and
            deployment["probe_sha256"] == args.probe_sha and
            deployment["network_mode"] == "none" and
            deployment["container_exit_code"] == 0,
            "DEPLOYMENT_IDENTITY_INVALID")
    docker_cleanup = validate_docker_cleanup(evidence, deployment)
    require(diagnostic["deployment_identity_sha256"] == hashlib.sha256(
        (evidence / "deployment_identity.json").read_bytes()).hexdigest(),
        "DEPLOYMENT_DIAGNOSTIC_BINDING_INVALID")
    batch_dirs = list((run / "batches").glob("batch_*"))
    require(len(batch_dirs) == 1, "BATCH_DIRECTORY_COUNT_INVALID")
    batch = batch_dirs[0]
    validation = contract.validate_batch(batch)
    rebuilt = build_full_m2_diagnostic(
        batch, args.algorithm_sha, diagnostic["query_wall_time_s"], require_real=True,
        runner_invocation_count=diagnostic["runner_invocation_count"])
    ignored = {"deployment_identity_sha256"}
    require({key: value for key, value in diagnostic.items() if key not in ignored} == rebuilt,
            "DIAGNOSTIC_REBUILD_MISMATCH")
    require(result["status"] == "PASS" and result["cleanup"]["status"] == "PASS" and
            validation["committed_attempt_count"] == 4 and validation["completed"] and
            not validation["recovery_required"] and diagnostic["batch_completed"] and
            diagnostic["action_submission_count"] == 4 and
            diagnostic["not_queried_count"] == 0,
            "FULL_M2_RESULT_INVALID")
    proofs = []
    for relation in diagnostic["relation_results"]:
        attempt = batch / "attempts" / relation["attempt_id"]
        proof = contract.strict_json(attempt / "execution_proof.json")
        require(proof["algorithm_git_sha"] == args.algorithm_sha and
                proof["execution_verification_status"] == "CONTROLLED_EXECUTION_VERIFIED" and
                proof["formal_qualification"] == "SOURCE_BOUND" and
                relation["attempt_evidence_type"] == "REAL_ROS_VERIFIED" and
                relation["h0_restore_status"] == "PASS" and
                relation["request_sha256"] == sha256(attempt / "controlled_request.json") and
                relation["audit_sha256"] == sha256(attempt / "controlled_query_audit.json") and
                relation["execution_proof_sha256"] == sha256(attempt / "execution_proof.json"),
                "RELATION_EVIDENCE_INVALID")
        proofs.append(relation["execution_proof_sha256"])
    payload = {
        "task_id": "TAG_CH2-C3-2-2-C3", "status": "PASS",
        "evidence_type": "REAL_ROS_VERIFIED", "algorithm_sha": args.algorithm_sha,
        "batch_id": validation["batch_id"], "committed_attempt_count": 4,
        "action_submission_count": 4, "proof_sha256": proofs,
        "batch_completed": True, "recovery_required": False,
        "ros_cleanup": "PASS", "docker_cleanup": "PASS",
        "docker_cleanup_evidence": docker_cleanup,
        "diagnostic_sha256": sha256(diagnostic_path), "l3_granted": False,
    }
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(text)
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
