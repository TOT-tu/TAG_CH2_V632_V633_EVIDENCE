import tempfile
import unittest
from pathlib import Path

from validate_currency_solution_selection import baseline_eligible, select


class CurrencySolutionSelectionTests(unittest.TestCase):
    def test_production_baseline_predicate_rejects_occupancy_change(self):
        self.assertFalse(baseline_eligible({"full_currency_status": "STALE", "occupancy_changed": True}))

    def test_production_baseline_predicate_accepts_raw_only_change(self):
        self.assertTrue(baseline_eligible({"full_currency_status": "STALE", "raw_cost_changed": True}))

    def test_74003_selection_is_route_b_and_dispatch_is_unverified(self):
        root = Path(__file__).resolve().parents[2]
        evidence = root / "TAG_CH2_E2_OURS_BOOKSTORE_CURRENCY_CONTINUITY_74003_EVIDENCE/attempt_01"
        result = select(evidence, root)
        self.assertEqual(result["preferred_next_route"], "ROUTE_B_PREFERRED_FOR_BOUNDED_RECOVERY")
        self.assertEqual(result["route_a"]["status"], "ROUTE_A_NO_DEMONSTRATED_LIVENESS_GAIN")
        self.assertEqual(result["route_b"]["dispatch_claim"], "NOT_VERIFIED_FROM_HISTORICAL_OURS_RUN")
        self.assertEqual(result["route_b"]["eligible_stale_decisions"], [6, 7, 8, 9, 10])
        self.assertEqual(result["route_b"]["ineligible_stale_decisions"], [5])


if __name__ == "__main__":
    unittest.main()
