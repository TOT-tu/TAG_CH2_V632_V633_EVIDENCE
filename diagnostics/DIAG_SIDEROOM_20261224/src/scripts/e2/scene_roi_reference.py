#!/usr/bin/env python3
"""Offline scene ROI construction and synthetic map-registration evaluation."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET
from typing import Any

import yaml
import cv2
import numpy as np
from scipy import ndimage

if __package__ in (None, ""):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2.bookstore_coverage_reference import (
    coverage as evaluate_registered_coverage,
    generate as generate_bookstore_roi,
    registration_gate,
)
from scripts.e2.multistart_contract import FROZEN, sha256_file

ROBOT_FOOTPRINT = ((0.22, 0.19), (0.22, -0.19), (-0.22, -0.19), (-0.22, 0.19))
ROBOT_Z_BAND = (0.08, 0.55)


# Independently recorded V6.9 offline reference rasters (row-major binary uint8).
# These fingerprints do not grant live registration or formal admission.
DRAFT_MASKS = {
    "bookstore": ((332, 354), (-8.85, -8.3),
                  "3d25b8f8d312212dd94f625b2b88079478784a93db3168c54789109a38dd6ce8"),
    "corridor": ((360, 440), (-11., -9.),
                 "2cde19419b02dbea5234dbe492d2f689b54e98fed96188fcf0b3f0033118f35b"),
}


def check_navigation_geometry(path: Path, roi: dict) -> dict:
    config = yaml.safe_load(path.read_text())
    for name in ("local_costmap", "global_costmap"):
        params = config[name][name]["ros__parameters"]
        footprint = params.get("footprint")
        if isinstance(footprint, str):
            footprint = json.loads(footprint)
        if (footprint != roi["robot_footprint_m"] or
                params.get("footprint_padding") != roi["footprint_padding_m"] or
                params.get("resolution") != roi["resolution_m"]):
            raise ValueError("NAVIGATION_GEOMETRY_MISMATCH:" + name)
    return {"navigation_sha256": sha256_file(path), "source": "LOCAL_CONFIG_ONLY",
            "additional_margin_source": "OFFLINE_ROI_POLICY", "runtime": "NOT_VERIFIED"}


def _box_distance(x, y, box):
    cx, cy, *_, yaw = box["world_pose"]
    dx, dy = x - cx, y - cy
    c, s = math.cos(yaw), math.sin(yaw)
    return math.hypot(max(0., abs(c*dx + s*dy) - box["size_m"][0]/2),
                      max(0., abs(c*dy - s*dx) - box["size_m"][1]/2))


def _parse_pose(node: ET.Element | None) -> tuple[float, float, float, float, float, float]:
    if node is None:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    if node.attrib.get("relative_to") or node.attrib.get("rotation_format"):
        raise ValueError("CORRIDOR_RELATIVE_OR_NON_EULER_POSE_UNSUPPORTED")
    values = tuple(float(value) for value in (node.text or "").split())
    if len(values) != 6 or not all(math.isfinite(value) for value in values):
        raise ValueError("CORRIDOR_POSE_INVALID")
    if abs(values[3]) > 1e-8 or abs(values[4]) > 1e-8:
        raise ValueError("CORRIDOR_ROLL_PITCH_UNSUPPORTED")
    return values  # type: ignore[return-value]


def _compose_pose(parent: tuple[float, ...], child: tuple[float, ...]) -> tuple[float, ...]:
    px, py, pz, _, _, pyaw = parent
    cx, cy, cz, _, _, cyaw = child
    cosine, sine = math.cos(pyaw), math.sin(pyaw)
    return (px + cosine * cx - sine * cy, py + sine * cx + cosine * cy,
            pz + cz, 0.0, 0.0, pyaw + cyaw)


def _world_boxes(world_path: Path) -> tuple[tuple[float, float, float, float], list[dict[str, Any]], dict[str, Any]]:
    root = ET.parse(world_path).getroot().find("world")
    if root is None or root.get("name") != "corridor":
        raise ValueError("CORRIDOR_WORLD_NAME_INVALID")
    floor_bounds = None
    obstacles: list[dict[str, Any]] = []
    model_names = []
    collision_count = 0
    selected_count = 0
    for model in root.findall("model"):
        name = model.get("name", "")
        model_names.append(name)
        if model.findtext("static") != "true":
            raise ValueError("CORRIDOR_NONSTATIC_MODEL_UNSUPPORTED:" + name)
        model_pose = _parse_pose(model.find("pose"))
        for link in model.findall("link"):
            link_pose = _compose_pose(model_pose, _parse_pose(link.find("pose")))
            collisions = link.findall("collision")
            for collision in collisions:
                collision_count += 1
                collision_pose = _compose_pose(link_pose, _parse_pose(collision.find("pose")))
                geometry = collision.find("geometry")
                box = geometry.find("box") if geometry is not None else None
                if box is None or geometry is None or len(list(geometry)) != 1:
                    raise ValueError("CORRIDOR_UNSUPPORTED_COLLISION_GEOMETRY:" + name)
                size = tuple(float(value) for value in (box.findtext("size") or "").split())
                if len(size) != 3 or any(not math.isfinite(value) or value <= 0 for value in size):
                    raise ValueError("CORRIDOR_BOX_SIZE_INVALID:" + name)
                if name == "floor":
                    if floor_bounds is not None:
                        raise ValueError("CORRIDOR_FLOOR_MODEL_DUPLICATE")
                    if abs(collision_pose[5]) > 1e-8:
                        raise ValueError("CORRIDOR_ROTATED_FLOOR_UNSUPPORTED")
                    floor_bounds = (collision_pose[0] - size[0] / 2,
                                    collision_pose[0] + size[0] / 2,
                                    collision_pose[1] - size[1] / 2,
                                    collision_pose[1] + size[1] / 2)
                    continue
                z_min, z_max = collision_pose[2] - size[2] / 2, collision_pose[2] + size[2] / 2
                if z_max < ROBOT_Z_BAND[0] or z_min > ROBOT_Z_BAND[1]:
                    continue
                half_x, half_y = size[0] / 2, size[1] / 2
                cosine, sine = math.cos(collision_pose[5]), math.sin(collision_pose[5])
                corners = []
                for x, y in ((-half_x, -half_y), (half_x, -half_y),
                             (half_x, half_y), (-half_x, half_y)):
                    corners.append((collision_pose[0] + cosine * x - sine * y,
                                    collision_pose[1] + sine * x + cosine * y))
                obstacles.append({"model": name, "link": link.get("name", ""),
                                  "collision": collision.get("name", ""),
                                  "world_pose": collision_pose, "size_m": size,
                                  "z_range_m": [z_min, z_max], "corners_world_xy": corners})
                selected_count += 1
    if floor_bounds is None or not obstacles:
        raise ValueError("CORRIDOR_GEOMETRY_INCOMPLETE")
    if set(model_names) != {"floor", "wall_layout"}:
        raise ValueError("CORRIDOR_MODEL_SET_UNEXPECTED")
    return floor_bounds, obstacles, {
        "model_names": model_names,
        "collision_count": collision_count,
        "obstacles_intersecting_robot_height": selected_count,
        "robot_height_band_m": list(ROBOT_Z_BAND),
        "geometry_parser": "SDF direct static model/link collision boxes; yaw-only transforms",
        "unsupported_geometry_policy": "reject",
    }


def generate_corridor_roi(world: Path, starts_path: Path, roi_definition: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    if sha256_file(world) != FROZEN["corridor"]["world"]:
        raise ValueError("WORLD_SHA_MISMATCH")
    if sha256_file(starts_path) != FROZEN["corridor"]["starts"]:
        raise ValueError("START_CONFIG_SHA_MISMATCH")
    if sha256_file(roi_definition) != FROZEN["corridor"]["roi"]:
        raise ValueError("ROI_DEFINITION_SHA_MISMATCH")
    starts_data = json.loads(starts_path.read_text(encoding="utf-8"))
    roi_data = json.loads(roi_definition.read_text(encoding="utf-8"))
    if starts_data.get("scene_id") != "corridor" or roi_data.get("scene_id") != "corridor":
        raise ValueError("ROI_SCENE_MISMATCH")
    if roi_data.get("world_sha256") != FROZEN["corridor"]["world"]:
        raise ValueError("ROI_WORLD_MISMATCH")
    resolution = float(roi_data["resolution_m"])
    if not math.isfinite(resolution) or resolution <= 0:
        raise ValueError("ROI_RESOLUTION_INVALID")
    floor, boxes, geometry_summary = _world_boxes(world)
    xmin, xmax, ymin, ymax = floor
    width = int(round((xmax - xmin) / resolution))
    height = int(round((ymax - ymin) / resolution))
    occupied = np.zeros((height, width), dtype=np.uint8)
    for item in boxes:
        pixels = np.rint([[(x - xmin) / resolution, (y - ymin) / resolution]
                          for x, y in item["corners_world_xy"]]).astype(np.int32)
        cv2.fillConvexPoly(occupied, cv2.convexHull(pixels), 1)

    footprint_radius = math.hypot(0.22, 0.19) + float(roi_data["footprint_padding_m"])
    required_clearance = footprint_radius + float(roi_data["additional_clearance_margin_m"])
    conservative_radius = required_clearance + resolution * math.sqrt(2) / 2
    radius_cells = int(math.ceil(conservative_radius / resolution))
    yy, xx = np.ogrid[-radius_cells:radius_cells + 1, -radius_cells:radius_cells + 1]
    kernel = (((xx * resolution) ** 2 + (yy * resolution) ** 2) <= conservative_radius ** 2).astype(np.uint8)
    free = (occupied == 0).astype(np.uint8)
    traversable = cv2.erode(free, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    labels, component_count = ndimage.label(traversable, structure=ndimage.generate_binary_structure(2, 1))

    start_components = {}
    start_clearance = {}
    half_cell_diagonal = resolution * math.sqrt(2) / 2
    for name, start in starts_data["starts"].items():
        x, y = float(start["world_x_m"]), float(start["world_y_m"])
        ix, iy = int((x - xmin) / resolution), int((y - ymin) / resolution)
        if not (0 <= ix < width and 0 <= iy < height):
            raise ValueError("START_OUTSIDE_FLOOR:" + name)
        component = int(labels[iy, ix])
        if component == 0:
            raise ValueError("START_BLOCKED_BY_FOOTPRINT:" + name)
        start_components[name] = component
        # Avoid a grid-centre bias at mirrored starts. Use the real oriented boxes.
        center_lower_bound = min(_box_distance(x, y, box) for box in boxes)
        if center_lower_bound < required_clearance:
            raise ValueError("START_CLEARANCE_INSUFFICIENT:" + name)
        start_clearance[name] = {
            "center_to_collision_lower_bound_m": center_lower_bound,
            "footprint_radius_m": footprint_radius,
            "extra_clearance_margin_m": float(roi_data["additional_clearance_margin_m"]),
            "net_clearance_lower_bound_m": center_lower_bound - footprint_radius,
            "location_is_in_eroded_free_mask": True,
        }
    if len(set(start_components.values())) != 1:
        raise ValueError("STARTS_NOT_IN_SAME_TRAVERSABLE_COMPONENT")
    component = next(iter(start_components.values()))
    mask = (labels == component).astype(np.uint8)
    detail = {
        "schema": "tag_ch2_corridor_roi_static_draft_v1",
        "scene_id": "corridor",
        "status": "PASS_STATIC_GEOMETRY",
        "world_sha256": sha256_file(world),
        "start_config_sha256": sha256_file(starts_path),
        "roi_definition_sha256": sha256_file(roi_definition),
        "origin_world_xy_m": [xmin, ymin],
        "resolution_m": resolution,
        "width": width,
        "height": height,
        "floor_bounds_world_xy_m": [xmin, xmax, ymin, ymax],
        "robot_footprint_m": [list(point) for point in ROBOT_FOOTPRINT],
        "footprint_padding_m": float(roi_data["footprint_padding_m"]),
        "additional_clearance_margin_m": float(roi_data["additional_clearance_margin_m"]),
        "conservative_rasterized_erosion_radius_m": conservative_radius,
        "rasterization_error_bound_m": half_cell_diagonal,
        "obstacle_count": len(boxes),
        "raw_free_cells": int(free.sum()),
        "traversable_cells": int(traversable.sum()),
        "traversable_component_count": int(component_count),
        "selected_component_cells": int(mask.sum()),
        "selected_component_area_m2": float(mask.sum()) * resolution ** 2,
        "start_components": start_components,
        "start_clearance_audit": start_clearance,
        "geometry_summary": geometry_summary,
        "reference_admission": roi_data["reference_admission"],
        "coverage_threshold": roi_data["coverage_threshold"],
        "qualification_limit": roi_data["qualification_limit"],
    }
    return mask, occupied, traversable, detail


def generate_scene_rois(scene: str, world: Path, starts_path: Path, roi_definition: Path,
                        navigation: Path | None = None) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]]:
    if scene not in FROZEN:
        raise ValueError("SCENE_INVALID")
    if scene == "corridor":
        generated = generate_corridor_roi(world, starts_path, roi_definition)
        if navigation is not None:
            generated[3]["navigation_check"] = check_navigation_geometry(
                navigation, json.loads(roi_definition.read_text()))
        return {name: generated for name in json.loads(starts_path.read_text())["starts"]}
    if navigation is None:
        raise ValueError("BOOKSTORE_NAVIGATION_REQUIRED")
    if sha256_file(roi_definition) != FROZEN["bookstore"]["roi"]:
        raise ValueError("ROI_DEFINITION_SHA_MISMATCH")
    if sha256_file(starts_path) != FROZEN["bookstore"]["starts"]:
        raise ValueError("START_CONFIG_SHA_MISMATCH")
    navigation_check = check_navigation_geometry(navigation, json.loads(roi_definition.read_text()))
    result = {}
    for name in ("S0", "S1", "S2"):
        result[name] = generate_bookstore_roi(
            world, starts_path, navigation, name, roi_definition=roi_definition)
        result[name][3]["navigation_check"] = navigation_check
    base = result["S0"][0]
    if any(not np.array_equal(base, result[name][0]) for name in ("S1", "S2")):
        raise ValueError("BOOKSTORE_START_ROI_NOT_INVARIANT")
    return result


def evaluate_synthetic_map(
    scene: str,
    roi_definition: Path,
    world_sha256: str,
    mask: np.ndarray,
    world_origin: tuple[float, float],
    grid: np.ndarray,
    grid_origin: tuple[float, float],
    grid_resolution: float,
    world_landmarks: list[list[float]],
    map_landmarks: list[list[float]],
    rotation: list[list[float]],
    translation: list[float],
    regions: list[str],
    grid_yaw: float = 0.0,
) -> dict[str, Any]:
    if scene not in FROZEN or sha256_file(roi_definition) != FROZEN[scene]["roi"]:
        return {"status": "NOT_VERIFIED", "coverage": None, "reason": "ROI_IDENTITY_MISMATCH",
                "formal_reference_admission": "NOT_VERIFIED"}
    roi_data = json.loads(roi_definition.read_text(encoding="utf-8"))
    if roi_data.get("scene_id") != scene or roi_data.get("world_sha256") != world_sha256:
        return {"status": "NOT_VERIFIED", "coverage": None, "reason": "ROI_SCENE_OR_WORLD_MISMATCH",
                "formal_reference_admission": "NOT_VERIFIED"}
    shape, origin, digest = DRAFT_MASKS[scene]
    if (not isinstance(mask, np.ndarray) or mask.shape != shape or
            not np.array_equal(world_origin, origin) or not np.isin(mask, [0, 1]).all() or
            hashlib.sha256(mask.astype(np.uint8).tobytes()).hexdigest() != digest):
        return {"status": "NOT_VERIFIED", "coverage": None, "reason": "ROI_RASTER_MISMATCH",
                "formal_reference_admission": "NOT_VERIFIED"}
    registration = registration_gate(world_landmarks, map_landmarks, rotation, translation, regions)
    if registration != "PASS":
        return {"status": "NOT_VERIFIED", "coverage": None, "reason": "REGISTRATION_NOT_VERIFIED",
                "registration_status": registration, "formal_reference_admission": "NOT_VERIFIED"}
    measured = evaluate_registered_coverage(
        mask, world_origin, (rotation, translation), grid, grid_origin,
        grid_resolution, registration_status="PASS", grid_yaw=grid_yaw,
        reference_status="PASS")
    if measured.get("status") != "PASS":
        return {"status": "NOT_VERIFIED", "coverage": None, "reason": "COVERAGE_INPUT_INVALID",
                "registration_status": registration, "formal_reference_admission": "NOT_VERIFIED"}
    return {
        **measured,
        "status": "SYNTHETIC_ONLY",
        "registration_status": registration,
        "scene_id": scene,
        "world_sha256": world_sha256,
        "roi_definition_sha256": sha256_file(roi_definition),
        "formal_reference_admission": "NOT_VERIFIED",
        "qualification_limit": roi_data.get("qualification_limit"),
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", choices=("bookstore", "corridor"), required=True)
    parser.add_argument("--world", type=Path, required=True)
    parser.add_argument("--starts", type=Path, required=True)
    parser.add_argument("--roi-definition", type=Path, required=True)
    parser.add_argument("--navigation", type=Path)
    parser.add_argument("--output-prefix", type=Path, required=True)
    args = parser.parse_args()
    generated = generate_scene_rois(args.scene, args.world, args.starts,
                                    args.roi_definition, args.navigation)
    args.output_prefix.parent.mkdir(parents=True, exist_ok=True)
    if args.scene == "corridor":
        mask, occupied, traversable, detail = generated["C0"]
        np.savez_compressed(str(args.output_prefix) + ".npz",
                            mask=mask, occupied=occupied, traversable=traversable)
        detail["mask_npz_sha256"] = sha256_file(Path(str(args.output_prefix) + ".npz"))
        Path(str(args.output_prefix) + ".json").write_text(
            json.dumps(detail, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    else:
        details = {}
        for name, (mask, occupied, interior, detail) in generated.items():
            np.savez_compressed(f"{args.output_prefix}_{name}.npz",
                                mask=mask, occupied=occupied, interior=interior)
            detail["mask_npz_sha256"] = sha256_file(Path(f"{args.output_prefix}_{name}.npz"))
            details[name] = detail
        Path(str(args.output_prefix) + ".json").write_text(
            json.dumps(details, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
