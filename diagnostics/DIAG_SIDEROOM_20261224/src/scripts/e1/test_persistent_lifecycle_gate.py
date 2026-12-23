#!/usr/bin/env python3
import subprocess, sys, unittest
from persistent_lifecycle_gate import NODES, evaluate_round, make_phase_deadline, make_request_deadline

class LifecycleGateTests(unittest.TestCase):
    def test_active_round_only(self):
        self.assertTrue(evaluate_round({n: {"ok": True, "state_id": 3} for n in NODES}))
        self.assertFalse(evaluate_round({n: {"ok": True, "state_id": 3} for n in NODES if n != "/planner_server"}))

    def test_inactive_and_timeout_rejected(self):
        row = {n: {"ok": True, "state_id": 3} for n in NODES}
        row["/planner_server"] = {"ok": True, "state_id": 2}
        self.assertFalse(evaluate_round(row))
        row["/planner_server"] = {"ok": False, "reason": "REQUEST_TIMEOUT"}
        self.assertFalse(evaluate_round(row))

    def test_no_cross_round_cache(self):
        first = {"/planner_server": {"ok": True, "state_id": 3}, "/controller_server": {"ok": False, "reason": "REQUEST_TIMEOUT"}, "/bt_navigator": {"ok": True, "state_id": 3}}
        second = {"/planner_server": {"ok": False, "reason": "SERVICE_NOT_AVAILABLE"}, "/controller_server": {"ok": True, "state_id": 3}, "/bt_navigator": {"ok": True, "state_id": 3}}
        self.assertFalse(evaluate_round(first)); self.assertFalse(evaluate_round(second))
        third = {n: {"ok": True, "state_id": 3} for n in NODES}
        self.assertTrue(evaluate_round(third))

    def test_production_self_test(self):
        result = subprocess.run([sys.executable, "persistent_lifecycle_gate.py", "--self-test"], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_phase_deadlines_are_independent_after_long_initial_wait(self):
        now = [100.0]
        clock = lambda: now[0]
        initial_start, initial_deadline = make_phase_deadline(clock, 180.0)
        now[0] = initial_start + 17.0
        self.assertAlmostEqual(initial_deadline, 280.0)
        final_start, final_deadline = make_phase_deadline(clock, 30.0)
        self.assertAlmostEqual(final_start, 117.0)
        self.assertAlmostEqual(final_deadline, 147.0)
        for elapsed in (45.0, 175.0):
            now[0] = 100.0 + elapsed
            _, deadline = make_phase_deadline(clock, 30.0)
            self.assertAlmostEqual(deadline, now[0] + 30.0)
        now[0] = 176.9
        self.assertLessEqual(make_request_deadline(clock, 3.0, 177.0), 177.0)

    def test_final_boundary_does_not_accept_after_deadline(self):
        now = [200.0]
        _, deadline = make_phase_deadline(lambda: now[0], 30.0)
        now[0] = deadline
        self.assertLessEqual(make_request_deadline(lambda: now[0], 3.0, deadline), deadline)

if __name__ == "__main__":
    unittest.main()
