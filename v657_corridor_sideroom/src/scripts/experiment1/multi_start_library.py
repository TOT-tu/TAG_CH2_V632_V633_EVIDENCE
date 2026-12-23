#!/usr/bin/env python3
"""Build and validate the frozen Bookstore/Corridor multi-start library.

The validator consumes the benchmark world files directly.  It never upgrades
a pose to runtime or exploration success: those statuses can only be written
by the real ROS runner after the corresponding gate has passed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.e2.verify_bookstore_spawn_clearance import clearance, collision_boxes  # noqa: E402

ROBOT_RADIUS_M = math.hypot(0.22, 0.19) + 0.01 + 0.15
BODY_Z_MIN_M, BODY_Z_MAX_M = 0.08, 0.55


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def pose(text: str | None) -> tuple[float, float, float, float, float, float]:
    values = [float(value) for value in (text or "0 0 0 0 0 0").split()]
    if len(values) != 6:
        raise ValueError("SDF_POSE_INVALID")
    return tuple(values)  # type: ignore[return-value]


def compose(parent: tuple[float, ...], child: tuple[float, ...]) -> tuple[float, ...]:
    c, s = math.cos(parent[5]), math.sin(parent[5])
    return (parent[0] + c * child[0] - s * child[1],
            parent[1] + s * child[0] + c * child[1],
            parent[2] + child[2],
            0.0, 0.0, parent[5] + child[5])


def corridor_boxes(world: Path) -> list[dict[str, float | str]]:
    root = ET.parse(world).getroot().find("world")
    if root is None:
        raise ValueError("WORLD_SECTION_MISSING")
    boxes: list[dict[str, float | str]] = []
    for model in root.findall("model"):
        model_pose = pose(model.findtext("pose"))
        for link in model.findall("link"):
            link_pose = compose(model_pose, pose(link.findtext("pose")))
            for collision in link.findall("collision"):
                geometry = collision.find("geometry")
                box = geometry.find("box") if geometry is not None else None
                if box is None:
                    raise ValueError(f"CORRIDOR_NON_BOX_COLLISION:{model.get('name')}" )
                size = [float(value) for value in box.findtext("size", "").split()]
                if len(size) != 3 or any(value <= 0 for value in size):
                    raise ValueError("CORRIDOR_BOX_SIZE_INVALID")
                world_pose = compose(link_pose, pose(collision.findtext("pose")))
                boxes.append({
                    "name": f"{model.get('name','?')}/{link.get('name','?')}/{collision.get('name','?')}",
                    "x": world_pose[0], "y": world_pose[1], "z": world_pose[2],
                    "sx": size[0], "sy": size[1], "sz": size[2], "yaw": world_pose[5],
                })
    return boxes


def oriented_rect_distance(x: float, y: float, box: dict[str, float | str]) -> float:
    dx, dy = x - float(box["x"]), y - float(box["y"])
    c, s = math.cos(float(box["yaw"])), math.sin(float(box["yaw"]))
    lx, ly = c * dx + s * dy, -s * dx + c * dy
    gx = max(abs(lx) - float(box["sx"]) / 2.0, 0.0)
    gy = max(abs(ly) - float(box["sy"]) / 2.0, 0.0)
    return math.hypot(gx, gy)


def corridor_clearance(x: float, y: float, boxes: list[dict[str, float | str]]) -> tuple[float, str]:
    candidates = []
    for box in boxes:
        z0 = float(box["z"]) - float(box["sz"]) / 2.0
        z1 = float(box["z"]) + float(box["sz"]) / 2.0
        if z1 < BODY_Z_MIN_M or z0 > BODY_Z_MAX_M:
            continue
        candidates.append((oriented_rect_distance(x, y, box), str(box["name"])))
    return min(candidates) if candidates else (float("inf"), "NO_RELEVANT_COLLISION")


def line_connected(point: tuple[float, float], origin: tuple[float, float], check, step: float = 0.20) -> bool:
    distance = math.hypot(point[0] - origin[0], point[1] - origin[1])
    count = max(1, math.ceil(distance / step))
    def distance(value):
        return value[0] if isinstance(value, tuple) else value
    return all(distance(check(origin[0] + (point[0] - origin[0]) * i / count,
                              origin[1] + (point[1] - origin[1]) * i / count)) >= ROBOT_RADIUS_M
               for i in range(count + 1))


def candidates(scene: str) -> list[dict[str, object]]:
    if scene == "bookstore":
        rows = [
            ("BOOKSTORE_S0", 1.23, 6.35, 0.11, -3.10, "existing_S0"),
            ("BOOKSTORE_S1", 5.2, 5.6, 0.11, -math.pi / 2, "current_S1_contract"),
            ("BOOKSTORE_S1_HISTORICAL_76002", -4.956198621824216, 5.530404044356381, 0.11, -2.653717756491, "historical_76002_pose"),
            ("BOOKSTORE_S2", 1.3212591970558576, -6.202719720052776, 0.11, -0.05417250159, "historical_76002_pose"),
            ("BOOKSTORE_CANDIDATE_05", 0.0, 0.0, 0.11, 0.0, "new_static_candidate"),
            ("BOOKSTORE_CANDIDATE_06", 0.0, -5.0, 0.11, 0.0, "new_static_candidate"),
        ]
    else:
        rows = [
            ("CORRIDOR_S0", -8.11, 0.31, 0.10, 0.0, "existing_S0"),
            ("CORRIDOR_S1", 8.11, -0.31, 0.10, math.pi, "current_S1_contract"),
            ("CORRIDOR_CANDIDATE_03", -4.0, 0.0, 0.10, 0.0, "new_static_candidate"),
            ("CORRIDOR_CANDIDATE_04", 0.0, 0.0, 0.10, 0.0, "new_static_candidate"),
            ("CORRIDOR_CANDIDATE_05", 4.0, 1.70, 0.10, 0.0, "new_static_candidate"),
            ("CORRIDOR_CANDIDATE_06", 0.0, 1.70, 0.10, 0.0, "new_static_candidate"),
        ]
    return [{"start_id": name, "x": x, "y": y, "z": z, "yaw": yaw, "derivation": source}
            for name, x, y, z, yaw, source in rows]


def build_scene(scene: str, world: Path) -> tuple[dict, dict, dict]:
    rows = candidates(scene)
    if scene == "bookstore":
        geometry = collision_boxes(world)
        def check(x, y):
            nearest = clearance(x, y, geometry)
            return nearest[0]
        def detail(x, y):
            nearest = clearance(x, y, geometry)[0]
            return nearest[0], nearest[1]
        source_geometry = {"collision_box_count": len(geometry), "parser": "benchmark_mesh_collision_boxes"}
    else:
        geometry = corridor_boxes(world)
        def check(x, y):
            return corridor_clearance(x, y, geometry)
        def detail(x, y):
            return corridor_clearance(x, y, geometry)
        source_geometry = {"collision_box_count": len(geometry), "parser": "benchmark_direct_sdf_boxes"}

    origin = (float(rows[0]["x"]), float(rows[0]["y"]))
    validation_rows = []
    connectivity_rows = []
    for row in rows:
        x, y = float(row["x"]), float(row["y"])
        nearest_distance, nearest_name = detail(x, y)
        clearance_pass = nearest_distance >= ROBOT_RADIUS_M
        connected = line_connected((x, y), origin, detail) if clearance_pass else False
        status = "STATIC_GEOMETRY_PASS" if clearance_pass else "CANDIDATE"
        reason = ("CLEARANCE_PASS_CONNECTIVITY_REPORTED_SEPARATELY" if status == "STATIC_GEOMETRY_PASS"
                  else "CLEARANCE_INSUFFICIENT")
        validation_rows.append({
            **row, "nearest_obstacle": nearest_name, "nearest_clearance_m": nearest_distance,
            "required_clearance_m": ROBOT_RADIUS_M, "clearance_status": "PASS" if clearance_pass else "FAIL",
            "status": status, "reason": reason,
            "runtime_readiness_status": "NOT_RUN", "explorer_dispatch_status": "NOT_RUN",
            "full_exploration_status": "NOT_RUN",
        })
        connectivity_rows.append({"start_id": row["start_id"], "origin_start_id": rows[0]["start_id"],
                                  "status": "PASS" if connected else "NOT_PROVEN",
                                  "method": "straight_line_sampled_at_0.20m", "clearance_based": True})

    validation = {"schema": "tag_ch2_start_pose_geometry_validation_v1", "scene": scene,
                  "world": str(world), "world_sha256": sha256(world),
                  "robot_footprint_radius_m": math.hypot(.22, .19), "footprint_padding_m": .01,
                  "extra_safety_margin_m": .15, "required_clearance_m": ROBOT_RADIUS_M,
                  "source_geometry": source_geometry, "candidates": validation_rows,
                  "static_pass_count": sum(r["status"] == "STATIC_GEOMETRY_PASS" for r in validation_rows),
                  "higher_statuses_not_inferred": True}
    connectivity = {"schema": "tag_ch2_start_pose_connectivity_report_v1", "scene": scene,
                    "world_sha256": sha256(world), "checks": connectivity_rows,
                    "status": "PASS" if all(r["status"] == "PASS" for r in connectivity_rows[:4]) else "PARTIAL"}
    return {"scene": scene, "world": str(world), "world_sha256": sha256(world),
            "candidates": validation_rows}, validation, connectivity


def write_png(path: Path, scene: str, world: Path, rows: list[dict]) -> None:
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(10, 6), dpi=140)
    if scene == "corridor":
        for box in corridor_boxes(world):
            ax.add_patch(plt.Rectangle((float(box["x"]) - float(box["sx"]) / 2,
                                        float(box["y"]) - float(box["sy"]) / 2),
                                       float(box["sx"]), float(box["sy"]), color="0.75"))
        ax.set_xlim(-10, 10); ax.set_ylim(-8, 8)
    else:
        ax.set_xlim(-10, 10); ax.set_ylim(-9, 9)
        ax.text(0.02, 0.98, "Bookstore mesh collision geometry validated by conservative parser",
                transform=ax.transAxes, va="top", fontsize=8)
    for row in rows:
        color = "tab:green" if row["status"] == "STATIC_GEOMETRY_PASS" else "tab:orange"
        ax.scatter([row["x"]], [row["y"]], c=color, s=35)
        ax.text(float(row["x"]) + .12, float(row["y"]) + .12, str(row["start_id"]), fontsize=7)
    ax.set_title(f"TAG_CH2 multi-start static library: {scene}")
    ax.set_xlabel("world x (m)"); ax.set_ylabel("world y (m)"); ax.grid(True, alpha=.2)
    fig.tight_layout(); fig.savefig(path); plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--benchmark-root", type=Path, default=Path("/home/robot/autonomous-exploration-demo-benchmark"))
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "figures").mkdir(exist_ok=True)
    outputs = {"schema": "tag_ch2_experiment_start_poses_v1", "robot_clearance_model": {
        "footprint_vertices": [[.22, .19], [.22, -.19], [-.22, -.19], [-.22, .19]],
        "padding_m": .01, "extra_safety_margin_m": .15, "required_center_clearance_m": ROBOT_RADIUS_M}, "scenes": {}}
    validations, connectivity = [], []
    csv_rows = []
    for scene in ("bookstore", "corridor"):
        world = args.benchmark_root / "simulation/worlds" / scene / f"{scene}.world"
        library, validation, report = build_scene(scene, world)
        outputs["scenes"][scene] = library
        validations.append(validation); connectivity.append(report)
        for row in library["candidates"]:
            csv_rows.append({"scene": scene, **row})
    for scene in ("bookstore", "corridor"):
        world = args.benchmark_root / "simulation/worlds" / scene / f"{scene}.world"
        write_png(args.output_dir / "figures" / f"{scene.upper()}_START_POSES.png", scene, world,
                  outputs["scenes"][scene]["candidates"])
    (args.output_dir / "TAG_CH2_EXPERIMENT_START_POSES_V1.json").write_text(json.dumps(outputs, indent=2) + "\n")
    (args.output_dir / "TAG_CH2_START_POSE_GEOMETRY_VALIDATION.json").write_text(json.dumps({"scenes": validations}, indent=2) + "\n")
    (args.output_dir / "TAG_CH2_START_POSE_CONNECTIVITY_REPORT.json").write_text(json.dumps({"scenes": connectivity}, indent=2) + "\n")
    with (args.output_dir / "TAG_CH2_EXPERIMENT_START_POSES_V1.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=sorted(csv_rows[0]))
        writer.writeheader(); writer.writerows(csv_rows)
    print(json.dumps({"status": "PASS", "output_dir": str(args.output_dir),
                      "static_pass_counts": {v["scene"]: v["static_pass_count"] for v in validations}}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
