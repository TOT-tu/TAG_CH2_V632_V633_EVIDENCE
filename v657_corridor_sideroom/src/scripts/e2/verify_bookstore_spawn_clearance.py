#!/usr/bin/env python3
"""Conservative horizontal collision-box preflight for frozen Bookstore spawn poses.

This uses the Benchmark world/model collision geometry, not an RViz image.  A
positive distance to every enclosing mesh box proves horizontal separation;
a zero distance is inconclusive and blocks the spawn.  Final ROS footprint and
sensor checks are still required before Explorer Start.
"""
import argparse
import json
import math
import pathlib
import xml.etree.ElementTree as ET

NS = {"c": "http://www.collada.org/2005/11/COLLADASchema"}


def pose(text):
    values = [float(x) for x in (text or "0 0 0 0 0 0").split()]
    if len(values) != 6:
        raise ValueError("invalid SDF pose")
    return values


def mesh_box(mesh_file, scale):
    root = ET.parse(mesh_file).getroot()
    unit = root.find(".//c:unit", NS)
    factor = float(unit.attrib.get("meter", "1")) if unit is not None else 1.0
    positions = []
    for arr in root.findall(".//c:library_geometries//c:float_array", NS):
        if "POSITION" in arr.attrib.get("id", ""):
            numbers = [float(x) for x in (arr.text or "").split()]
            if len(numbers) % 3:
                raise ValueError("bad Collada positions")
            positions += [numbers[i:i + 3] for i in range(0, len(numbers), 3)]
    if not positions:
        raise ValueError("missing collision vertices: " + str(mesh_file))
    matrices = []
    for mat in root.findall(".//c:library_visual_scenes//c:matrix", NS):
        matrix = [float(x) for x in (mat.text or "").split()]
        if len(matrix) != 16:
            raise ValueError("invalid Collada matrix")
        matrices.append(matrix)
    if not matrices:
        matrices = [[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]]
    points = []
    # Taking the union of every scene matrix is conservative if one mesh has
    # several instances; a larger box can only reject additional spawns.
    for m in matrices:
        for v in positions:
            points.append(tuple((sum(m[4 * axis + col] * v[col] for col in range(3)) +
                                 m[4 * axis + 3]) * factor * scale[axis]
                                for axis in range(3)))
    return tuple((min(p[axis] for p in points), max(p[axis] for p in points))
                 for axis in range(3))


def wall_triangles(mesh_file, origin, scale):
    root = ET.parse(mesh_file).getroot()
    unit = root.find(".//c:unit", NS)
    factor = float(unit.attrib.get("meter", "1")) if unit is not None else 1.0
    arr = next((a for a in root.findall(".//c:library_geometries//c:float_array", NS)
                if "POSITION" in a.attrib.get("id", "")), None)
    if arr is None:
        raise ValueError("wall mesh positions unavailable")
    numbers = [float(x) for x in (arr.text or "").split()]
    positions = [numbers[i:i + 3] for i in range(0, len(numbers), 3)]
    matrices = []
    for mat in root.findall(".//c:library_visual_scenes//c:matrix", NS):
        matrices.append([float(x) for x in (mat.text or "").split()])
    if not matrices:
        raise ValueError("wall scene transform unavailable")
    triangles = []
    c, s = math.cos(origin[5]), math.sin(origin[5])
    for mesh in root.findall(".//c:library_geometries//c:mesh", NS):
        for tri in mesh.findall("c:triangles", NS):
            inputs = tri.findall("c:input", NS)
            stride = max(int(x.attrib["offset"]) for x in inputs) + 1
            vertex_offset = next(int(x.attrib["offset"]) for x in inputs
                                 if x.attrib["semantic"] == "VERTEX")
            indices = [int(x) for x in (tri.findtext("c:p", default="", namespaces=NS)).split()]
            vertex_ids = [indices[i + vertex_offset] for i in range(0, len(indices), stride)]
            if len(vertex_ids) != int(tri.attrib["count"]) * 3:
                raise ValueError("wall triangle index count mismatch")
            for mat in matrices:
                def transform(v):
                    xyz = [(sum(mat[4 * axis + j] * v[j] for j in range(3)) +
                            mat[4 * axis + 3]) * factor * scale[axis]
                           for axis in range(3)]
                    return (origin[0] + c * xyz[0] - s * xyz[1],
                            origin[1] + s * xyz[0] + c * xyz[1], origin[2] + xyz[2])
                vertices = [transform(v) for v in positions]
                triangles += [[vertices[k] for k in vertex_ids[i:i + 3]]
                              for i in range(0, len(vertex_ids), 3)]
    if not triangles:
        raise ValueError("wall collision triangles unavailable")
    return triangles


def point_segment_distance(x, y, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    d2 = dx * dx + dy * dy
    t = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / d2)) if d2 else 0
    return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


def triangle_xy_distance(x, y, triangle):
    a, b, c = triangle
    edge_distance = min(point_segment_distance(x, y, a, b),
                        point_segment_distance(x, y, b, c),
                        point_segment_distance(x, y, c, a))
    if abs((b[0] - a[0]) * (c[1] - a[1]) -
           (b[1] - a[1]) * (c[0] - a[0])) < 1e-10:
        return edge_distance
    cross = lambda p, q: (p[0] - x) * (q[1] - y) - (p[1] - y) * (q[0] - x)
    signs = [cross(a, b), cross(b, c), cross(c, a)]
    if min(signs) >= 0 or max(signs) <= 0:
        return 0.0
    return edge_distance


