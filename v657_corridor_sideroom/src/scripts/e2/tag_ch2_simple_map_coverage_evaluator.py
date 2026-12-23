#!/usr/bin/env python3
"""Compute simple raw-map and fixed indoor-ROI metrics from Collector artifacts."""
import argparse
import gzip
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[2]))
from scripts.e2.evaluate_ch2_calibration_map import start_transform
from scripts.e2.formal_episode_artifacts import restore_map


def map_origin(meta):
    q = np.asarray(meta['origin_orientation_xyzw'], dtype=float)
    norm = float(np.linalg.norm(q))
    if not np.isfinite(norm) or abs(norm - 1.0) > 1e-6 or abs(q[0]) > 1e-6 or abs(q[1]) > 1e-6:
        raise ValueError('MAP_ORIGIN_QUATERNION_INVALID_OR_NONPLANAR')
    angle = math.atan2(2 * q[3] * q[2], 1 - 2 * q[2] * q[2])
    return angle, np.asarray(meta['origin_position_xyz'][:2], dtype=float)


def load_snapshot(root, entry):
    meta = json.loads((root / entry['metadata']).read_text())
    compressed = (root / entry['data']).read_bytes()
    raw = gzip.decompress(compressed)
    grid = np.asarray(restore_map(meta, raw), dtype=np.int8).reshape(meta['height'], meta['width'])
    return meta, grid, hashlib.sha256(raw).hexdigest(), hashlib.sha256(compressed).hexdigest()


def roi_points(roi):
    polygon = np.asarray(roi['polygon_vertices_world_xy_m'], dtype=float)
    origin = np.asarray(roi['reference_raster_origin_world_xy_m'], dtype=float)
    res = float(roi['reference_raster_resolution_m'])
    height, width = roi['reference_raster_height'], roi['reference_raster_width']
    mask = np.zeros((height, width), dtype=np.uint8)
    import cv2
    px = np.rint((polygon - origin) / res).astype(np.int32)
    cv2.fillPoly(mask, [px], 1)
    y, x = np.nonzero(mask)
    return origin + np.column_stack((x + .5, y + .5)) * res


def classify_grid(grid):
    free = int(((grid >= 0) & (grid < 50)).sum())
    occupied = int((grid >= 50).sum())
    unknown = int((grid == -1).sum())
    total = free + occupied + unknown
    if total != grid.size:
        raise ValueError('RAW_MAP_STATUS_PARTITION_INVALID')
    return {'raw_map_free_area_m2': free, 'raw_map_occupied_area_m2': occupied,
            'raw_map_unknown_area_m2': unknown, 'raw_map_known_area_m2': free + occupied,
            'raw_map_total_cells': int(grid.size)}


def evaluate_snapshot(meta, grid, roi, points, transform):
    metrics = classify_grid(grid)
    resolution = float(meta['resolution_m'])
    roi_resolution = float(roi['reference_raster_resolution_m'])
    for key in ('raw_map_free_area_m2', 'raw_map_occupied_area_m2', 'raw_map_unknown_area_m2', 'raw_map_known_area_m2'):
        metrics[key] *= resolution ** 2
    angle, origin = map_origin(meta)
    theta, tx, ty = transform
    c, s = math.cos(theta), math.sin(theta)
    mapped = np.column_stack((c * points[:, 0] - s * points[:, 1] + tx,
                              s * points[:, 0] + c * points[:, 1] + ty))
    delta = mapped - origin
    ca, sa = math.cos(-angle), math.sin(-angle)
    local = np.column_stack((ca * delta[:, 0] - sa * delta[:, 1], sa * delta[:, 0] + ca * delta[:, 1]))
    gx = np.floor(local[:, 0] / resolution).astype(int)
    gy = np.floor(local[:, 1] / resolution).astype(int)
    inside = (gx >= 0) & (gy >= 0) & (gx < grid.shape[1]) & (gy < grid.shape[0])
    values = np.full(len(points), -2, dtype=np.int16)
    values[inside] = grid[gy[inside], gx[inside]]
    known_free = (values >= 0) & (values < 50)
    known_occupied = values >= 50
    unknown = values == -1
    outside = values == -2
    total = int(known_free.sum() + known_occupied.sum() + unknown.sum() + outside.sum())
    if total != len(points):
        raise ValueError('ROI_STATUS_PARTITION_INVALID')
    roi_cells = len(points)
    metrics.update({
        'indoor_roi_area_m2': roi_cells * roi_resolution ** 2,
        'indoor_known_area_m2': int((known_free | known_occupied).sum()) * roi_resolution ** 2,
        'indoor_free_area_m2': int(known_free.sum()) * roi_resolution ** 2,
        'indoor_occupied_area_m2': int(known_occupied.sum()) * roi_resolution ** 2,
        'indoor_unknown_area_m2': int(unknown.sum()) * roi_resolution ** 2,
        'indoor_outside_map_area_m2': int(outside.sum()) * roi_resolution ** 2,
        'indoor_map_coverage_percent': 100.0 * int((known_free | known_occupied).sum()) / roi_cells,
        'roi_cells': roi_cells,
        'roi_known_free_cells': int(known_free.sum()),
        'roi_known_occupied_cells': int(known_occupied.sum()),
        'roi_unknown_cells': int(unknown.sum()),
        'roi_outside_map_cells': int(outside.sum()),
        'status_partition_total': total,
    })
    return metrics


