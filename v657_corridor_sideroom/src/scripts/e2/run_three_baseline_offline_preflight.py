#!/usr/bin/env python3
"""Run the common E2 preflight branch for all three modes without ROS/Gazebo."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2]))
from scripts.e2.validate_ch2_formal_bookstore import validate


def one(root, algorithm_id):
    output = root / (algorithm_id.lower() + '_preflight')
    fake = root / ('fake_e1_' + algorithm_id.lower() + '.sh')
    fake.write_text(
        '#!/usr/bin/env bash\nset -eu\nprintf \'%s\\n\' "$@" > "$FAKE_ARGS"\n'
        'while (($#)); do if [[ "$1" == --output ]]; then out="$2"; shift 2; else shift; fi; done\n'
        'mkdir -p "$out"\n'
        'printf \'{"preflight":"PASS"}\\n\' > "$out/preflight_result.json"\n'
        'printf \'{"runtime_started":false}\\n\' > "$out/nav_stall_observer_request.json"\n')
    fake.chmod(0o755)
    env = dict(os.environ, E2_CONTROLLED_TEST='1', E2_RUNNER_OVERRIDE=str(fake), FAKE_ARGS=str(root / (algorithm_id + '.args')))
    command = [str(Path(__file__).with_name('run_e2_experiment.sh')), '--preflight', '--algorithm-id', algorithm_id,
               '--episode-id', 'THREE_BASELINE_S0_' + algorithm_id, '--output', str(output),
               '--configuration', str(Path(__file__).with_name('e2_pilot_configuration.json')),
               '--scene', 'bookstore', '--source-revision', 'test', '--deployment-manifest', 'test',
               '--lifecycle-gate-mode', 'persistent']
    proc = subprocess.run(command, cwd=Path(__file__).parents[2], env=env, text=True, capture_output=True)
    forwarding = json.loads((output / 'preflight_forwarding_status.json').read_text()) if (output / 'preflight_forwarding_status.json').exists() else {}
    request = json.loads((output / 'episode_request.json').read_text()) if (output / 'episode_request.json').exists() else {}
    args = (root / (algorithm_id + '.args')).read_text().splitlines() if (root / (algorithm_id + '.args')).exists() else []
    return {'algorithm_id': algorithm_id, 'exit_code': proc.returncode, 'preflight_forwarding': forwarding,
            'episode_request': request, 'captured_e1_args': args,
            'skip_tag_ch2': '--skip-tag-ch2' in args, 'stderr': proc.stderr[-1000:]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repo', type=Path, default=Path(__file__).parents[2])
    parser.add_argument('--explorer', type=Path, default=Path('/home/robot/frontier_exploration_ros2'))
    parser.add_argument('--world', type=Path, default=Path('/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/bookstore/bookstore.world'))
    args = parser.parse_args()
    algorithm_sha = subprocess.check_output(['git', '-C', str(args.repo), 'rev-parse', 'HEAD'], text=True).strip()
    explorer_sha = subprocess.check_output(['git', '-C', str(args.explorer), 'rev-parse', 'HEAD'], text=True).strip()
    static = {}
    for name, strategy in [('original', 'original_mrtsp'), ('heuristic', 'heuristic_dp'), ('ours', 'two_stage_ours')]:
        static[name] = validate(args.repo, args.explorer, args.world, name, strategy, algorithm_sha, explorer_sha, '79021', 'S0')
    with tempfile.TemporaryDirectory(prefix='tag_ch2_three_baseline_preflight_') as directory:
        root = Path(directory)
        runs = [one(root, algorithm_id) for algorithm_id in ('ORIGINAL_MRTSP', 'HEURISTIC_DP_ONLINE', 'TWO_STAGE_OURS_ONLINE')]
        formal_runs = []
        registry = root / 'identity_registry.json'
        wrapper = args.repo / 'scripts/e2/run_ch2_formal_bookstore.sh'
        names = {'ORIGINAL_MRTSP': 'original', 'HEURISTIC_DP_ONLINE': 'heuristic', 'TWO_STAGE_OURS_ONLINE': 'ours'}
        for index, algorithm_id in enumerate(('ORIGINAL_MRTSP', 'HEURISTIC_DP_ONLINE', 'TWO_STAGE_OURS_ONLINE'), 1):
            evidence = root / ('formal_' + names[algorithm_id])
            command = ['bash', str(wrapper), '--offline-preflight', '--deployment', str(root / 'deployment'),
                       '--evidence', str(evidence), '--run-id', str(99000 + index), '--algorithm', names[algorithm_id],
                       '--seed', '79021', '--start', 'S0', '--endgame', 'off', '--identity-registry', str(registry)]
            process = subprocess.run(command, cwd=args.repo, text=True, capture_output=True)
            result_path = evidence / 'offline_preflight_result.json'
            formal_runs.append({'algorithm_id': algorithm_id, 'exit_code': process.returncode,
                                'result': json.loads(result_path.read_text()) if result_path.exists() else {},
                                'stderr': process.stderr[-1000:]})
    result = {'schema': 'tag_ch2_three_baseline_offline_preflight_v1', 'status': 'PASS',
              'formal_episode_authorized': False, 'gazebo_started': False, 'explorer_start_sent': False,
              'algorithm_source_sha': algorithm_sha, 'explorer_source_sha': explorer_sha,
              'static_validation': static, 'preflight_runs': runs, 'formal_runner_preflight_runs': formal_runs,
              'shared_chain': 'Capture -> E2 -> E1', 'lifecycle_gate_mode': 'persistent',
              'collector_interface': 'COMMON_E1_E2_COLLECTOR_NOT_STARTED_IN_PREFLIGHT'}
    for run in runs:
        if run['exit_code'] != 0 or run['preflight_forwarding'].get('status') != 'PASS' or run['episode_request'].get('real_ros_start_count') != 0:
            result['status'] = 'FAIL'
        if (run['algorithm_id'] == 'ORIGINAL_MRTSP') != run['skip_tag_ch2']:
            result['status'] = 'FAIL'
    for run in formal_runs:
        if run['exit_code'] != 0 or run['result'].get('status') != 'PASS' or run['result'].get('gazebo_started'):
            result['status'] = 'FAIL'
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'status': result['status'], 'runs': len(runs)}, sort_keys=True))
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