def collision_boxes(world_file):
    world_dir = world_file.parent
    world = ET.parse(world_file).getroot().find("world")
    if world is None:
        raise ValueError("missing world")
    boxes = []
    for model in world.findall("model"):
        inc = model.find("include")
        if inc is None:
            raise ValueError("direct model needs separate validation")
        uri = inc.findtext("uri", "")
        if not uri.startswith("model://"):
            raise ValueError("unknown model URI: " + uri)
        name = model.get("name") or uri[8:]
        model_dir = world_dir / "models" / uri[8:]
        sdf = ET.parse(model_dir / "model.sdf").getroot().find("model")
        if sdf is None:
            raise ValueError("missing model SDF")
        origin = pose(model.findtext("pose") or inc.findtext("pose"))
        for link in sdf.findall("link"):
            if link.find("pose") is not None:
                raise ValueError("link pose needs separate validation: " + name)
            for collision in link.findall("collision"):
                if collision.find("pose") is not None:
                    raise ValueError("collision pose needs separate validation: " + name)
                geometry = collision.find("geometry")
                if geometry is None or geometry.find("mesh") is None:
                    raise ValueError("non-mesh collision needs separate validation: " + name)
                mesh = geometry.find("mesh")
                mesh_uri = mesh.findtext("uri", "")
                if not mesh_uri.startswith("model://"):
                    raise ValueError("unknown mesh URI: " + mesh_uri)
                scale = [float(x) for x in (mesh.findtext("scale") or "1 1 1").split()]
                if len(scale) != 3 or any(x <= 0 for x in scale):
                    raise ValueError("invalid mesh scale")
                mesh_file = world_dir / "models" / mesh_uri[8:]
                bounds = mesh_box(mesh_file, scale)
                if name.startswith("RetailShopWall"):
                    if abs(origin[3]) > 1e-4 or abs(origin[4]) > 1e-4:
                        raise ValueError("tilted wall needs separate validation")
                    boxes.append((name, origin, None, wall_triangles(mesh_file, origin, scale)))
                    continue
                box_origin = origin
                if abs(origin[3]) > 1e-4 or abs(origin[4]) > 1e-4:
                    roll, pitch, yaw = origin[3:]
                    cr, sr = math.cos(roll), math.sin(roll)
                    cp, sp = math.cos(pitch), math.sin(pitch)
                    cy, sy = math.cos(yaw), math.sin(yaw)
                    points = []
                    for xx in bounds[0]:
                        for yy in bounds[1]:
                            for zz in bounds[2]:
                                ry, rz = cr * yy - sr * zz, sr * yy + cr * zz
                                rx, rz = cp * xx + sp * rz, -sp * xx + cp * rz
                                points.append((origin[0] + cy * rx - sy * ry,
                                               origin[1] + sy * rx + cy * ry,
                                               origin[2] + rz))
                    bounds = tuple((min(p[i] for p in points), max(p[i] for p in points))
                                   for i in range(3))
                    box_origin = [0, 0, 0, 0, 0, 0]
                boxes.append((name, box_origin, bounds, None))
    return boxes


def clearance(x, y, boxes):
    rows = []
    for name, origin, bounds, triangles in boxes:
        if triangles is not None:
            distances = [triangle_xy_distance(x, y, tri) for tri in triangles
                         if max(p[2] for p in tri) >= 0.08 and
                         min(p[2] for p in tri) <= 0.55]
            if distances:
                rows.append((min(distances), name))
            continue
        # A model entirely below the wheel contact plane or above the robot
        # body cannot collide with its horizontal footprint.
        if origin[2] + bounds[2][1] < 0.08 or origin[2] + bounds[2][0] > 0.55:
            continue
        dx = x - origin[0]
        dy = y - origin[1]
        c, s = math.cos(origin[5]), math.sin(origin[5])
        local_x = c * dx + s * dy
        local_y = -s * dx + c * dy
        gap_x = max(bounds[0][0] - local_x, 0, local_x - bounds[0][1])
        gap_y = max(bounds[1][0] - local_y, 0, local_y - bounds[1][1])
        rows.append((math.hypot(gap_x, gap_y), name))
    return sorted(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("world", type=pathlib.Path)
    parser.add_argument("starts", type=pathlib.Path)
    args = parser.parse_args()
    starts = json.loads(args.starts.read_text())
    boxes = collision_boxes(args.world)
    result = {"schema": "tag_ch2_bookstore_collision_clearance_v1",
              "world": str(args.world), "collision_boxes": len(boxes), "starts": {}}
    for name, entry in starts["starts"].items():
        nearest = clearance(entry["world_x_m"], entry["world_y_m"], boxes)
        result["starts"][name] = {"nearest_collision_box_distance_m": nearest[0][0],
                                  "nearest_model": nearest[0][1],
                                  "top_three": nearest[:3],
                                  "required_center_clearance_m": 0.35,
                                  "pass": nearest[0][0] >= 0.35}
    print(json.dumps(result, indent=2))
    if not all(row["pass"] for row in result["starts"].values()):
        raise SystemExit("BOOKSTORE_SPAWN_CLEARANCE_NOT_VERIFIED")


if __name__ == "__main__":
    main()
