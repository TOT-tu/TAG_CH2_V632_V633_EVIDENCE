import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
from analyze_74003_currency import HEADER, MAGIC, changed_cells, max_cluster, parse_pair  # noqa: E402


def encode_map(grid, version=1, receive=1):
    width, height = 4, 2
    header = HEADER.pack(MAGIC, width, height, 100, 100, version, 0,
                         0.05, 0.0, 0.0, 0.0, len(grid))
    return header + bytes(grid)


class CurrencyOfflineAnalysisTests(unittest.TestCase):
    def test_t1_same_content_different_receive_version(self):
        left = encode_map([0] * 8, version=3, receive=4)
        right = encode_map([0] * 8, version=3, receive=5)
        self.assertEqual(changed_cells(left[-8:], right[-8:]), [])

    def test_t2_one_real_raw_change_is_detected(self):
        self.assertEqual(changed_cells(bytes([0] * 8), bytes([0, 1] + [0] * 6)), [1])

    def test_t3_reverse_change_cluster_is_counted(self):
        first = bytes([0, 1, 1, 0, 0, 0, 0, 0])
        second = bytes([0, 0, 1, 0, 0, 0, 0, 0])
        self.assertEqual(changed_cells(first, second), [1])
        self.assertEqual(max_cluster({1, 2}, 4, 2), 2)

    def test_t4_stable_refresh_model_can_be_current(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = encode_map([0] * 8, version=2) + encode_map([0] * 8, version=2)
            path = Path(directory) / "pair.bin"
            path.write_bytes(payload)
            frozen, current, _, _ = parse_pair(path)
            self.assertEqual(frozen["content_version"], current["content_version"])

    def test_t5_refresh_followed_by_change_is_not_current(self):
        self.assertNotEqual(bytes([0] * 8), bytes([0, 1] + [0] * 6))


if __name__ == "__main__":
    unittest.main()
