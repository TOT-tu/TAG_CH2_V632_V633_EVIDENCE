"""Per-episode landmark check in metres. The start transform is never fitted to the map."""
import hashlib
from pathlib import Path
import math
from itertools import combinations

import cv2
import numpy as np
from scipy.ndimage import binary_dilation, binary_propagation
from scipy.spatial import cKDTree

from scripts.e2.scene_start_audit import FROZEN, NAV, ROOT, WORLD_ROOT, generate_scene_rois

# V6.34 calibration protocol: fixed world features, not chosen from each run.
RADIUS = 0.40
MAX_P95 = 0.15  # three 5 cm cells in each direction
MIN_AREA = 4.0  # m² for the largest triangle of accepted landmark centres


def world_features(scene, report):
    spec = FROZEN[scene]
    rasters = generate_scene_rois(scene, WORLD_ROOT / spec['world_file'],
                                  ROOT / spec['start_file'], ROOT / spec['roi_file'], NAV)
    mask, occupied, *_ = next(iter(rasters.values()))
    # ROI is eroded by robot clearance. Restore the accessible wall surface.
    interior = binary_propagation(mask, mask=occupied == 0)
    boundary = binary_dilation(interior) & occupied.astype(bool)
    corners = cv2.goodFeaturesToTrack(interior.astype('uint8'), 12, .04, 40, blockSize=5)
    if corners is None or not boundary.any():
        raise ValueError('WORLD_FEATURES_MISSING')
    def world(cells):
        return (cells + .5) * report['resolution'] + report['origin']
    return world(np.argwhere(boundary)[:, ::-1]), world(corners[:, 0, :].astype(float))


def compare(surface, centers, observed):
    reference = cKDTree(surface)
    measured = cKDTree(observed)
    windows, accepted = [], []
    for i, center in enumerate(centers):
        x = surface[reference.query_ball_point(center, RADIUS)]
        y = observed[measured.query_ball_point(center, RADIUS)]
        row = dict(index=i, center_m=center.tolist(), reference=len(x), observed=len(y),
                   accepted=False)
        windows.append(row)
        if min(len(x), len(y)) < 5:
            continue
        a = float(np.percentile(measured.query(x)[0], 95))
        b = float(np.percentile(reference.query(y)[0], 95))
        row.update(world_to_map_p95_m=a, map_to_world_p95_m=b)
        if max(a, b) <= MAX_P95:
            row['accepted'] = True
            accepted.append(center)
    area = max((abs(float(np.linalg.det([b-a, c-a]))) / 2
                for a,b,c in combinations(accepted, 3)), default=0.)
    median = float(np.median(reference.query(observed)[0])) if len(observed) else None
    passed = len(accepted) >= 4 and area >= MIN_AREA and median is not None and median <= MAX_P95
    return dict(status='PASS' if passed else 'NOT_VERIFIED', windows=windows,
                accepted=len(accepted), max_triangle_area_m2=area,
                median_occupied_to_wall_m=median, max_p95_m=MAX_P95, min_area_m2=MIN_AREA)


def assess(scene, report, grid, meta, transform):
    from scripts.e2.tag_ch2_simple_map_coverage_evaluator import map_origin
    angle, origin = map_origin(meta)
    theta, tx, ty = transform
    def rotation(a):
        c,s = math.cos(a),math.sin(a)
        return np.array([[c,-s],[s,c]])
    occupied = (np.argwhere(grid >= 65)[:, ::-1] + .5) * meta['resolution_m']
    measured = (occupied @ rotation(angle).T + origin - [tx, ty]) @ rotation(theta)
    return compare(*world_features(scene, report), measured)


def verify_episode(episode, scene, manifest, tf, gazebo, transform, snapshots):
    import json
    from scripts.e2.formal_slot import verify_binding
    from scripts.e2.formal_seed import check_launch
    from scripts.e2.scene_start_audit import calibrate
    from scripts.e2.tag_ch2_simple_map_coverage_evaluator import load_snapshot
    req = json.loads((episode/'episode_request.json').read_bytes())
    slot = req['formal_slot']
    row = verify_binding(slot, json.loads((episode/'identity_manifest.json').read_bytes()))
    if (req.get('engineering_pilot') is not False or req.get('execution_class') != 'NORMAL'
            or req.get('formal_episode_admission') != 'UNDECIDED'
            or req.get('status') != 'AUTHORIZED_FOR_RUN' or req.get('coverage_threshold_pct') != 80
            or episode.parent.resolve() != Path(row['evidence_path']) or episode.name != 'episode'):
        raise ValueError('FORMAL_REQUEST_MISMATCH')
    if manifest["source_identity"]["episode_request_sha256"] != hashlib.sha256((episode/"episode_request.json").read_bytes()).hexdigest():
        raise ValueError("FORMAL_REQUEST_DIGEST_MISMATCH")
    seed = check_launch(slot, episode)
    expected = row['start_pose_world']
    yaw = gazebo['yaw_rad'] - expected[3]
    if not (math.dist(gazebo['position_xyz'], expected[:3]) <= .15
            and abs(math.atan2(math.sin(yaw), math.cos(yaw))) <= .20
            and gazebo['entity_name'] == 'mogi_bot' and gazebo['frame'] == 'world'):
        raise ValueError('FORMAL_POSE_MISMATCH')
    anchor = tf['samples']['exploration_start']
    if (tf['run_id'] != row['episode_id'] or anchor['map_to_odom']['parent'] != 'map'
            or anchor['odom_to_base']['child'] not in ('base_footprint','base_link')
            or manifest['status'] != 'PASS' or manifest['errors'] or manifest['missing_snapshots']
            or len({s['name'] for s in snapshots}) != len(snapshots)):
        raise ValueError('FORMAL_MAP_BINDING_FAILED')
    report,_ = calibrate(scene)
    if report['cells'] != {'bookstore':39522, 'corridor':28527}[scene]:
        raise ValueError('FORMAL_MASK_MISMATCH')
    end = None
    for entry in manifest['files']:
        name = entry['name']
        meta, grid, raw, compressed = load_snapshot(episode/'metrics/full_map_artifacts', entry)
        if (meta['data_sha256'] != raw or meta['compressed_sha256'] != compressed
                or meta['source_identity'] != manifest['source_identity']
                or meta['run_id'] != row['episode_id'] or meta['frame_id'] != 'map'
                or meta['reason'] != name or meta['stamp_ns'] != entry['stamp_ns']
                or entry['status'] != 'VALID' or meta['status'] != 'VALID'):
            raise ValueError('FORMAL_FRAME_MISMATCH')
        if name == 'exploration_end':
            end = assess(scene, report, grid, meta, transform)
    if not end:
        raise ValueError('FORMAL_END_FRAME_MISSING')
    return end, seed
