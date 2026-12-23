"""Static launch geometry. No runtime TF, navigation or formal admission."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import cv2
import numpy as np
from scipy import ndimage

from scripts.e2.multistart_contract import FROZEN, WORLD_ROOT
from scripts.e2.scene_roi_reference import DRAFT_MASKS, _world_boxes, generate_scene_rois
from scripts.e2.verify_bookstore_spawn_clearance import collision_boxes

ROOT = Path(__file__).resolve().parents[2]
NAV = WORLD_ROOT.parent / "Week-7-8-ROS2-Navigation/bme_ros2_navigation/config/navigation.yaml"


def rotate(vertices, x, y, yaw):
    c, s = math.cos(yaw), math.sin(yaw)
    return np.asarray(vertices) @ np.array([[c, s], [-s, c]]) + [x, y]


def obstacles(scene, world):
    if scene == "corridor":
        for b in _world_boxes(world)[1]:
            yield b["link"] + "/" + b["collision"], np.array(b["corners_world_xy"])
        return
    for name, origin, bounds, triangles in collision_boxes(world):
        if triangles is not None:
            for tri in triangles:
                if min(p[2] for p in tri) <= .55 and max(p[2] for p in tri) >= .08:
                    yield name, np.array(tri)[:, :2]
        elif origin[2]+bounds[2][0] <= .55 and origin[2]+bounds[2][1] >= .08:
            yield name, rotate([(x,y) for x in bounds[0] for y in bounds[1]],
                               origin[0], origin[1], origin[5])


def gap(polygon, point):
    return max(0., -cv2.pointPolygonTest(polygon, tuple(map(float, point)), True))


def check_start(start, definition, shapes, mask, origin):
    x, y, yaw = (start[k] for k in ("world_x_m", "world_y_m", "world_yaw_rad"))
    footprint = np.array(definition["robot_footprint_m"])
    padded = footprint + np.sign(footprint)*definition["footprint_padding_m"]
    hull = cv2.convexHull(rotate(padded, x, y, yaw).astype(np.float32))
    margin = definition["additional_clearance_margin_m"]
    radius = float(np.linalg.norm(padded, axis=1).max())
    center, nearest = min((gap(poly, (x,y)), name) for name,poly in shapes)
    # Circumscribed disk proves separation before using vertex-to-edge distances.
    if center <= radius + margin:
        raise ValueError("INSUFFICIENT_ROTATION_CLEARANCE")
    distance, obstacle = min((min(min(gap(poly, p) for p in hull[:,0]),
                                  min(gap(hull, p) for p in poly[:,0])), name)
                             for name,poly in shapes)
    res = definition["resolution_m"]
    # A 30 cm straight segment samples the connected mask at half-cell intervals.
    forward = 0.
    for d in np.linspace(0, .30, math.ceil(.60/res)+1):
        px, py = x+d*math.cos(yaw), y+d*math.sin(yaw)
        col, row = math.floor((px-origin[0])/res), math.floor((py-origin[1])/res)
        if not (0 <= row < len(mask) and 0 <= col < mask.shape[1] and mask[row,col]):
            if d == 0:
                raise ValueError("START_OUTSIDE_CONNECTED_ROI")
            break
        if min(gap(poly, (px,py)) for _,poly in shapes) <= radius+margin+res/4:
            break
        forward = float(d)
    return dict(pose=[x,y,start["world_z_m"],yaw], nearest_center=nearest,
                center_m=center, nearest_footprint=obstacle, padded_gap_m=distance,
                net_gap_m=distance-margin, rotation_reserve_m=center-radius-margin,
                forward_verified_m=forward, straight_30cm_clear=forward == .30)


def calibrate(scene):
    spec = FROZEN[scene]
    world = WORLD_ROOT / spec["world_file"]
    starts = ROOT / spec["start_file"]
    roi = ROOT / spec["roi_file"]
    definition = json.loads(roi.read_text())
    generated = generate_scene_rois(scene, world, starts, roi, NAV)
    shapes = [(name,cv2.convexHull(poly.astype(np.float32))) for name,poly in obstacles(scene, world)]
    shape, origin, digest = DRAFT_MASKS[scene]
    results = {}
    for name, start in json.loads(starts.read_text())["starts"].items():
        mask, occupied, _, detail = generated[name]
        mask = mask.astype(np.uint8)
        if (mask.shape != shape or tuple(detail["origin_world_xy_m"]) != origin
                or hashlib.sha256(mask.tobytes()).hexdigest() != digest
                or np.any(mask & occupied.astype(np.uint8)) or ndimage.label(mask)[1] != 1
                or mask[[0,-1]].any() or mask[:,[0,-1]].any()):
            raise ValueError("INVALID_CONNECTED_ROI")
        results[name] = check_start(start, definition, shapes, mask, origin)
    rows, cols = np.nonzero(mask)
    res = definition["resolution_m"]
    points = np.column_stack((cols+.5,rows+.5))*res+origin
    return dict(scene=scene, world_sha256=spec["world"], roi_definition_sha256=spec["roi"],
                navigation=detail["navigation_check"], starts=results, cells=len(points),
                area_m2=len(points)*res**2, origin=origin, resolution=res, shape=shape,
                mask_sha256=digest, footprint=definition["robot_footprint_m"],
                padding_m=definition["footprint_padding_m"],
                margin_m=definition["additional_clearance_margin_m"],
                formal_admission=False), points


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", choices=FROZEN, required=True)
    parser.add_argument("--start", required=True)
    args = parser.parse_args()
    report, _ = calibrate(args.scene)
    if args.start not in report["starts"]:
        parser.error("SCENE_START_MISMATCH")
    if not report["starts"][args.start]["straight_30cm_clear"]:
        parser.error("FORWARD_CLEARANCE_REVIEW_REQUIRED")
    print(json.dumps(report, indent=2, allow_nan=False))
