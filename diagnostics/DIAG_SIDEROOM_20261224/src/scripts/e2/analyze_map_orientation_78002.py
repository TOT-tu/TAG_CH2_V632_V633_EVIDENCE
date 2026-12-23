#!/usr/bin/env python3
"""Read-only 76002/S0 to 78002/S1 occupancy-map registration audit.

The S0 map is a *map* reference, not a measured world->map transform. No TF or
Gazebo state is invented. Occupied cell centres are registered without using
the configured start yaw as a fitting target.
"""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path
import xml.etree.ElementTree as ET

import cv2
import numpy as np
from scipy.spatial import cKDTree

S0_SHA = 'd54a2ec8083acfd6e0add91694e423b450fa7ecb7658f2088aba8c5100522b11'
S1_SHA = '95dccc331a4f0a9343b09e0a296f7d93ee517e9f7de8703ff87b5a1c50ab9a1a'
WORLD_SHA = 'ff40af6491f64be438fbf6d40298d981ef7a5f5ffb7f4489aeee00d885121498'
WALL_MESH_SHA = '7bab2fa9128fbe430f026348dd3e39be059ca33bcb5494b1c496b01a7a3298f4'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_map(path, expected_sha=None):
    digest = sha(path)
    if expected_sha and digest != expected_sha:
        raise ValueError(f'map SHA mismatch: {path}')
    g = json.loads(path.read_text())
    if (g['frame_id'] != 'map' or not all(math.isfinite(g[k]) for k in
            ('resolution', 'origin_x', 'origin_y', 'origin_qx', 'origin_qy',
             'origin_qz', 'origin_qw')) or g['origin_qx'] != 0 or g['origin_qy'] != 0 or
            g['origin_qz'] != 0 or g['origin_qw'] != 1 or g['resolution'] <= 0 or
            g['width'] <= 0 or g['height'] <= 0 or
            len(g['data']) != g['width'] * g['height'] or
            any(v < -1 or v > 100 for v in g['data'])):
        raise ValueError(f'invalid map geometry: {path}')
    raster = np.asarray(g['data'], dtype=np.int16).reshape(g['height'], g['width'])
    y, x = np.nonzero(raster >= 50)
    if len(x) < 100:
        raise ValueError(f'insufficient occupied geometry: {path}')
    points = np.column_stack((g['origin_x'] + (x + .5) * g['resolution'],
                              g['origin_y'] + (y + .5) * g['resolution']))
    return g, raster, points, digest


def rotation(theta):
    return np.array([[math.cos(theta), -math.sin(theta)],
                     [math.sin(theta), math.cos(theta)]])


def fit(source, reference, theta, offset, iterations=30, gate=.25):
    """Trimmed point-to-point ICP; initial theta comes from a global search."""
    tree = cKDTree(reference)
    for _ in range(iterations):
        transformed = source @ rotation(theta).T + offset
        distance, indices = tree.query(transformed)
        keep = distance < gate
        if int(keep.sum()) < 100:
            raise ValueError('insufficient geometric overlap')
        a, b = source[keep], reference[indices[keep]]
        ac, bc = a.mean(axis=0), b.mean(axis=0)
        u, _, vt = np.linalg.svd((a - ac).T @ (b - bc))
        r = vt.T @ u.T
        if np.linalg.det(r) < 0:
            vt[-1, :] *= -1
            r = vt.T @ u.T
        next_theta = math.atan2(r[1, 0], r[0, 0])
        next_offset = bc - r @ ac
        if abs(next_theta - theta) < 1e-8 and np.linalg.norm(next_offset - offset) < 1e-7:
            theta, offset = next_theta, next_offset
            break
        theta, offset = next_theta, next_offset
    transformed = source @ rotation(theta).T + offset
    distance, indices = tree.query(transformed)
    reverse = cKDTree(transformed).query(reference)[0]
    quadrants = {}
    centre = reference.mean(axis=0)
    for name, mask in (
            ('SW', (transformed[:, 0] < centre[0]) & (transformed[:, 1] < centre[1])),
            ('NW', (transformed[:, 0] < centre[0]) & (transformed[:, 1] >= centre[1])),
            ('SE', (transformed[:, 0] >= centre[0]) & (transformed[:, 1] < centre[1])),
            ('NE', (transformed[:, 0] >= centre[0]) & (transformed[:, 1] >= centre[1]))):
        quadrants[name] = {'points': int(mask.sum()),
                           'median_m': float(np.median(distance[mask])) if mask.any() else None,
                           'p95_m': float(np.percentile(distance[mask], 95)) if mask.any() else None}
    return {'theta_deg': math.degrees(theta), 'translation_m': offset.tolist(),
            'source_occupied_cells': len(source), 'reference_occupied_cells': len(reference),
            'matched_source_cells_under_0_10m': int((distance < .1).sum()),
            'unique_reference_matches_under_0_10m': int(len(np.unique(indices[distance < .1]))),
            'forward_median_m': float(np.median(distance)),
            'forward_p95_m': float(np.percentile(distance, 95)),
            'forward_max_m': float(distance.max()),
            'reverse_median_m': float(np.median(reverse)),
            'reverse_p95_m': float(np.percentile(reverse, 95)),
            'quadrants': quadrants}


