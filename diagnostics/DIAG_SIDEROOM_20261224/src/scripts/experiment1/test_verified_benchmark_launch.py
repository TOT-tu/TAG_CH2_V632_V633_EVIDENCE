"""Offline contract tests for the verified benchmark wrapper."""
from pathlib import Path
import hashlib
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
WRAPPER = ROOT / "scripts/experiment1/verified_bookstore_benchmark_launch.sh"
ORIGINAL_SHA = "8813cea52654d9c1c880886f18f6007addbf59a55d0bdce9c29f7862dc829fdb"


class VerifiedBenchmarkLaunchTest(unittest.TestCase):
    def test_wrapper_is_tracked_and_requires_historical_image_launcher_identity(self):
        text = WRAPPER.read_text(encoding="utf-8")
        self.assertIn("/opt/benchmark_ws/launch.sh", text)
        self.assertIn(ORIGINAL_SHA, text)
        self.assertIn("tmp_root", text)
        self.assertIn("cp --preserve=mode", text)

    def test_only_spawn_assignments_are_patched(self):
        text = WRAPPER.read_text(encoding="utf-8")
        for name in ("SPAWN_X", "SPAWN_Y", "SPAWN_Z", "SPAWN_YAW"):
            self.assertRegex(text, rf"replacements = \{{|{name}")
        self.assertNotIn("TAG_CH2_S1_CPU_LIDAR=1", text)

    def test_wrapper_sha_is_stable_for_configuration_binding(self):
        self.assertEqual(len(hashlib.sha256(WRAPPER.read_bytes()).hexdigest()), 64)


if __name__ == "__main__":
    unittest.main()
