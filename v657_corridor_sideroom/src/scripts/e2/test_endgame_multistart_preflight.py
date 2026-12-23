import json
import pathlib
import shutil
import tempfile
import unittest

from scripts.e2.prepare_multistart_spawn import prepare, sha
from scripts.e2.verify_bookstore_spawn_clearance import triangle_xy_distance

ROOT = pathlib.Path(__file__).resolve().parents[2]
BENCHMARK = pathlib.Path("/home/robot/autonomous-exploration-demo-benchmark")
STARTS = ROOT / "scripts/e2/config/bookstore_multistart_starts.json"
LAUNCH = BENCHMARK / "launch.sh"
SPAWN = (BENCHMARK / "simulation/Week-7-8-ROS2-Navigation/"
         "bme_ros2_navigation/launch/spawn_robot.launch.py")
WORLD = BENCHMARK / "simulation/worlds/bookstore/bookstore.world"


class MultistartPreflightTests(unittest.TestCase):
    def test_real_spawn_block_only_and_identity_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            launch = root / 'launch.sh'
            spawn = root / 'spawn.launch.py'
            world = root / 'bookstore.world'
            shutil.copyfile(LAUNCH, launch)
            shutil.copyfile(SPAWN, spawn)
            shutil.copyfile(WORLD, world)
            original = launch.read_bytes()
            evidence = root / 'manifest.json'
            result = prepare('S1', STARTS, launch, spawn, world, evidence)
            self.assertNotEqual(launch.read_bytes(), original)
            self.assertEqual(result['patched_launch_sha256'], sha(launch.read_bytes()))
            self.assertEqual(json.loads(evidence.read_text())['start_name'], 'S1')
            with self.assertRaisesRegex(ValueError, 'BENCHMARK_SOURCE_IDENTITY_MISMATCH'):
                prepare('S1', STARTS, launch, spawn, world, evidence)

    def test_rviz_only_delta_after_spawn(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            launch = root / "launch.sh"
            for scene, names in (("bookstore", ("S0", "S1", "S2")), ("corridor", ("C0", "C1", "C2"))):
                for name in names:
                    args = (name, STARTS.with_name(scene + "_multistart_starts.json"), launch,
                            SPAWN, WORLD.parent.parent / scene / (scene + ".world"), root / "manifest", scene)
                    shutil.copyfile(LAUNCH, launch)
                    prepare(*args)
                    before = launch.read_bytes()
                    shutil.copyfile(LAUNCH, launch)
                    result = prepare(*args, enable_rviz=False)
                    self.assertFalse(result["rviz_enabled"])
                    self.assertEqual(launch.read_bytes().count(b" rviz:=false"), 1)
                    self.assertEqual(launch.read_bytes().replace(b" rviz:=false", b""), before)
                    self.assertEqual(result["output_launch_sha256"], sha(launch.read_bytes()))

    def test_tampered_world_fails_before_spawn_patch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            launch = root / 'launch.sh'
            spawn = root / 'spawn.launch.py'
            world = root / 'world'
            shutil.copyfile(LAUNCH, launch)
            shutil.copyfile(SPAWN, spawn)
            shutil.copyfile(WORLD, world)
            original_launch = launch.read_bytes()
            world.write_bytes(world.read_bytes() + b'\ntampered world')
            with self.assertRaisesRegex(ValueError, 'BENCHMARK_SOURCE_IDENTITY_MISMATCH'):
                prepare('S1', STARTS, launch, spawn, world, root / 'out.json')
            self.assertEqual(launch.read_bytes(), original_launch)

    def test_degenerate_wall_projection_uses_segment_distance(self):
        self.assertAlmostEqual(triangle_xy_distance(2, 1,
            [(0, 0, 0), (1, 0, 1), (1, 0, 0)]), 2 ** .5)


if __name__ == '__main__':
    unittest.main()