def coarse_start(source, reference):
    """Whole-circle five-degree search, independent of any configured yaw."""
    tree = cKDTree(reference)
    c0, c1 = reference.mean(axis=0), source.mean(axis=0)
    scores = []
    for deg in range(-180, 180, 5):
        theta = math.radians(deg)
        offset = c0 - rotation(theta) @ c1
        d = tree.query(source @ rotation(theta).T + offset)[0]
        scores.append((float(np.median(d) + np.mean(np.minimum(d, .3))), deg))
    scores.sort()
    theta = math.radians(scores[0][1])
    return theta, c0 - rotation(theta) @ c1, scores[:5]


def hough_axis(raster):
    lines = cv2.HoughLinesP((raster >= 50).astype(np.uint8) * 255,
                            1, np.pi / 720, threshold=20, minLineLength=12,
                            maxLineGap=5)
    if lines is None:
        return {'line_count': 0, 'axis_angle_deg_mod_90': None}
    values = []
    for x0, y0, x1, y1 in lines[:, 0, :]:
        dx, dy = int(x1 - x0), int(y1 - y0)
        values.append((math.atan2(dy, dx), math.hypot(dx, dy)))
    z = sum(length * complex(math.cos(4 * angle), math.sin(4 * angle))
            for angle, length in values)
    return {'line_count': len(values), 'axis_angle_deg_mod_90': math.degrees(math.atan2(z.imag, z.real) / 4),
            'total_line_length_cells': sum(length for _, length in values)}


def world_wall_points(world, mesh_path):
    """Sample bottom collision edges, not RViz image pixels or S0 map truth."""
    if sha(mesh_path) != WALL_MESH_SHA:
        raise ValueError('Bookstore wall collision mesh SHA mismatch')
    scene = ET.parse(world).getroot()
    model = next((x for x in scene.findall('.//world/model')
                  if x.attrib.get('name') == 'RetailShopWall_01_001'), None)
    if model is None or [float(v) for v in model.findtext('pose').split()][0:2] != [0, 0] or abs(
            float(model.findtext('pose').split()[5])) > 1e-10:
        raise ValueError('world wall model XY/yaw not frozen')
    ns = {'c': 'http://www.collada.org/2005/11/COLLADASchema'}
    mesh = ET.parse(mesh_path).getroot()
    unit = mesh.find('.//c:unit', ns)
    if mesh.findtext('.//c:up_axis', namespaces=ns) != 'Z_UP' or float(unit.attrib['meter']) != .01:
        raise ValueError('wall mesh axis or unit mismatch')
    source = mesh.find('.//c:source[@id="aws_RetailShopWall_01_collision-POSITION"]/c:float_array', ns)
    vertices = np.fromstring(source.text, sep=' ').reshape(-1, 3) * .01
    triangles = np.fromstring(mesh.find('.//c:triangles/c:p', ns).text,
                              sep=' ', dtype=int).reshape(-1, 3, 4)[:, :, 0]
    edges = set(tuple(sorted((int(tri[i]), int(tri[(i + 1) % 3]))))
                for tri in triangles for i in range(3))
    bottom = sorted(edge for edge in edges if
                    max(vertices[list(edge), 2]) < .1 and
                    np.linalg.norm(vertices[edge[0], :2] - vertices[edge[1], :2]) > .02)
    if len(bottom) < 10:
        raise ValueError('wall collision bottom edges missing')
    samples = []
    for i, j in bottom:
        first, last = vertices[i, :2], vertices[j, :2]
        count = max(2, math.ceil(np.linalg.norm(last - first) / .05))
        samples.append(first + np.linspace(0, 1, count)[:, None] * (last - first))
    return np.vstack(samples), len(bottom)


