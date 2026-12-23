#!/usr/bin/env python3
"""Build the auditable V3 multi-start library and Experiment 3 gate.

V1/V2 remain historical inputs.  V3 deliberately separates static geometry,
local free-space, primary-component evidence, runtime readiness and formal
eligibility.  No status is upgraded from a clearance calculation alone.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from multi_start_library import ROBOT_RADIUS_M, collision_boxes, clearance


BOOKSTORE_R1 = {
    "start_id": "BOOKSTORE_S1_R1",
    "x": -4.956198621824216,
    "y": 5.530404044356381,
    "z": 0.11,
    "yaw": -2.653717756491,
}
BOOKSTORE_R1_ALIAS = "BOOKSTORE_S1_HISTORICAL_76002"
ORIGINAL_BOOKSTORE_S1_POSE = {
    "x": 5.2,
    "y": 5.6,
    "z": 0.11,
    "yaw": -math.pi / 2,
}
PRIMARY_COMPONENT_BY_SCENE = {"bookstore": 2, "corridor": None}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _bookstore_components(world: Path) -> dict[tuple[int, int], int]:
    """Reproduce V2's conservative grid only for explicit audit metadata."""
    from collections import deque
    from multi_start_library import collision_boxes, clearance

    boxes = collision_boxes(world)
    step, lower, upper = 0.2, -9.0, 9.0
    n = round((upper - lower) / step) + 1
    free: set[tuple[int, int]] = set()
    for i in range(n):
        for j in range(n):
            x, y = lower + i * step, lower + j * step
            if clearance(x, y, boxes)[0][0] >= ROBOT_RADIUS_M + step / math.sqrt(2):
                free.add((i, j))
    components: dict[tuple[int, int], int] = {}
    component = 0
    for cell in sorted(free):
        if cell in components:
            continue
        component += 1
        queue = deque([cell])
        components[cell] = component
        while queue:
            i, j = queue.popleft()
            for neighbour in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)):
                if neighbour in free and neighbour not in components:
                    components[neighbour] = component
                    queue.append(neighbour)
    return components


def _component_for(pose: dict[str, Any], components: dict[tuple[int, int], int] | None) -> int | None:
    if components is None:
        return None
    return components.get((round((pose["x"] + 9.0) / 0.2),
                           round((pose["y"] + 9.0) / 0.2)))


def _evidence(run_id: int | str | None, root: str | None, **extra: Any) -> dict[str, Any]:
    result = {"run_id": run_id, "root": root}
    result.update(extra)
    return result


def _qualification(row: dict[str, Any]) -> str:
    if row["start_id"] == "BOOKSTORE_S1":
        return "SUSPENDED_PENDING_VALIDATION"
    if row.get("runtime_readiness_status") != "PASS":
        return "PENDING_RUNTIME_VALIDATION"
    if row.get("explorer_dispatch_status") != "PASS":
        return "PENDING_RUNTIME_VALIDATION"
    if row.get("full_exploration_status") != "PASS":
        return "PENDING_RUNTIME_VALIDATION"
    if row.get("ground_support_status") not in {"VALIDATED_BY_RUNTIME", "VALIDATED_BY_HISTORICAL_RUNTIME"}:
        return "PENDING_RUNTIME_VALIDATION"
    if row.get("primary_component_status") not in {
            "PRIMARY_COMPONENT_VALIDATED", "HISTORICAL_TRAJECTORY_PRIMARY_COMPONENT"}:
        return "PENDING_RUNTIME_VALIDATION"
    return "FORMAL_ELIGIBLE"


