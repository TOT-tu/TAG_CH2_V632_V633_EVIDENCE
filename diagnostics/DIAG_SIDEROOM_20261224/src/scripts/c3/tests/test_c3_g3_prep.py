#!/usr/bin/env python3
"""P1-P6 offline safety checks for the G3 preparation entry."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT.parent
sys.path[:0] = [str(ROOT / "c2"), str(ROOT / "c3"), str(ROOT / "verification")]

import batch_attempt_contract as contract
from c3_g3_single_real_action import (IMAGE_ID, build_parser, mode_from_args,
                                       validate_first_relation)
from c3_real_controlled_runner import C3RealControlledQueryRunner
from check_c3_2_2_c2_g2 import EvidenceError, require_negative_gate


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def arguments(extra: list[str] | None = None) -> argparse.Namespace:
    values = ["--problem", "/p", "--output", "/o", "--probe", "/x",
              "--expected-probe-sha", "0" * 64, "--algorithm-repo", "/a",
              "--algorithm-sha", "1" * 40, "--frontier-repo", "/f",
              "--frontier-sha", "2" * 40, "--deployment-image-id", IMAGE_ID]
    return build_parser().parse_args(values + (extra or []))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    args = parser.parse_args()

    good = {f"N{i}_CASE": {"status": "PASS", "formal_verifier_rejected": True}
            for i in range(1, 8)}
    good["N2_CASE"]["direct_identity_rejected"] = True
    require_negative_gate(good)
    bad = json.loads(json.dumps(good)); bad["N4_CASE"]["status"] = "FAIL"
    try:
        require_negative_gate(bad)
    except EvidenceError as error:
        require("G2_NEGATIVE_GATE_FAILED" in str(error), "P1 wrong failure")
    else:
        raise RuntimeError("P1 failed negative matrix was accepted")
    print("PASS P1_g2_negative_summary_gate")

    require(mode_from_args(arguments()) == "PREPARE_ONLY", "P2 default is not safe")
    require(mode_from_args(arguments(["--execute-one-action"])) == "EXECUTE_ONE_ACTION",
            "P2 explicit execution flag unavailable")
    print("PASS P2_default_prepare_only")

    try:
        with contextlib.redirect_stderr(io.StringIO()):
            build_parser().parse_args(["--execute-one-action=true"])
    except SystemExit:
        pass
    else:
        raise RuntimeError("P3 malformed execution option accepted")
    source = (ROOT / "c3" / "c3_g3_single_real_action.py").read_text()
    require(source.count("batch_result = coordinator.run(max_relations=1)") == 1 and
            "max_relations=2" not in source, "P3 relation bound is not fixed")
    print("PASS P3_execution_parameter_safety")

    image = subprocess.check_output(
        ["docker", "image", "inspect", "autonomous-exploration-benchmark:jazzy-harmonic",
         "--format", "{{.Id}}"], text=True).strip()
    require(image == IMAGE_ID and digest(args.probe) ==
            "b18d5f54275b32b258b2fe7bbad9c5f1f24bbb4ecf1d3f2dfe7688ec54df2700",
            "P4 deployment identity mismatch")
    changed = subprocess.run(
        ["git", "-C", str(REPO), "diff", "--quiet",
         "e9364aa61663fdf27c3d31c8ae003c07daaae05c", "HEAD", "--",
         "src/tag_ch2_path_refinement", "src/tag_ch2_ros_adapter"], check=False)
    require(changed.returncode == 0, "P4 C++ source changed since G2 build")
    print("PASS P4_source_probe_docker_identity")

    runner = C3RealControlledQueryRunner(object(), args.probe, IMAGE_ID, outer_timeout=90.0)
    require(type(runner) is C3RealControlledQueryRunner and runner.outer_timeout == 90.0 and
            runner.deployment_image_id == IMAGE_ID, "P5 real runner binding invalid")
    print("PASS P5_exact_real_runner_binding")

    plan = contract.create_batch_plan(args.problem, args.context,
                                      "123e4567-e89b-42d3-a456-4266141750a1")
    first = validate_first_relation(plan)
    require(first == plan["ordered_relations"][0] and first["planned_sequence"] == 0 and
            len(plan["ordered_relations"]) == 4, "P6 first relation selection invalid")
    print("PASS P6_first_relation_fixed")
    print(json.dumps({"status": "PASS", "evidence_type": "SYNTHETIC_TEST",
                      "P1": "PASS", "P2": "PASS", "P3": "PASS",
                      "P4": "PASS", "P5": "PASS", "P6": "PASS",
                      "real_action_submitted": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