def write_overlay(path, p0, p1, registered):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    q = p1 @ rotation(math.radians(registered['theta_deg'])).T + registered['translation_m']
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.8), sharex=True, sharey=True)
    for axis in axes:
        axis.set_aspect('equal')
        axis.grid(alpha=.15)
    axes[0].scatter(p0[:, 0], p0[:, 1], s=.45, color='black')
    axes[0].set_title('76002 S0 map')
    axes[1].scatter(p1[:, 0], p1[:, 1], s=.45, color='navy')
    axes[1].set_title('78002 S1 map (original)')
    axes[2].scatter(p0[:, 0], p0[:, 1], s=.6, color='black', alpha=.4, label='S0')
    axes[2].scatter(q[:, 0], q[:, 1], s=.45, color='red', alpha=.4, label='S1 aligned')
    axes[2].set_title('S1 rigidly aligned to S0')
    axes[2].legend(loc='lower left')
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def main(args):
    s0, r0, p0, d0 = load_map(args.s0, S0_SHA)
    s1, r1, p1, d1 = load_map(args.s1, S1_SHA)
    if sha(args.world) != WORLD_SHA:
        raise ValueError('Bookstore world SHA mismatch')
    wall_points, wall_edges = world_wall_points(args.world, args.wall_mesh)
    wall_to_maps = {}
    for label, points in [('S0', p0), ('S1', p1)]:
        initial_angle, initial_offset, candidates = coarse_start(wall_points, points)
        wall_to_maps[label] = {'evidence_grade': 'STATIC_COLLISION_MESH_DIAGNOSTIC',
                               'coarse_search_top5': [
                                   {'score_m': score, 'angle_deg': deg} for score, deg in candidates],
                               'registration': fit(wall_points, points, initial_angle,
                                                   initial_offset, gate=.5)}
    theta, offset, coarse = coarse_start(p1, p0)
    registered = fit(p1, p0, theta, offset)
    config = json.loads(args.starts.read_text())['starts']
    a, b = config['S0'], config['S1']
    spawn_manifest = json.loads(args.spawn_manifest.read_text())
    if spawn_manifest['start_name'] != 'S1' or spawn_manifest['start'] != b:
        raise ValueError('S1 spawn manifest identity mismatch')
    if spawn_manifest['configuration_sha256'] != sha(args.starts):
        raise ValueError('spawn configuration SHA mismatch')
    spawn_evidence = {}
    for label, log, expected in [('S0', args.s0_log, a), ('S1', args.s1_log, b)]:
        content = log.read_text()
        hit = re.search(r'spawn_robot\.launch\.py started .*?world=bookstore, x=([^,]+), y=([^,]+), z=([^,]+), yaw=([^)]*)\)', content)
        if hit is None or 'Entity creation successful.' not in content:
            raise ValueError(f'{label} spawn command or creation response missing')
        actual = list(map(float, hit.groups()))
        wanted = [expected[k] for k in ('world_x_m', 'world_y_m', 'world_z_m', 'world_yaw_rad')]
        if any(abs(x - y) > 1e-10 for x, y in zip(actual, wanted)):
            raise ValueError(f'{label} spawn arguments mismatch')
        spawn_evidence[label] = {'log_path': str(log), 'log_sha256': sha(log),
                                 'command_pose_xyzyaw': actual,
                                 'create_response': 'ENTITY_CREATION_SUCCESSFUL',
                                 'gazebo_model_pose_readback': 'NOT_RECORDED'}
    readiness = json.loads(args.readiness.read_text())
    if readiness['status'] != 'PASS':
        raise ValueError('78002 stable readiness not PASS')
    rviz = args.rviz.read_text()
    match = re.search(r'^\s*Fixed Frame:\s*(\S+)\s*$', rviz, re.MULTILINE)
    if not match:
        raise ValueError('RViz Fixed Frame missing')
    start_theta = b['world_yaw_rad'] - a['world_yaw_rad']
    start_offset = rotation(-a['world_yaw_rad']) @ np.array([
        b['world_x_m'] - a['world_x_m'], b['world_y_m'] - a['world_y_m']])
    registered['delta_from_start_prediction_deg'] = registered['theta_deg'] - math.degrees(start_theta)
    registered['translation_delta_from_start_prediction_m'] = (
        np.array(registered['translation_m']) - start_offset).tolist()
    series = []
    for path in args.series:
        g, raster, points, digest = load_map(path)
        local = fit(points, p0, math.radians(registered['theta_deg']),
                    np.asarray(registered['translation_m']))
        series.append({'path': str(path), 'sha256': digest, 'stamp_ns': g['stamp_ns'],
                       'known_cells': int((raster >= 0).sum()),
                       'occupied_cells': len(points), 'registration': local,
                       'hough': hough_axis(raster)})
    result = {'schema': 'tag_ch2_78002_orientation_audit_v1',
              'reference_grade': 'ORIGINAL_76002_S0_MAP_NOT_WORLD_GROUND_TRUTH',
              'world_to_map_tf_status': 'NOT_RECORDED',
              'actual_gazebo_pose_sample_status': 'NOT_RECORDED',
              'spawn_evidence': spawn_evidence,
              'spawn_override_manifest_sha256': sha(args.spawn_manifest),
              'readiness_transform_availability': readiness['transforms'],
              'readiness_numeric_tf_values': 'NOT_RECORDED',
              'rviz_fixed_frame': match.group(1),
              'rviz_config_sha256': sha(args.rviz),
              's0_map': {'path': str(args.s0), 'sha256': d0, 'stamp_ns': s0['stamp_ns'],
                         'known_cells': int((r0 >= 0).sum()), 'hough': hough_axis(r0)},
              's1_map': {'path': str(args.s1), 'sha256': d1, 'stamp_ns': s1['stamp_ns'],
                         'known_cells': int((r1 >= 0).sum()), 'hough': hough_axis(r1)},
              'world_model_sha256': WORLD_SHA,
              'wall_collision_mesh': {'path': str(args.wall_mesh), 'sha256': WALL_MESH_SHA,
                                      'deployed_mesh_sha_status': 'NOT_RECORDED',
                                      'bottom_edges': wall_edges, 'sampled_points': len(wall_points)},
              'world_wall_mesh_to_map_diagnostic': wall_to_maps,
              'coarse_search_top5': [{'score_m': score, 'angle_deg': deg} for score, deg in coarse],
              'map_s1_to_s0_registration': registered,
              'start_pose_prediction_s1_to_s0': {
                  'theta_deg': math.degrees(start_theta), 'translation_m': start_offset.tolist()},
              's1_time_series': series,
              'interpretation_limit': 'rigid map-to-map agreement does not measure absolute world->map TF or prove absence of all local SLAM errors'}
    stable = max(z['registration']['theta_deg'] for z in series) - min(
        z['registration']['theta_deg'] for z in series) < .5
    matched = registered['matched_source_cells_under_0_10m'] / len(p1) > .95
    distributed = all(z['points'] > 500 and z['p95_m'] < .1
                      for z in registered['quadrants'].values())
    consistent = (stable and matched and distributed and
                  abs(registered['delta_from_start_prediction_deg']) < 1 and
                  registered['forward_p95_m'] < .1 and match.group(1) == 'map' and
                  all(readiness['transforms'].get(k) for k in
                      ('map_to_base', 'map_to_odom', 'odom_to_base')))
    result['orientation_conclusion'] = ('MAP_ORIENTATION_CONSISTENT_WITH_START_POSE'
                                        if consistent else 'MAP_ORIENTATION_EVIDENCE_INSUFFICIENT')
    result['obvious_nonrigid_deformation_observed'] = False if consistent else 'NOT_VERIFIED'
    if args.overlay:
        write_overlay(args.overlay, p0, p1, registered)
        result['overlay_sha256'] = sha(args.overlay)
    args.output.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--s0', type=Path, required=True)
    parser.add_argument('--s1', type=Path, required=True)
    parser.add_argument('--world', type=Path, required=True)
    parser.add_argument('--wall-mesh', type=Path, required=True)
    parser.add_argument('--starts', type=Path, required=True)
    parser.add_argument('--s0-log', type=Path, required=True)
    parser.add_argument('--s1-log', type=Path, required=True)
    parser.add_argument('--spawn-manifest', type=Path, required=True)
    parser.add_argument('--readiness', type=Path, required=True)
    parser.add_argument('--rviz', type=Path, required=True)
    parser.add_argument('--series', type=Path, nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--overlay', type=Path)
    main(parser.parse_args())
