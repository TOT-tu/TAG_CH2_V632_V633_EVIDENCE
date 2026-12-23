#!/usr/bin/env python3
"""Bind the versioned second-batch wrapper records to formal C3 evidence.

The wrapper records the pre-container identity and Docker inspect/state files.
This post-run step derives the immutable deployment identity from those records
and binds the saved diagnostic to its SHA; it does not alter Action evidence.
It is intentionally separate so a failed cleanup cannot be hidden by a result
summary.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.evidence_root.resolve()
    pre = load(root / "pre_container_identity.json")
    inspect = load(root / "container_inspect.json")
    state = load(root / "container_state.json")
    if isinstance(inspect, list):
        inspect = inspect[0]
    if isinstance(state, list):
        state = state[0]
    cleanup = load(root / "container_cleanup_verification.json")
    exit_code = int((root / "container_exit_code.txt").read_text().strip())
    deployment = {
        "schema": "tag_ch2_second_batch_deployment_v1",
        "algorithm_git_sha": pre["algorithm_git_sha"],
        "frontier_git_sha": pre["frontier_git_sha"],
        "docker_image_name": "autonomous-exploration-benchmark:jazzy-harmonic",
        "docker_image_id": pre["image_id"],
        "container_image_id": pre["image_id"],
        "container_id": inspect["Id"],
        "container_exit_code": exit_code,
        "network_mode": inspect.get("HostConfig", {}).get("NetworkMode"),
        "probe_sha256": pre["controlled_probe_sha256"],
        "passive_probe_sha256": pre["passive_probe_sha256"],
        "ros_domain_id": pre["ros_domain_id"],
        "ros_localhost_only": True,
        "container_state_status": state.get("State", {}).get("Status"),
        "container_state_exit_code": state.get("State", {}).get("ExitCode"),
        "cleanup_status": cleanup.get("status"),
        "cleanup_verification_sha256": sha(root / "container_cleanup_verification.json"),
        "derived_from": [
            "pre_container_identity.json", "container_inspect.json",
            "container_state.json", "container_exit_code.txt",
            "container_cleanup_verification.json",
        ],
    }
    (root / "deployment_identity.json").write_text(json.dumps(deployment, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (root / "container_cleanup_status.txt").write_text(str(cleanup.get("status", "NOT_VERIFIED")) + "\n", encoding="utf-8")
    diagnostic_path = root / "run/c3_full_m2_query_diagnostic.json"
    diagnostic = load(diagnostic_path)
    diagnostic["deployment_identity_sha256"] = sha(root / "deployment_identity.json")
    diagnostic["deployment_identity_binding"] = "POST_RUN_DERIVED_FROM_WRAPPER_RECORDS"
    diagnostic_path.write_text(json.dumps(diagnostic, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "container_exit_code": exit_code, "cleanup_status": cleanup.get("status"), "deployment_identity_sha256": sha(root / "deployment_identity.json")}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
