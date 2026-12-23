#!/usr/bin/env python3
"""Bind full-M² diagnostic evidence to the actual Docker deployment."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--algorithm-sha", required=True)
    parser.add_argument("--frontier-sha", required=True)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--probe-sha", required=True)
    args = parser.parse_args()
    root = args.output
    inspect = json.loads((root / "container_inspect.json").read_text())[0]
    environment = {}
    for item in inspect.get("Config", {}).get("Env", []):
        key, separator, value = item.partition("=")
        if separator:
            environment[key] = value
    if "ROS_DOMAIN_ID" not in environment or "ROS_LOCALHOST_ONLY" not in environment:
        raise RuntimeError("DEPLOYMENT_ROS_ENVIRONMENT_MISSING")
    deployment = {
        "schema": "tag_ch2_c3_2_2_c3_deployment_v1",
        "algorithm_git_sha": args.algorithm_sha, "frontier_git_sha": args.frontier_sha,
        "docker_image_name": "autonomous-exploration-benchmark:jazzy-harmonic",
        "docker_image_id": args.image_id, "container_id": inspect["Id"],
        "container_image_id": inspect["Image"],
        "network_mode": inspect["HostConfig"]["NetworkMode"],
        "ros_domain_id": environment["ROS_DOMAIN_ID"],
        "ros_localhost_only": environment["ROS_LOCALHOST_ONLY"] in ("1", "true", "True"),
        "probe_sha256": args.probe_sha,
        "container_exit_code": int((root / "container_exit_code.txt").read_text()),
    }
    deployment_path = root / "deployment_identity.json"
    deployment_path.write_text(json.dumps(deployment, indent=2, sort_keys=True) + "\n")
    diagnostic_path = root / "run" / "c3_full_m2_query_diagnostic.json"
    if diagnostic_path.is_file():
        diagnostic = json.loads(diagnostic_path.read_text())
        diagnostic["deployment_identity_sha256"] = hashlib.sha256(
            deployment_path.read_bytes()).hexdigest()
        diagnostic_path.write_text(json.dumps(diagnostic, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
