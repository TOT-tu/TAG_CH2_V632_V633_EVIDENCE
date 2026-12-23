#!/usr/bin/env python3
"""Resolve the frozen scene/start identity used by offline E2 checks."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any


WORLD_ROOT = Path("/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds")
FROZEN = {
    "bookstore": {
        "starts": "4f6e2b6afcfc5a15bac4cb894af86d65c1e21f5b637311f8c30f5189701eac69",
        "roi": "0769a1747ac43d15e99423ba4652859128ee4dcd532762542c4f1a3791d28882",
        "world": "ff40af6491f64be438fbf6d40298d981ef7a5f5ffb7f4489aeee00d885121498",
        "start_file": "scripts/e2/config/bookstore_multistart_starts.json",
        "roi_file": "scripts/e2/config/bookstore_roi_definition.json",
        "world_file": "bookstore/bookstore.world",
        "aliases": {"B0": "S0", "B1": "S1", "B2": "S2", "S0": "S0", "S1": "S1", "S2": "S2"},
    },
    "corridor": {
        "starts": "e7e9936ffc291ee0c238719020f3322474d7aa0030f997f05d50f2abea4d967d",
        "roi": "504ec6a9df2d0642fab133639db45b0e0b8967aae169a5802982d1b3affbe141",
        "world": "2b52a0ad88202c2f2b72f39a9101340ae9b9443c4245356c7a2c6ea11a5c07de",
        "start_file": "scripts/e2/config/corridor_multistart_starts.json",
        "roi_file": "scripts/e2/config/corridor_roi_definition.json",
        "world_file": "corridor/corridor.world",
        "aliases": {"C0": "C0", "C1": "C1", "C2": "C2"},
    },
}


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return sha256_bytes(payload)


def resolve_scene_start(
    repo: Path,
    scene: str,
    selector: str,
    *,
    world_root: Path = WORLD_ROOT,
) -> dict[str, Any]:
    """Resolve an alias only within its explicit scene and verify frozen assets."""
    if scene not in FROZEN:
        raise ValueError("SCENE_INVALID")
    contract = start_contract(scene,selector)
    if selector not in contract["aliases"]:
        if selector in {"B0", "B1", "B2", "C0", "C1", "C2"}:
            raise ValueError("START_SCENE_ALIAS_MISMATCH")
        raise ValueError("START_ALIAS_INVALID")

    start_name = contract["aliases"][selector]
    start_alias = f"B{start_name[1:]}" if scene == "bookstore" else start_name
    starts_path = repo / contract["start_file"]
    roi_path = repo / contract["roi_file"]
    world_path = world_root / contract["world_file"]
    if sha256_file(starts_path) != contract["starts"]:
        raise ValueError("START_CONFIG_SHA_MISMATCH")
    if sha256_file(roi_path) != contract["roi"]:
        raise ValueError("ROI_DEFINITION_SHA_MISMATCH")
    actual_world_sha = sha256_file(world_path)
    if actual_world_sha != contract["world"]:
        raise ValueError("WORLD_SHA_MISMATCH")

    starts_data = json.loads(starts_path.read_text(encoding="utf-8"))
    roi_data = json.loads(roi_path.read_text(encoding="utf-8"))
    declared_scene = starts_data.get("scene_id", "bookstore" if scene == "bookstore" else None)
    if declared_scene != scene or roi_data.get("scene_id") != scene:
        raise ValueError("SCENE_CONFIG_MISMATCH")
    starts = starts_data.get("starts")
    if not isinstance(starts, dict) or start_name not in starts:
        raise ValueError("START_NOT_CONFIGURED")
    entry = starts[start_name]
    pose_keys = ("world_x_m", "world_y_m", "world_z_m", "world_yaw_rad")
    pose = [entry.get(key) for key in pose_keys]
    if any(isinstance(item, bool) or not isinstance(item, (int, float)) or
           not math.isfinite(float(item)) for item in pose):
        raise ValueError("START_POSE_INVALID")
    if abs(float(pose[0])) > 100 or abs(float(pose[1])) > 100 or not -10 <= float(pose[2]) <= 10:
        raise ValueError("START_POSE_OUT_OF_RANGE")
    if (starts_data.get("benchmark_world_sha256") != contract["world"] or
            roi_data.get("world_sha256") != contract["world"]):
        raise ValueError("SCENE_WORLD_BINDING_MISMATCH")

    pose_value = [float(item) for item in pose]
    return {
        "scene_id": scene,
        "start_alias": start_alias,
        "start_name": start_name,
        "coordinate_frame": starts_data.get("coordinate_frame", "world"),
        "coordinate_units": starts_data.get("coordinate_units", {"position": "m", "yaw": "rad"}),
        "start_pose_world": pose_value,
        "start_pose_sha256": canonical_sha256(pose_value),
        "start_source": entry.get("source", "NOT_RECORDED"),
        "start_source_detail": entry.get("source_detail", ""),
        "start_config_path": str(starts_path),
        "start_config_sha256": sha256_file(starts_path),
        "roi_definition_path": str(roi_path),
        "roi_definition_sha256": sha256_file(roi_path),
        "world_path": str(world_path),
        "world_sha256": actual_world_sha,
        "benchmark_launch_sha256": starts_data.get("benchmark_launch_sha256"),
        "benchmark_spawn_launch_sha256": starts_data.get("benchmark_spawn_launch_sha256"),
        "roi_reference_admission": roi_data.get("reference_admission", "NOT_VERIFIED"),
        "coverage_threshold": roi_data.get("coverage_threshold", "NOT_FROZEN"),
    }


def bind_episode_identity(
    start_identity: dict[str, Any],
    *,
    algorithm_id: str,
    strategy: str,
    repetition: int,
    seed: int,
    plan_key: str | None,
    episode_id: str,
    run_id: int,
    evidence_path: Path,
) -> dict[str, Any]:
    if repetition not in (1, 2):
        raise ValueError("REPETITION_INVALID")
    if not 0 <= seed <= 2**32 - 1:
        raise ValueError("SEED_INVALID")
    bound = dict(start_identity)
    bound.update(
        algorithm_id=algorithm_id,
        strategy=strategy,
        repetition=repetition,
        seed=seed,
        seed_applied_to_simulator="NOT_VERIFIED",
        plan_key=plan_key or make_plan_key(start_identity, algorithm_id, repetition, seed),
        plan_key_source="provided" if plan_key else "derived_from_identity",
        episode_id=episode_id,
        run_id=run_id,
        evidence_path=str(evidence_path.resolve()),
    )
    bound["identity_sha256"] = canonical_sha256(bound)
    return bound


def make_plan_key(start_identity: dict[str, Any], algorithm_id: str,
                  repetition: int, seed: int) -> str:
    return canonical_sha256({
        "scene_id": start_identity["scene_id"],
        "start_alias": start_identity["start_alias"],
        "start_pose_sha256": start_identity["start_pose_sha256"],
        "world_sha256": start_identity["world_sha256"],
        "start_config_sha256": start_identity["start_config_sha256"],
        "roi_definition_sha256": start_identity["roi_definition_sha256"],
        "algorithm_id": algorithm_id,
        "repetition": repetition,
        "seed": seed,
    })


def verify_episode_identity(value: dict[str, Any]) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("identity_sha256"), str):
        return False
    without_digest = {key: item for key, item in value.items() if key != "identity_sha256"}
    return canonical_sha256(without_digest) == value["identity_sha256"]


def identity_contract_error(value: dict[str, Any]) -> str | None:
    """Validate semantics separately from the caller-supplied content digest."""
    strategies = {
        "ORIGINAL_MRTSP": "original_mrtsp",
        "HEURISTIC_DP_ONLINE": "heuristic_dp",
        "TWO_STAGE_OURS_ONLINE": "two_stage_ours",
        **{name: name for name in (
            "FULL_PLANCOST_DP_V1", "FULL_PLANCOST_DA_V1",
            "FULL_PLANCOST_DIRECTION_V1", "FULL_PLANCOST_DA_DIRECTION_V1")},
    }
    algorithm = value.get("algorithm_id")
    if not isinstance(algorithm, str) or algorithm not in strategies or (
            value.get("strategy") != strategies[algorithm]):
        return "IDENTITY_STRATEGY_MISMATCH"
    seed, repeat = value.get("seed"), value.get("repetition")
    if (type(seed) is not int or not 0 <= seed < 2**32 or
            type(repeat) is not int or repeat not in (1, 2) or
            value.get("seed_applied_to_simulator") != "NOT_VERIFIED"):
        return "IDENTITY_SEED_OR_REPETITION_INVALID"
    try:
        expected = make_plan_key(value, algorithm, repeat, seed)
        if str(value.get("episode_id", "")).startswith("CH2_V641_PILOT_"):
            from scripts.e2.v641_pilot import reference, MODE
            if algorithm != MODE:
                return "V641_METHOD"
            reference(value["run_id"], value["scene_id"], value["start_alias"], repeat, seed)
            expected = canonical_sha256(["V641_RECOVERY_641002" if value["run_id"] == 641006 else "V641_PILOT", expected])
    except KeyError:
        return "IDENTITY_FIELDS_MISSING"
    if value.get("plan_key") != expected:
        return "IDENTITY_PLAN_KEY_MISMATCH"
    return None

SIDEROOM=dict(FROZEN["corridor"],starts="a6028376d3ed05aa3b5659c97432701fb285f24fb129b9dedb439d43952d9308",start_file="scripts/e2/config/sideroom_starts.json",aliases={"SR_LL":"SR_LL","SR_UR":"SR_UR"})
def start_contract(scene,selector):
    return SIDEROOM if scene=="corridor" and selector in SIDEROOM["aliases"] else FROZEN[scene]
