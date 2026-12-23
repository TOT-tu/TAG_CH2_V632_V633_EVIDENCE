"""Exercise real offline wrapper reservations and the durable rehearsal boundary."""
import fcntl
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.e2 import slot_rehearsal as batch


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def new(self, name):
        path = self.base / name
        self.assertEqual(batch.dispatch(path, "init")["next_slot"], 1)
        return path

    def test_pause_failure_denominator_review_and_next_block(self):
        path = self.new("batch")
        self.assertEqual(batch.dispatch(path, "advance", 2)["next_slot"], 3)
        result = batch.dispatch(path, "advance", fault="algorithm")
        self.assertEqual(result["simulated_starts"], 3)
        self.assertEqual(result["outcomes"], {"SUCCESS":2, "ALGORITHM_FAILURE":1})
        self.assertEqual(result["next_slot"], 4)
        self.assertEqual(batch.dispatch(path, "advance")["state"], "REVIEW")
        self.assertEqual(batch.dispatch(path, "advance")["sealed"], 5)
        self.assertFalse((path/"slot-06").exists())
        self.assertEqual(batch.dispatch(path, "review", review=5)["next_slot"], 6)
        self.assertEqual(batch.dispatch(path, "advance", 1)["sealed"], 6)
        self.assertEqual(len(batch.registrations(path)), 6)
        self.assertEqual(batch.read(path/"slot-06/claim.json")["row"]["start"], "C0")

    def test_pause_reasons(self):
        for fault, reason in dict(uncertain="DELIVERY_UNKNOWN", not_started="NOT_STARTED",
                                  timeout="WRAPPER_BLOCKED", action="ACTION_UNKNOWN",
                                  cleanup="CLEANUP_UNCONFIRMED", oracle="ORACLE_UNKNOWN",
                                  metrics="METRICS_MISSING", exit="RUNNER_FAILURE").items():
            with self.subTest(fault=fault):
                path = self.new(fault)
                result = batch.dispatch(path,"advance",fault=fault)
                self.assertEqual((result["state"],result["reason"]),("HOLD",reason))
                self.assertEqual(result["simulated_starts"],int(fault not in ("not_started","uncertain")))
                self.assertEqual(batch.dispatch(path,"advance"),result)
                self.assertFalse((path/"slot-02").exists())

    def test_restart_before_and_after_exit(self):
        path = self.new("before")
        with patch.object(batch, "simulate", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                batch.dispatch(path,"advance")
        for op in ("advance","reconcile"):
            self.assertEqual(batch.dispatch(path,op)["reason"],"INTERRUPTED_NO_RELAUNCH")
        self.assertEqual(len(batch.registrations(path)),1)
        path = self.new("after")
        with patch.object(batch,"classify",side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                batch.dispatch(path,"advance")
        self.assertEqual(batch.dispatch(path,"advance")["state"],"HOLD")
        self.assertEqual(batch.dispatch(path,"reconcile")["next_slot"],2)
        self.assertEqual(len(batch.registrations(path)),1)

    def test_reject_concurrent_or_changed_state(self):
        path = self.new("conflict")
        with (path/".lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                batch.dispatch(path,"advance")
        with self.assertRaisesRegex(ValueError,"INVALID_OPERATION"):
            batch.dispatch(path,"advance",6)
        batch.dispatch(path,"advance",1)
        (path/"slot-01/ev.blocked").touch()
        with self.assertRaisesRegex(ValueError,"EVIDENCE_CHANGED"):
            batch.dispatch(path,"advance")
        (path/"plan.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"PLAN_OR_SOURCE_CHANGED"):
            batch.dispatch(path,"advance")
        self.assertFalse((path/"slot-02").exists())

    def test_identity_and_slot_gap(self):
        path = self.new("registry")
        batch.dispatch(path,"advance",1)
        registry = batch.read(path/"registry.json")
        registry["reservations"][-1]["plan_key"] = "other"
        import json
        (path/"registry.json").write_text(json.dumps(registry))
        with self.assertRaisesRegex(ValueError,"PREFLIGHT_BINDING_MISMATCH"):
            batch.dispatch(path,"advance")
        (path/"slot-03").mkdir()
        with self.assertRaisesRegex(ValueError,"SLOT_GAP"):
            batch.dispatch(path,"advance")
