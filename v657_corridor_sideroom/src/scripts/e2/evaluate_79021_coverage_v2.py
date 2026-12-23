#!/usr/bin/env python3
"""Recompute 79021 six-map diagnostic coverage with explicit map identities."""
import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from scripts.e2.bookstore_coverage_reference import coverage
from scripts.e2.formal_episode_artifacts import restore_map


TRANSFORM = (2.6537177564909853, -1.787820700531184, 7.208394304642179)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_snapshot(root, entry):
    metadata = json.loads((root / entry['metadata']).read_text())
    compressed = (root / entry['data']).read_bytes()
    raw = gzip.decompress(compressed)
    grid = np.asarray(restore_map(metadata, raw), dtype=np.int8).reshape(metadata['height'], metadata['width'])
    return metadata, grid, sha(raw), sha(compressed)


def evaluate(root, reference_json, reference_npz):
    manifest = json.loads((root / 'artifact_manifest.json').read_text())
    reference = json.loads(Path(reference_json).read_text())
    with np.load(reference_npz) as masks:
        environment = masks['environment_free'].astype(bool)
    rows = []
    for entry in manifest['files']:
        metadata, grid, raw_sha, compressed_sha = load_snapshot(root, entry)
        angle = math.atan2(2 * metadata['origin_orientation_xyzw'][3] * metadata['origin_orientation_xyzw'][2],
                          1 - 2 * metadata['origin_orientation_xyzw'][2] ** 2)
        value = coverage(environment, reference['origin_world_xy_m'],
                         (np.array([[math.cos(TRANSFORM[0]), -math.sin(TRANSFORM[0])],
                                    [math.sin(TRANSFORM[0]), math.cos(TRANSFORM[0])]]), TRANSFORM[1:]),
                         grid, metadata['origin_position_xyz'][:2], metadata['resolution_m'],
                         'PASS', grid_yaw=angle, reference_status='PASS')
        rows.append({'name': entry['name'], 'map_stamp_ns': metadata['stamp_ns'],
                     'raw_occupancy_data_sha256': raw_sha,
                     'compressed_artifact_sha256': compressed_sha,
                     'status': 'DIAGNOSTIC_ONLY', 'coverage': value['coverage'],
                     'counts': value['counts'], 'reference_cells': value['reference_cells'],
                     'unknown_area_m2': value['unknown_area_m2']})
    preferred = next(row for row in rows if row['name'] == 'exploration_end')
    return {
        'schema': 'tag_ch2_79021_coverage_evaluation_v2',
        'status': 'NOT_VERIFIED',
        'evaluation_scope': 'DIAGNOSTIC_ONLY',
        'qualification_reason': 'BOOKSTORE_REFERENCE_REGION_LIMITED and historical registration failed the 0.10 m gate',
        'threshold_p95_m': 0.10,
        'reference_definition': reference['primary_definition'],
        'reference_admission': reference['reference_admission'],
        'reference_cells': int(environment.sum()),
        'reference_area_m2': float(environment.sum() * reference['resolution_m'] ** 2),
        'preferred_formal_exploration_snapshot': preferred['name'],
        'snapshots': rows,
        'historical_world_to_map_transform': {'yaw_rad': TRANSFORM[0], 'translation_xy_m': list(TRANSFORM[1:]),
                                              'temporal_status': 'START_TRANSFORM_TEMPORAL_CONSISTENCY_UNVERIFIED'},
        'raw_map_sha_semantics': 'SHA-256 of decompressed signed-int8 row-major OccupancyGrid bytes',
        'compressed_sha_semantics': 'SHA-256 of .int8.gz artifact bytes',
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--reference-json', type=Path, required=True)
    parser.add_argument('--reference-npz', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.artifacts, args.reference_json, args.reference_npz)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'status': result['status'], 'snapshot_count': len(result['snapshots'])}, sort_keys=True))


if __name__ == '__main__':
    main()
