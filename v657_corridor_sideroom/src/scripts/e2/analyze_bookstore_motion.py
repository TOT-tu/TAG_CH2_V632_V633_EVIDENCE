#!/usr/bin/env python3
"""Reproducible offline Odometry statistics; no inferred decision attribution."""
import argparse
import json
import math
from pathlib import Path
import statistics

def summarize(path, v_threshold=.02, w_threshold=.03):
    rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    valid = []
    for row in rows:
        twist = row.get('payload', {}).get('twist', {})
        try:
            t = int(row['header_stamp_ns'])
            v = math.hypot(float(twist['linear_x']), float(twist['linear_y']))
            w = abs(float(twist['angular_z']))
        except (KeyError, TypeError, ValueError):
            continue
        if row.get('record_validity') == 'VALID' and math.isfinite(v) and math.isfinite(w):
            valid.append((t, v, w))
    if len(valid) < 2 or any(b[0] <= a[0] for a, b in zip(valid, valid[1:])):
        return {'status': 'NOT_VERIFIED', 'reason': 'INSUFFICIENT_OR_NONMONOTONIC_ODOMETRY', 'sample_count': len(valid)}
    def p95(values):
        data = sorted(values)
        x = .95 * (len(data) - 1)
        return data[math.floor(x)] * (1 - (x % 1)) + data[math.ceil(x)] * (x % 1)
    durations = [(b[0] - a[0]) / 1e9 for a, b in zip(valid, valid[1:])]
    moving = [(v > v_threshold or w > w_threshold) for _, v, w in valid[:-1]]
    motion = [row[1] for row in valid if row[1] > v_threshold or row[2] > w_threshold]
    return {'status': 'ODOMETRY_ONLY', 'sample_count': len(valid),
            'first_sim_stamp_ns': valid[0][0], 'last_sim_stamp_ns': valid[-1][0],
            'mean_linear_speed_mps': statistics.mean(x[1] for x in valid),
            'moving_mean_linear_speed_mps': statistics.mean(motion) if motion else None,
            'moving_median_linear_speed_mps': statistics.median(motion) if motion else None,
            'p95_linear_speed_mps': p95([x[1] for x in valid]),
            'max_observed_linear_speed_mps': max(x[1] for x in valid),
            'mean_abs_angular_speed_radps': statistics.mean(x[2] for x in valid),
            'p95_abs_angular_speed_radps': p95([x[2] for x in valid]),
            'moving_observed_time_s': sum(d for d, m in zip(durations, moving) if m),
            'stationary_observed_time_s': sum(d for d, m in zip(durations, moving) if not m),
            'unclassified_stationary_time_s': sum(d for d, m in zip(durations, moving) if not m),
            'velocity_threshold_mps': v_threshold, 'angular_threshold_radps': w_threshold,
            'gap_count_over_0_5s': sum(d > .5 for d in durations),
            'scope': 'OBSERVED_ODOMETRY_WINDOW_ONLY'}

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--odom', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(summarize(args.odom), indent=2, sort_keys=True) + '\n')
