#!/usr/bin/env python3
"""Host owner for one authorized S1 full-exploration runtime.

The same wrapper serves the frozen Corridor and newly admitted Bookstore
production modes. It owns the Docker container and never creates a second
Explorer. PLAN_ONLY is used for the pre-Gazebo production-entrypoint gate;
only --real-execution-authorized can consume the one real episode.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
IMAGE = 'autonomous-exploration-benchmark:jazzy-harmonic'
IMAGE_ID = 'sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59'
BUILD = Path('/tmp/tag_ch2_multi_start_runtime_build_20261213')
CONFIG_REL = 'scripts/experiment1/config/experiment1_s1_staged_capture_v3.json'


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--scene', choices=('bookstore', 'corridor'), default='bookstore')
    p.add_argument('--mode', choices=('bookstore-prestart', 'bookstore-baseline-s0', 'bookstore-historical-s1',
                                      'bookstore-r1-prestart', 'bookstore-full', 'corridor-full'))
    p.add_argument('--real-execution-authorized', action='store_true')
    p.add_argument('--run-id', type=int, required=True)
    p.add_argument('--episode-id')
    args = p.parse_args()
    mode = args.mode or ('bookstore-full' if args.scene == 'bookstore' else 'corridor-full')
    if mode in {'bookstore-prestart', 'bookstore-baseline-s0', 'bookstore-historical-s1', 'bookstore-r1-prestart'} and args.scene != 'bookstore':
        raise SystemExit('PRESTART_SCENE_INVALID')
    if mode == 'bookstore-full' and args.scene != 'bookstore':
        raise SystemExit('RUNTIME_MODE_INVALID')
    if mode == 'corridor-full' and args.scene != 'corridor':
        raise SystemExit('RUNTIME_MODE_INVALID')
    if mode.endswith('-full') and not args.real_execution_authorized:
        raise SystemExit('REAL_EXECUTION_FLAG_REQUIRED')

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    episode = args.episode_id or f'TAG_CH2_{args.scene.upper()}_{"S0" if mode == "bookstore-baseline-s0" else "S1"}_{args.run_id}'
    identity_dir = out / args.scene / 'identity'
    identity_dir.mkdir(parents=True, exist_ok=True)

    config_container = f'/workspace/tag_ch2_ws/{CONFIG_REL}'
    if mode in {'bookstore-prestart', 'bookstore-baseline-s0', 'bookstore-historical-s1', 'bookstore-r1-prestart'}:
        from copy import deepcopy
        base_config = json.loads((ROOT / CONFIG_REL).read_text(encoding='utf-8'))
        base_config['readiness_only_baseline'] = True
        base_config['configuration_version'] = 'S0_BASELINE_READINESS'
        if mode == 'bookstore-baseline-s0':
            base_config['readiness_start_id'] = 'BOOKSTORE_S0'
            base_config['scenes']['bookstore']['start_id'] = 'BOOKSTORE_S0'
            base_config['scenes']['bookstore']['start_pose'] = {
                'x': 1.23, 'y': 6.35, 'z': 0.11, 'yaw': -3.10,
            }
            base_config['scenes']['bookstore']['start_selection_reason'] = 'HISTORICAL_BOOKSTORE_S0_BASELINE'
        elif mode in {'bookstore-historical-s1', 'bookstore-r1-prestart'}:
            base_config['readiness_start_id'] = 'E2_BOOKSTORE_S1_77002'
            base_config['scenes']['bookstore']['start_id'] = 'E2_BOOKSTORE_S1_77002'
            base_config['scenes']['bookstore']['start_pose'] = {
                'x': -4.956198621824216, 'y': 5.530404044356381,
                'z': 0.11, 'yaw': -2.653717756491,
            }
            base_config['scenes']['bookstore']['start_selection_reason'] = 'HISTORICAL_E2_S1_DIAGNOSTIC_ONLY'
            if mode == 'bookstore-r1-prestart':
                base_config['readiness_start_id'] = 'BOOKSTORE_S1_R1'
                base_config['scenes']['bookstore']['start_id'] = 'BOOKSTORE_S1_R1'
                base_config['scenes']['bookstore']['start_selection_reason'] = 'BOOKSTORE_S1_R1_CURRENT_RUNTIME_READINESS'
        else:
            base_config['readiness_start_id'] = 'BOOKSTORE_S1'
        from s1_staged_capture import canonical_configuration_id
        base_config['configuration_id'] = canonical_configuration_id(base_config)
        readiness_config = identity_dir / 'bookstore_readiness_configuration.json'
        readiness_config.write_text(json.dumps(base_config, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        config_container = f'/episode/{args.scene}/identity/bookstore_readiness_configuration.json'

    def run(cmd, name):
        result = subprocess.run(cmd, text=True, capture_output=True)
        save(out / name, dict(command=cmd, returncode=result.returncode,
                              stdout=result.stdout, stderr=result.stderr))
        if result.returncode:
            raise RuntimeError(f'{name}: exit {result.returncode}')
        return result.stdout.strip()

    if run(['docker', 'image', 'inspect', '--format', '{{.Id}}', IMAGE],
           'image_identity.json') != IMAGE_ID:
        raise RuntimeError('IMAGE_ID_MISMATCH')
    if run(['docker', 'ps', '--format', '{{.Names}}'], 'existing_containers.json'):
        raise RuntimeError('ACTIVE_CONTAINERS_REQUIRE_OWNERSHIP_REVIEW')

    display = os.environ.get('DISPLAY') or ':0'
    xauth = Path('/run/user/1000/gdm/Xauthority')
    env = os.environ.copy()
    env.update(DISPLAY=display, XAUTHORITY=str(xauth))
    display_probe = subprocess.run(['xdpyinfo'], env=env, text=True, capture_output=True)
    save(out / 'host_display_probe.json', {
        'returncode': display_probe.returncode, 'display': display,
        'stdout': display_probe.stdout[:1000], 'stderr': display_probe.stderr,
    })
    if display_probe.returncode:
        raise RuntimeError('BLOCKED_X11_ACCESS')

    mounts = [
        '-v', f'{ROOT}:/workspace/tag_ch2_ws:rw',
        '-v', '/home/robot/frontier_exploration_ros2:/workspace/frontier_exploration_ros2:ro',
        '-v', f'{BUILD}:/tmp/tag_ch2_build:ro',
        '-v', f'{out}:/episode:rw',
        '-v', '/tmp/.X11-unix:/tmp/.X11-unix:rw',
        '-v', f'{xauth}:/tmp/c1_xauth:ro',
    ]
    common = [
        '--user', f'{os.getuid()}:{os.getgid()}', '--network', 'bridge',
        '--shm-size', '1g', *mounts,
        '-e', f'DISPLAY={display}', '-e', 'XAUTHORITY=/tmp/c1_xauth',
        '-e', 'ROS_LOCALHOST_ONLY=0', '-e', 'ROS_DOMAIN_ID=231',
        '-e', 'RMW_IMPLEMENTATION=rmw_fastrtps_cpp',
        '-e', f'LIBGL_ALWAYS_SOFTWARE={os.environ.get("TAG_CH2_LIBGL_ALWAYS_SOFTWARE", "0")}',
        '-e', 'TAG_CH2_S1_CPU_LIDAR=0',
        '-e', 'QT_X11_NO_MITSHM=1',
        '-e', 'NVIDIA_DRIVER_CAPABILITIES=all', '-e', f'TAG_CH2_IMAGE_ID={IMAGE_ID}',
        '-e', 'TAG_CH2_RUNTIME_BUILD_ROOT=/tmp/tag_ch2_build', '-e', 'TAG_CH2_S1_V2=1',
        '-e', f'TAG_CH2_CAPTURE_CONFIG={config_container}',
        '-e', f'TAG_CH2_BENCHMARK_LAUNCH_SCRIPT=/workspace/tag_ch2_ws/scripts/experiment1/{"verified_bookstore_benchmark_launch.sh" if args.scene == "bookstore" else "s1_benchmark_launch.sh"}',
        '-e', 'GIT_CONFIG_COUNT=2', '-e', 'GIT_CONFIG_KEY_0=safe.directory',
        '-e', 'GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws',
        '-e', 'GIT_CONFIG_KEY_1=safe.directory',
        '-e', 'GIT_CONFIG_VALUE_1=/workspace/frontier_exploration_ros2',
    ]
    files = {
        'TAG_CH2_EXPLORER_BINARY_SHA': 'explorer_install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer',
        'TAG_CH2_CONTROL_BINARY_SHA': 'explorer_install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_exploration_ctl',
        'TAG_CH2_EXPORTER_BINARY_SHA': 'install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_fixed_problem_exporter',
        'TAG_CH2_EXPLORER_PARAMS_SHA': 'explorer_install/frontier_exploration_ros2/share/frontier_exploration_ros2/config/params.yaml',
    }
    hashes = {key: hashlib.sha256((BUILD / value).read_bytes()).hexdigest()
              for key, value in files.items()}
    save(out / 'deployment_binary_sha256.json', hashes)
    for key, value in hashes.items():
        common += ['-e', f'{key}={value}']

    setup = ('set -eo pipefail; set +u; source /opt/ros/jazzy/setup.bash; '
             'source /opt/benchmark_ws/install/setup.bash; '
             'source /tmp/tag_ch2_build/explorer_install/setup.bash; '
             'source /tmp/tag_ch2_build/install/setup.bash; '
             'export PYTHONPATH=/workspace/tag_ch2_ws/scripts/experiment1:'
             '/workspace/tag_ch2_ws/scripts/c2:/workspace/tag_ch2_ws/scripts/c3:'
             '/workspace/tag_ch2_ws/scripts/c4:/workspace/tag_ch2_ws/scripts/verification:${PYTHONPATH:-}; ')
    run(['docker', 'run', '--rm', *common, IMAGE, 'bash', '-lc', setup +
         'glxinfo -B; ros2 pkg prefix frontier_exploration_ros2; '
         'ros2 pkg prefix tag_ch2_ros_adapter; python3 -c '
         '"from rclpy.utilities import get_rmw_implementation_identifier; '
         'print(get_rmw_implementation_identifier())"'], 'container_preflight.json')

    save(out / 'runtime_environment_comparison.json', {
        'scene': args.scene, 'mode': mode, 'episode_id': episode,
        'image_id': IMAGE_ID, 'network': 'bridge', 'shm_bytes': 1073741824,
        'uid': os.getuid(), 'gid': os.getgid(), 'display': display,
        'xauthority_read_only': True, 'configured_rmw': 'rmw_fastrtps_cpp',
        'actual_rmw_source': 'container_preflight.json', 'ros_domain_id': 231,
        'configuration': CONFIG_REL, 'all_preflight_process_starts': 0,
        'historical_reference_run': 94001 if args.scene == 'corridor' else None,
    })

    plan_mode = mode in {'bookstore-prestart', 'bookstore-baseline-s0', 'bookstore-historical-s1', 'bookstore-r1-prestart'} and not args.real_execution_authorized
    plan_env = [*common, '-e', 'TAG_CH2_PLAN_ONLY=1']
    plan_cmd = ('bash /workspace/tag_ch2_ws/scripts/experiment1/'
                f'run_multi_start_runtime_recovery.sh {mode} {args.run_id} {episode} '
                f'/episode/{args.scene}/attempt {args.scene}')
    run(['docker', 'run', '--rm', *plan_env, IMAGE, 'bash', '-lc', setup + plan_cmd],
        'production_no_gazebo_preflight.json')
    plan_path = identity_dir / 'plan_preflight.json'
    if not plan_path.is_file():
        raise RuntimeError('PRODUCTION_PLAN_OUTPUT_MISSING')
    plan = json.loads(plan_path.read_text())
    if plan.get('identity', {}).get('status') != 'PASS':
        raise RuntimeError('PRODUCTION_DEPLOYMENT_PREFLIGHT_NOT_PASS')
    if plan_mode:
        save(out / 'run_counts.json', {'gazebo_starts': 0, 'explorer_starts': 0,
                                       'navigate_to_pose_submissions': 0,
                                       'compute_path_to_pose_submissions': 0})
        return 0

    run([sys.executable, str(ROOT / 'scripts/c4/check_and_reserve_run_identity.py'),
         '--run-id', str(args.run_id), '--episode-id', episode,
         '--output', str(out / 'host_run_identity_reservation.json')],
        'host_run_identity_reservation_command.json')
    name = f'tag-ch2-{args.scene}-s1-{args.run_id}'
    script = setup + plan_cmd
    command = ['docker', 'run', '--name', name, *common, IMAGE, 'bash', '-lc', script]
    save(out / 'runtime_command.json', {
        'command': command, 'scene': args.scene, 'mode': mode,
        'episode_id': episode, 'algorithm_head': subprocess.check_output(
            ['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'explorer_head': subprocess.check_output(
            ['git', '-C', '/home/robot/frontier_exploration_ros2', 'rev-parse', 'HEAD'], text=True).strip(),
        'source_hashes': {str(f.relative_to(ROOT)): hashlib.sha256(f.read_bytes()).hexdigest()
                          for f in [ROOT / 'scripts/c3/run_c4_1_c1_real_capture.py',
                                    *sorted((ROOT / 'scripts/experiment1').glob('*.py'))]},
    })
    code = None
    try:
        with (out / 'runner_output.log').open('w') as stream:
            child = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT)
            try:
                code = child.wait(timeout=1250)
            except subprocess.TimeoutExpired:
                subprocess.run(['docker', 'stop', '--time', '30', name], check=False)
                code = child.wait(timeout=45)
        save(out / 'runner_exit.json', {'returncode': code})
    finally:
        state = subprocess.run(['docker', 'inspect', name], capture_output=True, text=True)
        if state.returncode == 0:
            save(out / 'container_state.json', json.loads(state.stdout))
        removed = subprocess.run(['docker', 'rm', name], capture_output=True, text=True)
        absent = subprocess.run(['docker', 'inspect', name], capture_output=True, text=True)
        save(out / 'container_cleanup.json', {
            'rm_returncode': removed.returncode,
            'post_inspect_returncode': absent.returncode,
            'status': 'PASS' if removed.returncode == 0 and absent.returncode != 0 else 'FAIL',
        })
    return code


if __name__ == '__main__':
    raise SystemExit(main())