def _seed_runtime_status(scene: str, row: dict[str, Any]) -> None:
    """Import only previously recorded facts; stale V2 S1 PASS is ignored."""
    sid = row["start_id"]
    for key in ("runtime_readiness_status", "explorer_dispatch_status", "full_exploration_status"):
        row[key] = "NOT_RUN"
    row["runtime_evidence"] = []
    if scene == "bookstore" and sid == "BOOKSTORE_S0":
        row["runtime_readiness_status"] = "PASS"
        row["explorer_dispatch_status"] = "PASS"
        row["full_exploration_status"] = "PASS"
        row["runtime_evidence"] = [
            _evidence(96007, "/home/robot/TAG_CH2_BOOKSTORE_VERIFIED_BASELINE_RESTORE_20261214_S0_RUN96007",
                      evidence_type="REAL_ROS_VERIFIED", role="CURRENT_BASELINE_READINESS"),
            _evidence(76002, "/home/robot/TAG_CH2_E2_OURS_ENDGAME_BOOKSTORE_76002_EVIDENCE",
                      evidence_type="HISTORICAL_REAL_EXPLORATION", role="HISTORICAL_BASELINE_EXPLORATION"),
        ]
    elif scene == "bookstore" and sid == "BOOKSTORE_S1":
        row["runtime_readiness_status"] = "FAIL"
        row["runtime_evidence"] = [_evidence(
            96008, "/home/robot/TAG_CH2_BOOKSTORE_VERIFIED_BASELINE_RESTORE_20261214_S1_READINESS_RUN96008",
            evidence_type="REAL_ROS_VERIFIED", role="AUTHORITATIVE_FAILURE",
            failure="LASER_SCAN_NOT_FRESH_VALID", final_scan="0/720")]
    elif scene == "corridor" and sid == "CORRIDOR_S1":
        row["runtime_readiness_status"] = "PASS"
        row["explorer_dispatch_status"] = "PASS"
        row["full_exploration_status"] = "PASS"
        row["runtime_evidence"] = [_evidence(
            94001, "/home/robot/TAG_CH2_CORRIDOR_S1_RETURN_V2_20261214_RUN94001",
            evidence_type="REAL_ROS_VERIFIED", role="FULL_EXPLORATION")]


def _add_component_evidence(scene: str, row: dict[str, Any], components: dict[tuple[int, int], int] | None) -> None:
    local = _component_for(row, components)
    primary = PRIMARY_COMPONENT_BY_SCENE[scene]
    row["local_component_id"] = local
    row["primary_component_id"] = primary
    row["same_primary_component"] = None if local is None or primary is None else local == primary
    if row.get("full_exploration_status") == "PASS" and (local is None or primary is None):
        row["primary_component_status"] = "HISTORICAL_TRAJECTORY_PRIMARY_COMPONENT"
        row["connectivity_evidence"] = {
            "status": "PRIMARY_COMPONENT_SUPPORTED_BY_REAL_TRAJECTORY",
            "grid_component_id": local,
            "historical_trajectory": "FULL_EXPLORATION_AND_RETURN_EVIDENCE",
            "interpretation": "runtime_trajectory_supports_reachability;_grid_component_not_available",
        }
    elif scene == "bookstore" and row["start_id"] == "BOOKSTORE_S1_R1":
        row["primary_component_status"] = "HISTORICAL_TRAJECTORY_PRIMARY_COMPONENT"
        row["connectivity_evidence"] = {
            "status": "CONSERVATIVE_GRID_FALSE_NEGATIVE_POSSIBLE",
            "grid_component_id": None,
            "historical_trajectory": "77002_REAL_EXPLORATION_REACHED_FRONTIER_AND_RETURNED",
            "interpretation": "grid_does_not_prove_primary_component_but_historical_trajectory_is_physical_evidence",
        }
    elif local is not None and primary is not None and local == primary:
        row["primary_component_status"] = "PRIMARY_COMPONENT_VALIDATED"
        row["connectivity_evidence"] = {
            "status": "CONSERVATIVE_GRID_SAME_PRIMARY_COMPONENT",
            "method": "V2_CONSERVATIVE_FOUR_NEIGHBOUR_GRID",
        }
    elif local is not None and primary is not None:
        row["primary_component_status"] = "DIFFERENT_CONSERVATIVE_COMPONENT_UNRESOLVED"
        row["connectivity_evidence"] = {
            "status": "CONSERVATIVE_GRID_DIFFERENT_COMPONENT",
            "method": "V2_CONSERVATIVE_FOUR_NEIGHBOUR_GRID",
            "caveat": "CONSERVATIVE_GRID_FALSE_NEGATIVE_POSSIBLE",
        }
    else:
        row["primary_component_status"] = "NOT_VERIFIED"
        row["connectivity_evidence"] = {"status": "NOT_VERIFIED", "method": "NO_RELIABLE_PRIMARY_COMPONENT_MODEL"}


