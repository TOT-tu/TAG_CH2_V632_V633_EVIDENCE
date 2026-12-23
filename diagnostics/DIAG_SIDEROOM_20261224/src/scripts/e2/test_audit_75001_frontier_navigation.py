#!/usr/bin/env python3
import tempfile
import csv
from pathlib import Path
import unittest
from audit_75001_frontier_navigation import classify, legal_count, odom_length, audit


class OfflineAuditParserTests(unittest.TestCase):
    def test_horizon_equality_does_not_invent_candidate_count(self):
        self.assertEqual(legal_count(8, 1), 1)
        self.assertIsNone(legal_count(8, 8))
        with self.assertRaises(ValueError):
            legal_count(8, 9)

    def test_cancel_is_not_navigation_success(self):
        self.assertEqual(classify(5, ""), "TERMINAL_CAUSE_NOT_VERIFIED")
        self.assertEqual(classify(5, "active frontier considered complete by goal_preemption_complete_if_within_m"),
                         "EXPLORER_DISTANCE_COMPLETION")
        self.assertEqual(classify(5, "blocked in global costmap"), "FRONTIER_INVALIDATED_OR_BLOCKED")
        self.assertEqual(classify(6, ""), "NAVIGATION_ABORTED")
        self.assertEqual(classify(4, ""), "NAVIGATION_SUCCEEDED")

    def test_odometry_is_integrated_not_euclidean_chord(self):
        length, _ = odom_length([(0, 0, 0), (1, 1, 0), (2, 1, 1), (3, 2, 1)], 0.5, 2.5)
        self.assertAlmostEqual(length, 2.0)

    def test_original_evidence_cannot_be_output_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, 'inside original evidence'):
                audit(root, root/'missing_archive', root, root, root/'analysis')

    def test_existing_original_evidence_all_11_goals(self):
        repo = Path(__file__).resolve().parents[2]
        root = Path('/home/robot/TAG_CH2_E2_LIGHTWEIGHT_BOOKSTORE_75001_EVIDENCE/attempt_01')
        if not root.exists():
            self.skipTest('original evidence must be obtained from documented Release')
        with tempfile.TemporaryDirectory() as temporary:
            result = audit(root, root.parent.with_suffix('.tar.gz'), repo,
                           Path('/home/robot/frontier_exploration_ros2'), Path(temporary))
            self.assertEqual(result['final_legal_candidate_count'], 1)
            self.assertEqual(result['nav2_terminal_counts'], {'CANCELED': 9, 'ABORTED': 1, 'SUCCEEDED': 1})
            self.assertEqual(result['goal_classification_counts'], {
                'EXPLORER_DISTANCE_COMPLETION': 8, 'NAVIGATION_ABORTED': 1,
                'FRONTIER_INVALIDATED_OR_BLOCKED': 1, 'NAVIGATION_SUCCEEDED': 1})
            self.assertTrue(result['navigation_action_terminal_counts_verified'])
            self.assertEqual(result['final_frontier_goal']['dispatch_id'], 10)
            self.assertEqual(result['return_goal']['dispatch_id'], 11)
            self.assertFalse(result['final_frontier_history_verified'])
            self.assertIsNone(result['all_unknown_space_explored_verified'])
            self.assertEqual(result['final_reference_outside_frozen_bbox_decisions'], [1, 2, 3, 4, 5])
            with (Path(temporary)/'TAG_CH2_75001_NAVIGATION_GOAL_CLASSIFICATION.csv').open() as stream:
                rows = list(csv.DictReader(stream))
            canceled = [r for r in rows if r['nav2_terminal'] == 'CANCELED']
            self.assertTrue(all(r['cancel_ack_confirmed'] == 'True' and
                                r['action_status_independently_confirmed'] == 'True' for r in canceled))
            self.assertTrue(all(float(r['cancel_distance_m_logged']) <= float(r['threshold_m'])
                                for r in rows if r['classification'] == 'EXPLORER_DISTANCE_COMPLETION'))
            self.assertTrue(all(r['next_nav2_start_after_terminal_log'] == 'True' for r in rows[:-1]))


if __name__ == '__main__':
    unittest.main()
