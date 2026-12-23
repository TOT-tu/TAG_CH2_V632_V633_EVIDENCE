#!/usr/bin/env python3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/experiment1"))

from build_batch_c1_delivery import similarity_report  # noqa: E402


class BatchC1DeliveryTest(unittest.TestCase):
    def test_same_scene_without_alignment_is_not_declared_similar(self):
        result = similarity_report([
            {"scene": "bookstore", "problem_id": "a", "map_identity": "map-a"},
            {"scene": "bookstore", "problem_id": "b", "map_identity": "map-b"},
            {"scene": "corridor", "problem_id": "c", "map_identity": "map-c"},
        ])
        pair = next(item for item in result["pairs"] if item["left_problem_id"] == "a")
        self.assertEqual(pair["status"], "MAP_SIMILARITY_NOT_COMPARABLE")
        self.assertFalse(pair["map_identity_comparable"])
        self.assertFalse(result["map_alignment_available"])


if __name__ == "__main__":
    unittest.main()
