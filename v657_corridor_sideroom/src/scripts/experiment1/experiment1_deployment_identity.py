#!/usr/bin/env python3
"""Fail-closed Experiment 1 deployment identity verification.

This module only verifies identities and file content.  It never starts ROS,
Docker, Gazebo, Explorer, or a Planner action.  A real deployment probe is a
separate trusted input; an absent or offline-mock probe is never promoted to
PASS.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any


ROOT = Path(__file__).resolve().parents[2]


def sha256_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except (OSError, ValueError):
        return None


def git_revision(path: Path) -> str | None:
    completed = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--verify", "HEAD"],
        capture_output=True, text=True, check=False)
    return completed.stdout.strip() if completed.returncode == 0 else None


def _check(value: Any, expected: Any, source: str) -> dict[str, Any]:
    return {"actual": value, "expected": expected,
            "match": value is not None and expected is not None and value == expected,
            "source": source}


def _file_check(path: Path | None, expected: str | None, source: str) -> dict[str, Any]:
    actual = sha256_file(path) if path is not None else None
    return {"path": str(path) if path is not None else None,
            "actual_sha256": actual, "expected_sha256": expected,
            "exists": actual is not None,
            "match": actual is not None and expected is not None and actual == expected,
            "source": source}


def _probe(path: Path | None) -> tuple[dict[str, Any], dict[str, Any]]:
    if path is None:
        return {"status": "NOT_VERIFIED", "reason": "DEPLOYMENT_PROBE_NOT_PROVIDED"}, {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return {"status": "FAIL", "reason": f"DEPLOYMENT_PROBE_INVALID:{error}"}, {}
    if value.get("schema") != "tag_ch2_deployment_probe_v1":
        return {"status": "FAIL", "reason": "DEPLOYMENT_PROBE_SCHEMA_INVALID"}, value
    if value.get("evidence_type") != "REAL_DEPLOYMENT_PROBE":
        return {"status": "NOT_VERIFIED", "reason": "DEPLOYMENT_PROBE_NOT_REAL现场_QUERY"}, value
    required = ("image_id", "actual_rmw", "algorithm_git_sha", "explorer_git_sha")
    if not all(isinstance(value.get(field), str) and value[field] for field in required):
        return {"status": "FAIL", "reason": "DEPLOYMENT_PROBE_FIELDS_INCOMPLETE"}, value
    return {"status": "PASS", "reason": "REAL_DEPLOYMENT_PROBE"}, value


def validate_deployment_identity(args: Any, config: dict[str, Any]) -> dict[str, Any]:
    """Return both Experiment1 identity details and old-C1-compatible fields."""
    scene = getattr(args, "scene", "bookstore")
    scene_config = config["scenes"].get(scene, {})
    probe_status, probe = _probe(getattr(args, "deployment_probe", None))
    checks: dict[str, Any] = {}

    actual_algorithm_git = git_revision(ROOT)
    actual_explorer_git = git_revision(Path(args.explorer_source_root).resolve()) if getattr(args, "explorer_source_root", None) else None
    checks["algorithm_git_sha"] = _check(
        actual_algorithm_git, getattr(args, "expected_algorithm_git_sha", None), "git rev-parse algorithm")
    checks["explorer_git_sha"] = _check(
        actual_explorer_git, config.get("explorer_source_revision"), "git rev-parse Explorer")

    checks["explorer_executable"] = _file_check(
        getattr(args, "explorer_executable", None), getattr(args, "expected_explorer_binary_sha", None), "sha256 Explorer executable")
    checks["control_executable"] = _file_check(
        getattr(args, "control_executable", None), getattr(args, "expected_control_binary_sha", None), "sha256 control executable")
    checks["exporter_binary"] = _file_check(
        getattr(args, "exporter_binary", None), getattr(args, "expected_exporter_binary_sha", None), "sha256 C1 exporter executable")
    checks["explorer_params_file"] = _file_check(
        getattr(args, "explorer_params_file", None), getattr(args, "expected_explorer_params_sha", None), "sha256 Explorer params")
    checks["benchmark_launch_script"] = _file_check(
        getattr(args, "benchmark_launch_script", None), scene_config.get("benchmark_launch_sha256"), "sha256 benchmark launch")
    world_path = getattr(args, "world_file", None)
    world_check_name = f"{scene}_world"
    checks[world_check_name] = _file_check(
        Path(world_path).expanduser().resolve() if world_path else
        (Path(scene_config["world_path"]) if scene_config.get("world_path") else None),
        scene_config.get("world_sha256"), f"sha256 {scene} world")

    checks["image_id"] = _check(probe.get("image_id"), getattr(args, "expected_image_id", None), "trusted deployment probe")
    checks["actual_rmw"] = _check(probe.get("actual_rmw"), getattr(args, "expected_actual_rmw", None), "trusted deployment probe")
    checks["probe_algorithm_git_sha"] = _check(probe.get("algorithm_git_sha"), actual_algorithm_git, "trusted deployment probe")
    checks["probe_explorer_git_sha"] = _check(probe.get("explorer_git_sha"), actual_explorer_git, "trusted deployment probe")

    source_checks = {
        "c1_runner_sha256": sha256_file(ROOT / "scripts/c3/run_c4_1_c1_real_capture.py"),
        "c1_loader_sha256": sha256_file(ROOT / "scripts/verification/validate_c1_problem.py"),
        "c1_exporter_launch_sha256": sha256_file(ROOT / "src/tag_ch2_ros_adapter/launch/tag_ch2_fixed_problem_exporter.launch.py"),
        "configuration_id": config.get("configuration_id"),
    }
    checks["embedded_source_revision_verified"] = {
        "actual": actual_explorer_git,
        "expected": config.get("explorer_source_revision"),
        "match": actual_explorer_git == config.get("explorer_source_revision"),
        "source": "Explorer git checkout",
    }

    identity_checks = list(checks.values())
    file_and_source_match = all(item.get("match") is True for item in identity_checks)
    overall = probe_status["status"] == "PASS" and file_and_source_match
    if overall:
        status = "PASS"
    elif probe_status["status"] == "FAIL" or any(
            (item.get("exists") is True and item.get("expected_sha256") is not None and
             item.get("match") is False) or
            (item.get("actual") is not None and item.get("expected") is not None and
             item.get("match") is False)
            for item in identity_checks):
        status = "FAIL"
    else:
        status = "NOT_VERIFIED"
    params_status = "PASS" if checks["explorer_params_file"]["match"] else (
        "FAIL" if checks["explorer_params_file"]["exists"] and
        checks["explorer_params_file"]["expected_sha256"] is not None else "NOT_VERIFIED")
    return {
        "schema": "tag_ch2_experiment1_deployment_validation_v1",
        "status": status,
        "overall_configuration_match": overall,
        "checks": checks,
        "source_identity": source_checks,
        "deployment_probe": probe_status,
        "probe_payload": probe,
        "explorer_parameter_validation": {
            "status": params_status,
            "file": checks["explorer_params_file"],
            "evidence_scope": "FILE_CONTENT_IDENTITY_ONLY",
        },
        "failure_reasons": [name for name, item in checks.items()
                             if isinstance(item, dict) and item.get("match") is not True],
        "evidence_scope": "REAL_DEPLOYMENT_IDENTITY" if overall else "OFFLINE_OR_INCOMPLETE_IDENTITY",
    }
