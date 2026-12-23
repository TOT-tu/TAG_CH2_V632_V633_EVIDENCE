import importlib
import unittest

from scripts.e2.navigation_terminal_classification import classify


class NavigationTerminalClassificationTest(unittest.TestCase):
    def test_status_precedence_and_known_reasons(self):
        self.assertEqual(classify(4, "blocked invalid RESELECTION"), "NAVIGATION_SUCCEEDED")
        self.assertEqual(classify(6, "blocked"), "NAVIGATION_ABORTED")
        self.assertEqual(
            classify(5, "considered complete by goal_preemption_complete_if_within_m"),
            "EXPLORER_DISTANCE_COMPLETION",
        )
        self.assertEqual(classify(5, "blocked invalid"), "FRONTIER_INVALIDATED_OR_BLOCKED")
        self.assertEqual(classify(5, "RESELECTION REPLACEMENT"), "PREEMPTED_FOR_RESELECTION")

    def test_unknown_and_empty_reasons(self):
        self.assertEqual(classify(5, "invalid REPLACEMENT"), "FRONTIER_INVALIDATED_OR_BLOCKED")
        self.assertEqual(classify(5, "REPLACEMENT"), "PREEMPTED_FOR_RESELECTION")
        self.assertEqual(classify(5, "considered complete by goal_preemption_complete_if_within_m blocked RESELECTION"),
                         "EXPLORER_DISTANCE_COMPLETION")
        self.assertEqual(classify(5, ""), "TERMINAL_CAUSE_NOT_VERIFIED")
        self.assertEqual(classify(5, "other reason"), "TERMINAL_CAUSE_NOT_VERIFIED")
        self.assertEqual(classify(99, "RESELECTION"), "TERMINAL_CAUSE_NOT_VERIFIED")

    def test_legacy_module_exports_the_same_contract(self):
        legacy = importlib.import_module("scripts.e2.audit_75001_frontier_navigation")
        cases = [
            (4, ""),
            (6, ""),
            (5, "considered complete by goal_preemption_complete_if_within_m"),
            (5, "blocked"),
            (5, "invalid"),
            (5, "REPLACEMENT"),
            (5, ""),
            (1, "RESELECTION"),
        ]
        for status, reason in cases:
            with self.subTest(status=status, reason=reason):
                self.assertEqual(legacy.classify(status, reason), classify(status, reason))


if __name__ == "__main__":
    unittest.main()
