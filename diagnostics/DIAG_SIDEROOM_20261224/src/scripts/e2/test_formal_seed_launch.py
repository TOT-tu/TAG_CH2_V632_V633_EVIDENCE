"""Run only inside the isolated Jazzy test container. No simulator is executed."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.e2.formal_seed import check_launch, seeded_launch


@unittest.skipUnless(os.getenv("V634A_ISOLATED") == "1", "isolated ROS launch test")
class LaunchTest(unittest.TestCase):
    def test_world_launch(self):
        root = Path('/opt/benchmark_ws/install/bme_ros2_navigation/share/bme_ros2_navigation')
        original = (root / 'launch/world.launch.py').read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            # Replace BOTH executables in the child PATH. Only record the arguments.
            for command in ('ruby', 'gz'):
                tool = Path(tmp) / command
                tool.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CAPTURE"\n')
                tool.chmod(0o755)
            from scripts.e2.formal_seed import seed_identity
            from scripts.e2.v641_pilot import REFERENCES
            self.addCleanup(os.environ.pop, "TAG_CH2_V641_REFERENCE", None)
            for slot in [*range(1, 61, 5), *REFERENCES.values()]:
                if slot in REFERENCES.values():
                    os.environ["TAG_CH2_V641_REFERENCE"] = str(slot)
                row = seed_identity(slot)
                episode = Path('/evidence_parent') / Path(row['evidence_path']).name / 'episode'
                episode.mkdir(parents=True)
                launch = Path(tmp) / f'world{slot}.launch.py'
                launch.write_bytes(seeded_launch(original, slot))
                capture = episode / 'args'
                env = dict(os.environ, CAPTURE=str(capture), PATH=tmp+':'+os.environ['PATH'])
                result = subprocess.run(['ros2','launch',str(launch),'world:='+row['scene_id']],
                                        env=env, timeout=18, text=True, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT)
                (episode/'benchmark.log').write_text(result.stdout)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertTrue((episode/'gazebo_seed.json').exists(), result.stdout)
                actual = check_launch(slot, episode)
                args = capture.read_text().splitlines()
                self.assertEqual(args[args.index('--seed')+1], str(actual['seed']))
                self.assertEqual(actual['seed'], row['seed'])
                print(slot, row['scene_id'], args, flush=True)
                event = json.loads((episode/'gazebo_seed.json').read_text())
                event['cmd'] = [arg.replace(str(row['seed']),'1') for arg in event['cmd']]
                (episode/'gazebo_seed.json').write_text(json.dumps(event))
                with self.assertRaisesRegex(ValueError, 'GAZEBO_SEED_COMMAND_MISMATCH'):
                    check_launch(slot, episode)
