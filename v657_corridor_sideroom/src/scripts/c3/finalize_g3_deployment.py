#!/usr/bin/env python3
"""Finalize host/container deployment metadata without touching immutable attempts."""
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
    payload = {
        "schema": "tag_ch2_c3_2_2_c2_g3_deployment_v1",
        "algorithm_git_sha": args.algorithm_sha,
        "frontier_git_sha": args.frontier_sha,
        "docker_image_name": "autonomous-exploration-benchmark:jazzy-harmonic",
        "docker_image_id": args.image_id,
        "container_id": inspect["Id"],
        "container_image_id": inspect["Image"],
        "network_mode": inspect["HostConfig"]["NetworkMode"],
        "ros_domain_id": "190",
        "ros_localhost_only": True,
        "probe_sha256": args.probe_sha,
        "container_exit_code": int((root / "container_exit_code.txt").read_text()),
    }
    deployment = root / "deployment_identity.json"
    deployment.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    index = root / "run" / "execution_evidence_index.json"
    if index.is_file():
        data = json.loads(index.read_text())
        data["deployment_identity_sha256"] = hashlib.sha256(deployment.read_bytes()).hexdigest()
        index.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
