import json
import pathlib
import tempfile
import unittest

from scripts.e2.analyze_endgame_multistart import bind_reset_maps


class ResetMapBindingTests(unittest.TestCase):
    def test_synthetic_nonempty_binding_and_tampered_content_rejected(self):
        event = {
            'map_file': 'ours_endgame_reset_map_7.json',
            'map_generation': 7, 'map_stamp_ns': 123456,
            'frame': 'map', 'width': 2, 'height': 2,
            'resolution_m': 0.05, 'origin_x': -1.0, 'origin_y': 2.0,
        }
        snapshot = {
            'stamp_ns': 123456, 'frame_id': 'map',
            'width': 2, 'height': 2, 'resolution': 0.05,
            'origin_x': -1.0, 'origin_y': 2.0, 'data': [-1, 0, 0, 100],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / 'ours_endgame_progress_resets.jsonl').write_text(json.dumps(event) + '\n')
            (root / event['map_file']).write_text(json.dumps(snapshot))
            events, records = bind_reset_maps(root)
            self.assertEqual(len(events), 1)
            self.assertEqual(records[0]['status'], 'PASS')
            snapshot['origin_x'] += .1
            (root / event['map_file']).write_text(json.dumps(snapshot))
            _, bad = bind_reset_maps(root)
            self.assertEqual(bad[0]['status'], 'FAIL')
            self.assertEqual(bad[0]['reason'], 'MAP_EVENT_BINDING_MISMATCH')

    def test_nonempty_original_binding_and_tampered_content_rejected(self):
        source = pathlib.Path(
            '/home/robot/TAG_CH2_E2_ENDGAME_MULTI_START_S1_A_77002/attempt_01/episode')
        if not source.is_dir():
            self.skipTest('S1-A original evidence is unavailable on this machine')
        events, records = bind_reset_maps(source)
        self.assertEqual(len(events), 25)
        self.assertTrue(all(x['status'] == 'PASS' for x in records))
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            event = events[0]
            (root / 'ours_endgame_progress_resets.jsonl').write_text(
                json.dumps(event) + '\n')
            snapshot = json.loads((source / event['map_file']).read_text())
            snapshot['origin_x'] += .1
            (root / event['map_file']).write_text(json.dumps(snapshot))
            _, bad = bind_reset_maps(root)
            self.assertEqual(bad[0]['status'], 'FAIL')
            self.assertEqual(bad[0]['reason'], 'MAP_EVENT_BINDING_MISMATCH')


if __name__ == '__main__':
    unittest.main()
