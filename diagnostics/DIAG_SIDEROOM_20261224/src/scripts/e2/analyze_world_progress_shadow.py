#!/usr/bin/env python3
"""Summarize the immutable world-progress Shadow episode and its closure."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_text())


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def analyze(root, legacy_result):
    episode = root / 'episode'
    observations = records(episode / 'ours_endgame_progress_observations.jsonl')
    resets = records(episode / 'ours_endgame_progress_resets.jsonl')
    evaluations = records(episode / 'ours_endgame_evaluations.jsonl')
    legacy = read(legacy_result)
    readback = read(episode / 'prestart_parameter_readback.json')
    gate = read(episode / 'prestart_start_gate_audit.json')
    request = read(episode / 'episode_request.json')
    run_id = request['episode_id']
    timeline = read(episode / 'runtime_stop_timeline.json')['events']
    start_events = [row for row in timeline if row['kind'] == 'START_RESPONSE']
    completion = legacy['episode_completion']
    noninteger = [row for row in observations if any(
        abs(row[key] - round(row[key])) > 1e-6
        for key in ('origin_delta_cells_x', 'origin_delta_cells_y'))]
    windows = [row for row in evaluations if row['window_s'] >= 30.0]
    cleanup = (episode / 'process_cleanup_summary.txt').read_text()
    outer_cleanup = Path(str(root) + '.cleanup.txt').read_text()
    complete = (completion['episode_complete'] is True and
                completion['frontier_exhausted'] is True and
                completion['return_success'] is True and
                'application_stop=CONFIRMED' in cleanup and
                'run_exit=0 remove_exit=0 absent_exit=1' in outer_cleanup)
    if not windows:
        status = 'ENDGAME_PROGRESS_STILL_UNQUALIFIED'
    elif complete:
        status = 'ENDGAME_WORLD_PROGRESS_RECOVERED'
    else:
        status = 'ENDGAME_PROGRESS_STILL_UNQUALIFIED'
    result = {
        'schema': 'tag_ch2_world_progress_shadow_pilot_result_v1',
        'task': 'TAG_CH2-E2-ENDGAME-WORLD-ALIGNED-PROGRESS-RECOVERY-AND-SHADOW-VERIFY',
        'status': status,
        'shadow_opportunity': 'ENDGAME_PROGRESS_VALID_NO_STOP_OPPORTUNITY'
            if windows and not any(row['eligible'] for row in evaluations) else 'SHADOW_ADVICE_OBSERVED',
        'run_id': run_id,
        'evidence_root': str(root),
        'real_bookstore_count': 1,
        'explorer_start_count': len(start_events),
        'explorer_start_accepted': len(start_events) == 1 and start_events[0]['accepted'],
        'start_confirmed': completion['start_confirmed'],
        'readback_status': readback['status'],
        'start_gate_status': gate['gate_status'],
        'readback_sha256': sha(episode / 'prestart_parameter_readback.json'),
        'evaluation_count': len(evaluations),
        'accepted_map_pair_count': len(observations),
        'accepted_noninteger_shift_count': len(noninteger),
        'accepted_noninteger_shifts': [{key: row[key] for key in (
            'map_generation', 'origin_delta_cells_x', 'origin_delta_cells_y',
            'world_new_known_upper_m2', 'world_known_loss_upper_m2',
            'conservative_progress_m2', 'comparison_us')} for row in noninteger],
        'progress_reset_count': len(resets),
        'progress_reset_reasons': dict(Counter(row['reason'] for row in resets)),
        'max_trustworthy_evaluation_window_s': max((row['window_s'] for row in evaluations), default=0),
        'qualified_30s_evaluation_count': len(windows),
        'qualified_30s_evaluations': [{key: row[key] for key in (
            'map_generation', 'window_s', 'motion_m', 'new_known_m2',
            'N_frontier', 'A', 'B', 'C', 'D', 'E', 'reason', 'unknown_status')}
            for row in windows],
        'condition_true_counts': legacy['conditions_true_counts'],
        'shadow_advice_count': sum(bool(row['eligible']) for row in evaluations),
        'condition_D_true_count': sum(bool(row['D']) for row in evaluations),
        'comparison_us_max': max((row['comparison_us'] for row in observations), default=None),
        'comparison_us_p95': sorted(row['comparison_us'] for row in observations)[
            int(.95 * (len(observations)-1))] if observations else None,
        'max_map_cells_compared': max((row['map_cells'] for row in observations), default=None),
        'decision_count': legacy['decision_count'],
        'planner_query_count': legacy['planner_query_count'],
        'query_phases': legacy['query_phases'],
        'admissions': legacy['admissions'],
        'lightweight_output_count': legacy['lightweight_outputs'],
        'ours_method_participation': legacy['ours_method_participation'],
        'navigation_terminal_counts': legacy['navigation_terminal_counts'],
        'navigation_all_terminal': legacy['navigation_all_terminal'],
        'episode_completion': {key: completion[key] for key in (
            'frontier_exhausted', 'return_success', 'episode_complete',
            'termination_reason', 'termination_confidence', 'run_identity_verified')},
        'metrics': {key: legacy['metrics'][key] for key in (
            'explore_time_s', 'explore_distance_m', 'return_time_s',
            'return_distance_m', 'total_time_s', 'total_distance_m',
            'measurement_status', 'distance_measurement_status')},
        'stop_cleanup_complete': complete,
        'raw_evidence': {name: {'sha256': sha(episode / name),
                                'bytes': (episode / name).stat().st_size}
            for name in ('ours_endgame_progress_observations.jsonl',
                         'ours_endgame_progress_resets.jsonl',
                         'ours_endgame_evaluations.jsonl',
                         'frontier_explorer.log', 'prestart_parameter_readback.json',
                         'runtime_stop_timeline.json', 'process_cleanup_summary.txt')},
    }
    assert result['readback_status'] == result['start_gate_status'] == 'PASS'
    assert result['explorer_start_count'] == 1 and result['explorer_start_accepted']
    assert result['start_confirmed']
    assert all(row['run_id'] == run_id for row in observations + resets + evaluations)
    assert all(row['mode'] == 'shadow' for row in evaluations)
    assert all(row['status'] == 'PASS' for row in legacy['frozen_map_bindings'])
    assert gate['run_id'] == readback['run_id'] == run_id
    assert result['accepted_noninteger_shift_count'] > 0
    assert result['qualified_30s_evaluation_count'] > 0
    assert result['stop_cleanup_complete']
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--legacy-result', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(analyze(args.root, args.legacy_result),
                                      ensure_ascii=False, indent=2) + '\n')
