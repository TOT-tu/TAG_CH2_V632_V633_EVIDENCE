#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/experiment1/multi_start_library.py"
BENCHMARK = Path("/home/robot/autonomous-exploration-demo-benchmark")


class MultiStartLibraryTest(unittest.TestCase):
    def test_real_world_library_has_six_candidates_and_bounded_static_passes(self):
        with tempfile.TemporaryDirectory(prefix="tag_ch2_start_library_") as directory:
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--output-dir", directory],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            poses = json.loads((Path(directory) / "TAG_CH2_EXPERIMENT_START_POSES_V1.json").read_text())
            validation = json.loads((Path(directory) / "TAG_CH2_START_POSE_GEOMETRY_VALIDATION.json").read_text())
            self.assertEqual(set(poses["scenes"]), {"bookstore", "corridor"})
            for scene in ("bookstore", "corridor"):
                self.assertEqual(len(poses["scenes"][scene]["candidates"]), 6)
                report = next(row for row in validation["scenes"] if row["scene"] == scene)
                self.assertLessEqual(report["static_pass_count"], 4)
                self.assertTrue(all(row["runtime_readiness_status"] == "NOT_RUN"
                                    for row in report["candidates"]))
            self.assertEqual(poses["scenes"]["bookstore"]["candidates"][1]["start_id"], "BOOKSTORE_S1")
            self.assertEqual(poses["scenes"]["corridor"]["candidates"][1]["start_id"], "CORRIDOR_S1")
            for name in ("BOOKSTORE_START_POSES.png", "CORRIDOR_START_POSES.png"):
                self.assertTrue((Path(directory) / "figures" / name).is_file())


if __name__ == "__main__":
    unittest.main()