def build(source: Path, output: Path, runtime_result: Path | None = None) -> dict[str, Any]:
    historical = json.loads(source.read_text(encoding="utf-8"))
    result: dict[str, Any] = {
        "schema": "tag_ch2_experiment_start_poses_v3",
        "configuration_version": "V3",
        "source_versions": ["TAG_CH2_EXPERIMENT_START_POSES_V1", "TAG_CH2_EXPERIMENT_START_POSES_V2"],
        "formal_eligibility_rule": "runtime_readiness+explorer_dispatch+full_exploration+ground_support+primary_component_evidence",
        "robot_clearance_model": historical["robot_clearance_model"],
        "scenes": {},
        "historical_records": [],
    }
    for scene, scene_data in historical["scenes"].items():
        world = Path(scene_data["world"])
        components = _bookstore_components(world) if scene == "bookstore" and world.is_file() else None
        candidates: list[dict[str, Any]] = []
        for old in scene_data["candidates"]:
            row = dict(old)
            if scene == "bookstore" and row["start_id"] == BOOKSTORE_R1_ALIAS:
                result["historical_records"].append({
                    "scene": scene, "start_id": BOOKSTORE_R1_ALIAS, "original_start_id_preserved": True,
                    "coordinates": {key: row[key] for key in ("x", "y", "z", "yaw")},
                    "formal_experiment_eligibility": "HISTORICAL_ALIAS_NOT_SCHEDULABLE",
                    "derived_replacement": "BOOKSTORE_S1_R1",
                    "evidence": "Run77002 historical identity is immutable; it is not renamed in raw evidence.",
                })
                row.update(BOOKSTORE_R1)
                row["derivation"] = "replacement_for_BOOKSTORE_S1_from_BOOKSTORE_S1_HISTORICAL_76002"
                row["derived_from"] = BOOKSTORE_R1_ALIAS
                row["replaces_for_future_experiments"] = "BOOKSTORE_S1"
            row["static_geometry_status"] = "PASS" if row.get("clearance_status") == "PASS" else "FAIL"
            row["local_free_space_status"] = "PASS" if row.get("clearance_status") == "PASS" else "FAIL"
            row["ground_support_status"] = "NOT_VERIFIED"
            _seed_runtime_status(scene, row)
            if row["runtime_readiness_status"] == "PASS":
                row["ground_support_status"] = "VALIDATED_BY_RUNTIME" if row["start_id"] == "BOOKSTORE_S1_R1" else "VALIDATED_BY_HISTORICAL_RUNTIME"
            _add_component_evidence(scene, row, components)
            row["validation_evidence"] = row.get("runtime_evidence", [])
            row["rejection_reason"] = None
            if row["start_id"] == "BOOKSTORE_S1":
                row["rejection_reason"] = "REPEATED_REAL_READINESS_FAILURE_LASER_SCAN_INVALID;_KEEP_SUSPENDED_PENDING_GEOMETRIC_ROOT_CAUSE"
            elif row["static_geometry_status"] != "PASS":
                row["rejection_reason"] = "STATIC_COLLISION_CLEARANCE_FAIL"
            row["formal_experiment_eligibility"] = _qualification(row)
            candidates.append(row)
        result["scenes"][scene] = {
            "scene": scene,
            "world": scene_data["world"],
            "world_sha256": scene_data["world_sha256"],
            "candidates": candidates,
            "formal_candidates": [r["start_id"] for r in candidates if r["formal_experiment_eligibility"] == "FORMAL_ELIGIBLE"],
            "pending_candidates": [r["start_id"] for r in candidates if r["formal_experiment_eligibility"] == "PENDING_RUNTIME_VALIDATION"],
        }
    if runtime_result:
        update_from_runtime(result, json.loads(runtime_result.read_text(encoding="utf-8")))
    output.mkdir(parents=True, exist_ok=True)
    (output / "TAG_CH2_EXPERIMENT_START_POSES_V3.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    csv_fields = ["scene", "start_id", "x", "y", "z", "yaw", "static_geometry_status", "ground_support_status",
                  "local_free_space_status", "local_component_id", "primary_component_id", "same_primary_component",
                  "primary_component_status", "runtime_readiness_status", "explorer_dispatch_status",
                  "full_exploration_status", "formal_experiment_eligibility", "rejection_reason"]
    with (output / "TAG_CH2_EXPERIMENT_START_POSES_V3.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=csv_fields, lineterminator="\n")
        writer.writeheader()
        for scene, data in result["scenes"].items():
            for row in data["candidates"]:
                writer.writerow({"scene": scene, **{field: row.get(field) for field in csv_fields if field != "scene"}})
    return result


def update_from_runtime(result: dict[str, Any], runtime: dict[str, Any]) -> None:
    scene = runtime.get("scene")
    start_id = runtime.get("start_id")
    rows = result.get("scenes", {}).get(scene, {}).get("candidates", [])
    row = next((item for item in rows if item.get("start_id") == start_id), None)
    if row is None:
        raise ValueError("RUNTIME_START_ID_NOT_IN_V3")
    if scene == "bookstore" and start_id == "BOOKSTORE_S1":
        raise ValueError("ORIGINAL_BOOKSTORE_S1_CANNOT_BE_RUNTIME_REACTIVATED")
    for key in ("runtime_readiness_status", "explorer_dispatch_status", "full_exploration_status"):
        if key in runtime:
            row[key] = runtime[key]
    row["runtime_evidence"] = [runtime]
    row["validation_evidence"] = [runtime]
    if runtime.get("runtime_readiness_status") == "PASS":
        row["ground_support_status"] = "VALIDATED_BY_RUNTIME"
    row["formal_experiment_eligibility"] = _qualification(row)
    result["scenes"][scene]["formal_candidates"] = [
        item["start_id"] for item in rows if item.get("formal_experiment_eligibility") == "FORMAL_ELIGIBLE"]
    result["scenes"][scene]["pending_candidates"] = [
        item["start_id"] for item in rows if item.get("formal_experiment_eligibility") == "PENDING_RUNTIME_VALIDATION"]


def experiment3_selection(v3: dict[str, Any]) -> dict[str, Any]:
    scenes: dict[str, Any] = {}
    for scene, data in v3.get("scenes", {}).items():
        selected = [
            {key: row[key] for key in ("start_id", "x", "y", "z", "yaw", "formal_experiment_eligibility")}
            for row in data.get("candidates", [])
            if row.get("formal_experiment_eligibility") == "FORMAL_ELIGIBLE"
        ]
        scenes[scene] = {"selected": selected, "excluded_non_formal": [
            row["start_id"] for row in data.get("candidates", [])
            if row.get("formal_experiment_eligibility") != "FORMAL_ELIGIBLE"
        ]}
    return {
        "schema": "tag_ch2_experiment3_start_poses_v1",
        "source_schema": v3.get("schema"),
        "scenes": scenes,
        "status": "READY_FOR_EXPERIMENT3_ONLY_WITH_FORMAL_ELIGIBLE_STARTS",
        "original_bookstore_s1_present": any(
            row.get("start_id") == "BOOKSTORE_S1" for row in v3["scenes"]["bookstore"]["candidates"]),
        "original_bookstore_s1_selected": any(
            row.get("start_id") == "BOOKSTORE_S1" for row in scenes["bookstore"]["selected"]),
    }


def write_distribution_maps(v3: dict[str, Any], output: Path) -> None:
    """Write a small review map; colors encode qualification, not performance."""
    import matplotlib.pyplot as plt

    colors = {
        "FORMAL_ELIGIBLE": "tab:green",
        "PENDING_RUNTIME_VALIDATION": "tab:orange",
        "SUSPENDED_PENDING_VALIDATION": "tab:red",
        "REJECTED_FOR_FORMAL_EXPERIMENTS": "black",
    }
    figures = output / "figures"
    figures.mkdir(parents=True, exist_ok=True)
    for scene, data in v3["scenes"].items():
        fig, ax = plt.subplots(figsize=(10, 6), dpi=140)
        for row in data["candidates"]:
            color = colors.get(row["formal_experiment_eligibility"], "tab:gray")
            ax.scatter([row["x"]], [row["y"]], c=color, s=50, edgecolors="black", linewidths=.3)
            ax.text(row["x"] + .12, row["y"] + .12, row["start_id"], fontsize=7)
        ax.set_title(f"TAG_CH2 V3 start-pose qualification: {scene}")
        ax.set_xlabel("world x (m)")
        ax.set_ylabel("world y (m)")
        ax.grid(True, alpha=.2)
        ax.text(.01, .01, "green=formal; orange=pending; red=suspended", transform=ax.transAxes, fontsize=8)
        fig.tight_layout()
        fig.savefig(figures / f"{scene.upper()}_START_POSES_V3.png")
        plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runtime-result", type=Path)
    args = parser.parse_args()
    result = build(args.source, args.output, args.runtime_result)
    selection = experiment3_selection(result)
    (args.output / "TAG_CH2_EXPERIMENT3_START_POSES_V1.json").write_text(
        json.dumps(selection, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_distribution_maps(result, args.output)
    print(json.dumps({"status": "PASS", "output": str(args.output),
                      "formal_candidates": {scene: data["selected"] for scene, data in selection["scenes"].items()}}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
