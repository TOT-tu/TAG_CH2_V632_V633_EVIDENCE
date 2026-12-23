"""Gazebo CLI seed binding in a disposable benchmark overlay, never the host checkout."""
import hashlib
import json
import shlex
import os
from pathlib import Path

from scripts.e2.formal_slot import row_for

WORLD_LAUNCH_SHA = 'aeb3104d375d0c10e2ffff21cf3848fb4b0db829000dd6dfc9f426bf71842016'


def seed_identity(slot):
    row = row_for(slot)
    ref = os.environ.get("TAG_CH2_V641_REFERENCE")
    if not ref:
        return row
    from scripts.e2.v641_pilot import REFERENCES, MODE
    if int(slot) != int(ref) or os.environ.get("TAG_CH2_FORMAL_SLOT"):
        raise ValueError("V641_SEED_CONFLICT")
    run, = [run for run, idx in REFERENCES.items() if idx == int(ref)]
    prefix = "corridor_" if row["scene_id"] == "corridor" else ""
    return dict(row, evidence_path=f"/evidence_parent/{run}",
                episode_id=f"CH2_V641_PILOT_{MODE}_{prefix}{row['start_name']}_{run}")


def seeded_launch(original, slot):
    if hashlib.sha256(original).hexdigest() != WORLD_LAUNCH_SHA:
        raise ValueError('WORLD_LAUNCH_CHANGED')
    row = seed_identity(slot)
    world = f"/opt/benchmark_ws/simulation/worlds/{row['scene_id']}/{row['scene_id']}.world"
    anchor = "    gz_args = f'{world_path} -r -v -v1'\n\n    return ["
    text = original.decode()
    if text.count(anchor) != 1:
        raise ValueError('GAZEBO_ARGUMENT_BLOCK_MISMATCH')
    # Register before IncludeLaunchDescription. The event contains the executed
    # command, not just the environment inherited by the launch service.
    replacement = f'''    from launch.actions import RegisterEventHandler
    from launch.event_handlers import OnProcessStart
    from pathlib import Path
    import json
    if Path(world_path).resolve() != Path({world!r}).resolve():
        raise RuntimeError("FORMAL_WORLD_PATH_MISMATCH")
    gz_args = f'{{world_path}} -r -v -v1 --seed {row["seed"]}'

    def capture(event, context):
        if event.process_name.split("-")[0] == "gazebo":
            record = dict(episode_id={row["episode_id"]!r}, pid=event.pid, cmd=event.cmd)
            with open("/evidence_parent/{Path(row['evidence_path']).name}/episode/gazebo_seed.json", "x") as out:
                json.dump(record, out)

    return [
        RegisterEventHandler(OnProcessStart(on_start=capture)),'''
    return text.replace(anchor, replacement).encode()


def check_launch(slot, episode):
    row = seed_identity(slot)
    event = json.loads((episode / 'gazebo_seed.json').read_text())
    argv = shlex.split(' '.join(event['cmd']))
    scene = row['scene_id']
    world = f'/opt/benchmark_ws/simulation/worlds/{scene}/{scene}.world'
    if (event['episode_id'] != row['episode_id'] or type(event['pid']) is not int or event['pid'] <= 0
            or len(argv) < 9 or argv[0] != 'ruby' or Path(argv[1]).name != 'gz'
            or argv[2:9] != ['sim', world, '-r', '-v', '-v1', '--seed', str(row['seed'])]
            or argv[9:10] != ['--force-version'] or len(argv) != 11):
        raise ValueError('GAZEBO_SEED_COMMAND_MISMATCH')
    log = (episode / 'benchmark.log').read_text(errors='replace')
    import re
    if re.findall(r'\[gazebo-\d+\]: process started with pid \[(\d+)\]', log) != [str(event['pid'])]:
        raise ValueError('GAZEBO_PROCESS_MISMATCH')
    return dict(seed=row['seed'], pid=event['pid'], status='GAZEBO_CLI_CONFIRMED',
                simulator_rng_readback='NOT_VERIFIED')


if __name__ == '__main__':
    import sys
    print(json.dumps(check_launch(sys.argv[1], Path(sys.argv[2]))))