def engineering_reference(episode, scene, start, manifest, gazebo):
    from scripts.e2.finalize_episode_metrics import validate_episode_identity_for_metrics
    from scripts.e2.multistart_contract import resolve_scene_start
    from scripts.e2.scene_start_audit import ROOT, calibrate

    binding = resolve_scene_start(ROOT, scene, start)
    request = json.loads((episode / "episode_request.json").read_text())
    if (validate_episode_identity_for_metrics(episode, request)["status"] != "PASS"
            or (request.get("engineering_pilot") is not True and not request.get("formal_slot"))
            or not gazebo or not manifest.get("run_id")
            or any(record.get("episode_id") != manifest["run_id"]
                   for record in (request, gazebo))
            or any(record.get(k) != binding[k] for record in (request, gazebo)
                   for k in ("scene_id", "start_name", "start_alias"))
            or any(gazebo.get(k) != binding[k]
                   for k in ("world_sha256", "start_pose_sha256", "start_config_sha256"))):
        raise ValueError("ENGINEERING_ROI_BINDING_MISMATCH")
    report, points = calibrate(scene)
    return dict(reference_raster_resolution_m=report["resolution"],
                roi_definition_sha256=report["roi_definition_sha256"],
                qualification_status="STATIC_ENGINEERING_ONLY",
                mask_sha256=report["mask_sha256"]), points


