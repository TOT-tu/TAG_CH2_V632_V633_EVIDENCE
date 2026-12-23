"""Offline cleanup regressions, only signal owned children in new sessions."""
import ctypes
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from lifecycle_gate_result import diagnose_failure, NODES, SCHEMA
import runtime_guards as guard


class Cleanup(unittest.TestCase):
    @unittest.skipUnless(os.getenv("TAG_CH2_ISOLATED_JAZZY") == "1", "isolated Jazzy only")
    def test_real_control_interrupt(self):
        import signal
        import time
        with tempfile.TemporaryDirectory() as tmp:
            sock = Path(tmp) / "session.sock"
            with subprocess.Popen([sys.executable, str(Path(__file__).with_name("e1_control_session.py")),
                                   "--serve", "--socket", str(sock)], start_new_session=True,
                                  stderr=subprocess.PIPE, text=True) as child:
                try:
                    limit = time.monotonic() + 5
                    while not sock.with_suffix(".json").exists() and time.monotonic() < limit:
                        time.sleep(.02)
                    self.assertTrue(sock.is_socket())
                    child.send_signal(signal.SIGINT)
                    _, errors = child.communicate(timeout=4)
                    self.assertEqual(child.returncode, 0, errors)
                    self.assertNotIn("Traceback", errors)
                    self.assertFalse(sock.exists())
                finally:
                    if child.poll() is None:
                        child.kill()

    def test_orphan_budget(self):
        # Keep the subreaper setting local to the helper.
        subprocess.run([sys.executable, __file__], check=True, timeout=12)

    def test_peer_mismatch_sends_nothing(self):
        with socket.socket(socket.AF_UNIX) as server, tempfile.TemporaryDirectory() as tmp:
            path = tmp + "/sock"
            server.bind(path)
            server.listen()
            self.assertEqual(guard._quit_session(path, os.getpid() + 1), "PEER_MISMATCH")
            with server.accept()[0] as peer:
                self.assertEqual(peer.recv(32), b"")

    def test_diagnostic_identity_and_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "summary"
            responses = {n: dict(ok=True, state_id=3, request_id=n) for n in NODES}
            row = dict(run_id="x", phase="INITIAL_WAIT", responses=responses)
            data = dict(schema=SCHEMA, run_id="x", mode="persistent", status="FAIL", rounds=[row])
            for state, key in [(3, "all_active"), (2, "complete_non_active"), (None, "incomplete")]:
                responses[NODES[0]].update(ok=state is not None, state_id=state)
                path.write_text(json.dumps(data))
                result = diagnose_failure(path, "x")
                self.assertEqual(result["counts"][key], 1)
                self.assertEqual(result["benchmark"], "UNAVAILABLE")
                self.assertEqual(diagnose_failure(path, "other")["get_state"], "INVALID")
            row["run_id"] = "foreign"
            path.write_text(json.dumps(data))
            self.assertNotIn("counts", diagnose_failure(path, "x"))
            path.write_text("{")
            self.assertEqual(diagnose_failure(path, "x")["get_state"], "INVALID")

    @unittest.skipUnless(os.getenv("TAG_CH2_ISOLATED_JAZZY") == "1", "isolated Jazzy only")
    def test_shutdown_scope(self):
        import e1_control_session as ctl
        from rclpy.executors import ExternalShutdownException
        from rclpy.impl.implementation_singleton import rclpy_implementation as impl
        timer = "failed to create timer: the given context is not valid"
        for exc, active, propagate in [(ExternalShutdownException(), False, False),
                                       (ExternalShutdownException(), True, True),
                                       (impl.RCLError(timer), False, False),
                                       (impl.RCLError(timer), True, True),
                                       (impl.RCLError("other"), False, True),
                                       (RuntimeError("unrelated"), False, True)]:
            with tempfile.TemporaryDirectory() as tmp, patch.object(ctl, "ControlSession") as factory, \
                    patch.object(ctl, "rclpy") as ros, patch.object(
                        sys, "argv", ["control", "--serve", "--socket", tmp + "/sock"]):
                ros.ok.return_value = active
                session = factory.return_value
                session.serve.side_effect = exc
                if propagate:
                    with self.assertRaises(type(exc)):
                        ctl.main()
                else:
                    self.assertEqual(ctl.main(), 0)
                session.server.close.assert_called_once()
                session.node.destroy_node.assert_called_once()
                ros.try_shutdown.assert_called_once()
                ros.shutdown.assert_not_called()


if __name__ == "__main__":
    t = unittest.TestCase()
    t.assertEqual(ctypes.CDLL(None).prctl(36, 1, 0, 0, 0), 0)
    worker = """import os, signal, sys, time
signal.signal(2, signal.SIG_IGN)
signal.signal(15, signal.SIG_IGN)
print(os.getpid(), flush=True)
time.sleep(float(sys.argv[1]))
"""
    for delay, expected in [(0.6, True), (2, False)]:
        cmd = 'trap "exit 0" INT TERM; "$1" -c "$2" "$3" & wait'
        events = []
        with subprocess.Popen(["bash", "-c", cmd, "test", sys.executable, worker, str(delay)],
                              start_new_session=True, stdout=subprocess.PIPE) as leader:
            pid = int(leader.stdout.readline())
            identity = guard.capture_group(leader.pid)
            t.assertEqual(identity["ppid"], os.getpid())
            result = guard.bounded_terminate(identity, .15, trace=lambda event, **kw:
                                             events.append(dict(event=event, **kw)))
            leader.wait(2)
            t.assertEqual(result, expected)
            t.assertEqual([e["action"] for e in events if e["event"] == "AFTER"], ["SIGINT"])
            lost = next(e for e in events if e["event"] == "LEADER_GONE")
            t.assertTrue(any(m["pid"] == pid and m["sid"] == m["pgid"] == leader.pid
                             and m["start_ticks"] > 0 for m in lost["members"]))
            t.assertEqual(events[-1]["event"], "DRAINED" if expected else "MEMBERS_REMAIN")
            t.assertEqual(os.waitpid(pid, 0), (pid, 0))
            t.assertFalse(guard._group_alive(leader.pid))
