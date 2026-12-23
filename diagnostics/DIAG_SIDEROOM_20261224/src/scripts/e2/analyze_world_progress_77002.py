#!/usr/bin/env python3
"""Audit original 77002 reset maps without inventing absent predecessor maps."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import time


def read(path):
    return json.loads(path.read_text())


def valid(grid):
    return (grid['frame_id'] == 'map' and grid['width'] > 0 and grid['height'] > 0 and
            len(grid['data']) == grid['width'] * grid['height'] and
            math.isfinite(grid['resolution']) and grid['resolution'] > 0 and
            all(math.isfinite(grid[k]) for k in ('origin_x', 'origin_y')) and
            grid['origin_qx'] == grid['origin_qy'] == grid['origin_qz'] == 0 and
            grid['origin_qw'] == 1 and
            all(-1 <= v <= 100 for v in grid['data']))


def known_difference(outer, inner):
    """Independent world-rectangle integration for an original adjacent pair."""
    r = outer['resolution']
    amount = 0.0
    fully_missing = 0
    for y in range(outer['height']):
        for x in range(outer['width']):
            if outer['data'][y * outer['width'] + x] < 0:
                continue
            x0 = outer['origin_x'] + x * r
            y0 = outer['origin_y'] + y * r
            x1, y1 = x0 + r, y0 + r
            overlap = 0.0
            i0 = max(0, math.floor((x0 - inner['origin_x']) / r) - 1)
            j0 = max(0, math.floor((y0 - inner['origin_y']) / r) - 1)
            i1 = min(inner['width'], math.ceil((x1 - inner['origin_x']) / r) + 1)
            j1 = min(inner['height'], math.ceil((y1 - inner['origin_y']) / r) + 1)
            for j in range(j0, j1):
                for i in range(i0, i1):
                    if inner['data'][j * inner['width'] + i] < 0:
                        continue
                    xx0 = inner['origin_x'] + i * r
                    yy0 = inner['origin_y'] + j * r
                    overlap += max(0, min(x1, xx0 + r) - max(x0, xx0)) * max(
                        0, min(y1, yy0 + r) - max(y0, yy0))
            amount += max(0, (x1 - x0) * (y1 - y0) - overlap)
            if overlap < 1e-10:
                fully_missing += 1
    return amount, fully_missing


def analyze(episode, rows):
    maps = {}
    for row in rows:
        generation = int(row['map_generation'])
        name = row['map_file']
        if name != f'ours_endgame_reset_map_{generation}.json':
            raise ValueError('reset map identity mismatch')
        path = episode / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != row['map_sha256']:
            raise ValueError('original reset map SHA mismatch')
        grid = read(path)
        if not valid(grid) or grid['stamp_ns'] != int(row['map_stamp_ns']):
            raise ValueError('original map geometry or timestamp invalid')
        maps[generation] = grid
    pairs = []
    missing = []
    for row in rows:
        generation = int(row['map_generation'])
        if generation - 1 not in maps:
            missing.append(generation)
            continue
        a, b = maps[generation - 1], maps[generation]
        if a['stamp_ns'] >= b['stamp_ns'] or a['resolution'] != b['resolution']:
            raise ValueError('adjacent map chronology or resolution invalid')
        start = time.perf_counter()
        new_area, _ = known_difference(b, a)
        lost_area, fully_missing = known_difference(a, b)
        pairs.append({'old_generation': generation - 1, 'new_generation': generation,
                      'evidence_grade': 'ORIGINAL_MAP_EVIDENCE',
                      'new_known_world_m2': new_area, 'old_known_lost_world_m2': lost_area,
                      'fully_missing_old_known_cells': fully_missing,
                      'independent_python_comparison_ms': (time.perf_counter() - start) * 1000,
                      'production_rejection_expected': fully_missing > 0})
    return {'schema': 'tag_ch2_world_progress_77002_offline_v1',
            'historical_pair_status': 'PARTIAL_ORIGINAL_PAIRS_AVAILABLE',
            'original_reset_count': len(rows), 'original_map_count': len(maps),
            'adjacent_original_pair_count': len(pairs), 'pair_results': pairs,
            'missing_predecessor_generations': missing,
            'missing_predecessor_status': 'HISTORICAL_PAIR_NOT_AVAILABLE',
            'missing_predecessor_count': len(missing),
            'origin_shifts_cells': {'min_abs_nonzero': min(abs(float(row[k])) for row in rows
                for k in ('origin_delta_cells_x', 'origin_delta_cells_y') if float(row[k])),
                'max_abs': max(abs(float(row[k])) for row in rows
                for k in ('origin_delta_cells_x', 'origin_delta_cells_y'))},
            'full_77002_window_reconstruction': 'NOT_AVAILABLE',
            'input_grade': 'ORIGINAL_MAP_EVIDENCE',
            'comparison_grade': 'INDEPENDENT_PYTHON_GEOMETRY_AUDIT_NOT_PRODUCTION_CPP'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--episode', type=Path, required=True)
    parser.add_argument('--resets-csv', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rows = list(csv.DictReader(args.resets_csv.open()))
    result = analyze(args.episode, rows)
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: result[k] for k in ('original_reset_count',
        'adjacent_original_pair_count', 'missing_predecessor_count', 'origin_shifts_cells')}))


if __name__ == '__main__':
    main()