def evaluate_episode(episode_root, roi_path=None, *, scene=None, start=None):
    root = Path(episode_root) / 'metrics/full_map_artifacts'
    if (scene is None) != (start is None) or (scene is None) == (roi_path is None):
        raise ValueError("EXACTLY_ONE_ROI_SOURCE_REQUIRED")
    manifest = json.loads((root / 'artifact_manifest.json').read_text())
    pose_path = Path(episode_root) / 'gazebo_initial_entity_pose.json'
    pose_error = None
    try:
        gazebo = json.loads(pose_path.read_text())
    except (OSError, ValueError) as exc:
        gazebo = None
        pose_error = 'GAZEBO_INITIAL_POSE_NOT_VERIFIED: ' + str(exc)
    tf = json.loads((root / manifest['tf_file']).read_text())
    transform_error = None
    try:
        if gazebo is None:
            raise ValueError(pose_error)
        if gazebo.get('status') != 'PASS':
            raise ValueError('GAZEBO_INITIAL_POSE_STATUS_NOT_PASS')
        transform, translation, transform_detail = start_transform(gazebo, tf)
        transform_tuple = (float(transform_detail['world_to_map_yaw_rad']), *translation.tolist())
    except (KeyError, TypeError, ValueError, OSError) as exc:
        transform_tuple = None
        transform_detail = {'status': 'NOT_VERIFIED', 'reason': str(exc)}
    if scene is not None:
        roi, points = engineering_reference(Path(episode_root), scene, start, manifest, gazebo)
    else:
        roi = json.loads(Path(roi_path).read_text())
        points = roi_points(roi)
    snapshots = []
    for entry in manifest['files']:
        meta, grid, raw_sha, compressed_sha = load_snapshot(root, entry)
        if transform_tuple is not None:
            try:
                values = evaluate_snapshot(meta, grid, roi, points, transform_tuple)
            except ValueError as exc:
                values = classify_grid(grid)
                for key in ('raw_map_free_area_m2', 'raw_map_occupied_area_m2', 'raw_map_unknown_area_m2', 'raw_map_known_area_m2'):
                    values[key] *= float(meta['resolution_m']) ** 2
                transform_error = str(exc)
        else:
            values = classify_grid(grid)
            for key in ('raw_map_free_area_m2', 'raw_map_occupied_area_m2', 'raw_map_unknown_area_m2', 'raw_map_known_area_m2'):
                values[key] *= float(meta['resolution_m']) ** 2
        values.update({'name': entry['name'], 'map_stamp_ns': meta['stamp_ns'],
                       'raw_occupancy_data_sha256': raw_sha,
                       'compressed_artifact_sha256': compressed_sha,
                       'coverage_evaluation_status': 'INDOOR_COVERAGE_EVALUATED' if transform_tuple is not None and transform_error is None else 'INDOOR_COVERAGE_NOT_VERIFIED',
                       'coverage_evaluation_reason': 'Fixed static ROI and explicit start TF candidate applied; not world-truth coverage' if transform_tuple is not None and transform_error is None else (transform_error or transform_detail.get('reason'))})
        snapshots.append(values)
    preferred = next((x for x in snapshots if x['name'] == 'exploration_end'), snapshots[-1] if snapshots else None)
    qualified = transform_tuple is not None and transform_error is None
    result = {'schema': 'tag_ch2_simple_map_coverage_result_v1', 'status': 'MAP_METRIC_COMPUTED',
            'episode_id': manifest.get('run_id'), 'roi_sha256': roi.get('roi_definition_sha256'),
            'roi_qualification_status': roi.get('qualification_status'),
            'raw_map_metric_status': 'PASS' if snapshots else 'NOT_VERIFIED',
            'fixed_roi_metric_status': 'PASS' if any(x.get('coverage_evaluation_status') == 'INDOOR_COVERAGE_EVALUATED' for x in snapshots) else 'NOT_VERIFIED',
            'coordinate_registration_status': 'PASS' if qualified else 'NOT_VERIFIED',
            'gazebo_initial_pose_status': 'PASS' if gazebo is not None and gazebo.get('status') == 'PASS' else 'NOT_VERIFIED',
            'transform_detail': transform_detail,
            'snapshots': snapshots, 'preferred_exploration_snapshot': preferred['name'] if preferred else None,
            'formal_coverage_qualification': 'FIXED_ROI_METRIC_QUALIFIED' if qualified else 'INDOOR_COVERAGE_NOT_VERIFIED',
            'formal_coverage_reason': 'Fixed ROI metrics have a verified Gazebo start pose and explicit TF registration; this is reproducible diagnostic geometry evidence, not absolute world-truth coverage.' if qualified else 'Raw map metrics may be computed, but the fixed ROI cannot be qualified without a valid actual Gazebo initial pose and registration; diagnostic geometry evidence only.',
            'historical_reference_scope': 'NOT_APPLICABLE',
            'raw_evidence_immutable': True}
    if scene is not None:
        result.update(scene_id=scene, start_name=start, mask_sha256=roi["mask_sha256"],
                      formal_coverage_qualification="NOT_VERIFIED",
                      formal_coverage_reason="Engineering raster only. Live landmark registration pending.")
        request = json.loads((Path(episode_root)/'episode_request.json').read_bytes())
        if request.get('formal_slot') and qualified:
            from scripts.e2.formal_landmarks import verify_episode
            landmarks, seed = verify_episode(Path(episode_root), scene, manifest, tf, gazebo,
                                             transform_tuple, snapshots)
            result.update(landmarks=landmarks, seed_evidence=seed,
                          coordinate_registration_status=landmarks['status'],
                          formal_coverage_reason='Per-episode bidirectional landmark check')
            if landmarks['status'] == 'PASS':
                result.update(formal_coverage_qualification='FIXED_ROI_METRIC_QUALIFIED',
                              roi_qualification_status='PER_EPISODE_VERIFIED')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--episode-root', type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--roi', type=Path)
    source.add_argument('--scene', choices=("bookstore", "corridor"))
    parser.add_argument('--start')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = evaluate_episode(args.episode_root, args.roi, scene=args.scene, start=args.start)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'status': result['status'], 'preferred': result['preferred_exploration_snapshot']}, sort_keys=True))


if __name__ == '__main__':
    main()
