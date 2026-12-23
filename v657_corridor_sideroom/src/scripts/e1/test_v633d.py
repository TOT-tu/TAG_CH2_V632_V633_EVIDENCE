"""V6.33D Linux process tests, no simulator or navigation."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import runtime_guards as guard
from prestart_parameter_gate import compare_parameters, expected_parameters

HERE = Path(__file__).resolve().parent
CONFIG = HERE.parent / "e2"


class IsolationTests(unittest.TestCase):
    def test_native_contract(self):
        yaml = CONFIG / "config/original_mrtsp_explorer.yaml"

        def specs(path):
            return expected_parameters("ORIGINAL_MRTSP", path, CONFIG / "e2_pilot_configuration.json",
                                       "a"*40, "D", "/tmp/D")["/frontier_explorer"]

        key = "tag_ch2_selection_strategy"
        expected = specs(yaml)
        values = {p.name: (p.ros_type, p.value) for p in expected}
        self.assertEqual(values[key][1], "original_mrtsp")
        wrong = "FULL_PLANCOST_DA_DIRECTION_V1"
        values[key] = (values[key][0], wrong)
        failed = [p["name"] for p in compare_parameters(expected, values) if p["status"] != "PASS"]
        self.assertEqual(failed, [key])
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "params.yaml"
            for value, reason in (("", "MISSING"), (key + ": " + wrong, "MISMATCH")):
                path.write_text(yaml.read_text().replace(key + ": original_mrtsp", value))
                with self.assertRaisesRegex(ValueError, "CONTRACT_" + reason + ":ORIGINAL_MRTSP:" + key):
                    specs(path)

    def test_transition(self):
        old = dict(pid=141, pgid=98, sid=98, state="D", exe="/usr/bin/setsid", start_ticks=154965)
        ready = dict(old, pgid=141, sid=141, exe="/usr/bin/python3.12")
        with patch.object(guard, "proc_start_ticks", return_value=154965), patch.object(
                guard, "process_identity", side_effect=[old, dict(old, pgid=141, sid=141), ready, ready]):
            self.assertEqual(guard.capture_group(141), ready)
        with patch.object(guard, "proc_start_ticks", return_value=154965), patch.object(
                guard, "process_identity", return_value=old):
            with self.assertRaisesRegex(ValueError, "not confirmed"):
                guard.capture_group(141, .04)

    def test_signal_safety(self):
        with subprocess.Popen(["sleep", "4"], start_new_session=True) as child:
            try:
                item = guard.capture_group(child.pid)
                with patch.object(os, "killpg") as send, patch.object(os, "kill") as single:
                    for delta in (dict(pid=0), dict(pgid=0), dict(sid=0), dict(ppid=9999999), dict(exe="setsid"),
                                  dict(pgid=os.getpgrp()), dict(start_ticks=0), dict(exe="/wrong"),
                                  dict(pid=141, pgid=98, exe="/usr/bin/setsid", start_ticks=154965)):
                        with self.assertRaises(ValueError):
                            guard.bounded_terminate(dict(item, **delta), 0)
                    with patch.object(guard, "process_identity", side_effect=ProcessLookupError):
                        self.assertFalse(guard.bounded_terminate(item, 0))
                    send.assert_not_called()
                    single.assert_not_called()
                    with patch.object(guard, "process_identity", side_effect=[item, dict(item, sid=0)]):
                        with self.assertRaisesRegex(ValueError, "identity changed"):
                            guard.bounded_terminate(item, 0)
                    send.assert_called_once_with(child.pid, guard.signal.SIGINT)
            finally:
                child.kill()

    def test_kill_escalation(self):
        program = ("import signal,time;signal.signal(2,signal.SIG_IGN);"
                   "signal.signal(15,signal.SIG_IGN);print('ok',flush=True);time.sleep(5)")
        with subprocess.Popen([sys.executable, "-c", program], start_new_session=True,
                              stdout=subprocess.PIPE) as child:
            self.assertEqual(child.stdout.readline(), b"ok\n")
            self.assertTrue(guard.bounded_terminate(guard.capture_group(child.pid), .05))
            self.assertEqual(child.wait(1), -9)

    @unittest.skipUnless(os.getenv("TAG_CH2_ISOLATED_JAZZY") == "1", "isolated Jazzy only")
    def test_bridge_before_group(self):
        self.runner_case("bridge")

    def test_bridge_selection_and_timeout(self):
        exe = "/opt/ros/jazzy/lib/ros_gz_bridge/parameter_bridge"
        one = dict(pid=102, sid=100, pgid=100, state="S", start_ticks=15)
        for members in ([dict(one, sid=101)], [dict(one, start_ticks=5)],
                        [one, dict(one, pid=103)], [one]):
            events = []
            with patch.object(guard, "_members", return_value=members), patch.object(
                    os, "readlink", return_value=exe), patch.object(
                    signal, "pidfd_send_signal") as send, patch.object(guard.select, "poll") as poll:
                poll.return_value.poll.return_value = []
                guard._stop_bridge(100, {102: (9, 15), 103: (8, 15)},
                                   lambda event, **kw: events.append(event))
                if members == [one]:
                    send.assert_called_once_with(9, signal.SIGINT)
                    self.assertEqual(events, ["BRIDGE_SIGINT", "BRIDGE_TIMEOUT"])
                else:
                    send.assert_not_called()
                    self.assertEqual(events, ["BRIDGE_SKIPPED"])

    def test_owned_benchmark_orphan(self):
        self.runner_case("orphan")

    def test_full_prestart_abort(self):
        self.runner_case("full")

    def test_unknown_member_refuses_signal(self):
        for key in ("pid", "start_ticks", "sid", "pgid"):
            row = dict(pid=102, start_ticks=15, sid=100, pgid=100, state="S")
            row[key] += 1
            with patch.object(guard, "_members", return_value=[row]), patch.object(
                    signal, "pidfd_send_signal") as send:
                with self.assertRaisesRegex(ValueError, "unverified"):
                    guard._signal_pinned(100, {102: (7, 15)}, signal.SIGKILL)
                send.assert_not_called()

    def test_runner_lifecycle_exit(self):
        self.runner_case("valid")

    def test_runner_refuses_bad_control_and_still_cleans_probe(self):
        self.runner_case("invalid")

    @unittest.skipUnless(os.getenv("TAG_CH2_ISOLATED_JAZZY") == "1", "isolated Jazzy only")
    def test_real_quit_after_gate_failure(self):
        self.runner_case("real")

    def test_stop_precedes_quit(self):
        self.runner_case("idle")
        self.runner_case("noidle")

    def runner_case(self, case):
        # Fake external checkout, ROS setup, socket server, benchmark and readiness.
        # Run the unmodified shell, real capture/termination CLI, trap and audit writers.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            env = root / "fixture"
            env.write_text(r"""
source() { [[ "$1" == /opt/ros/jazzy/setup.bash ]] || builtin source "$@"; }
git() { if [[ "$*" == *rev-parse* ]]; then printf '%040d\n' 1; fi; }
python3() {
  if [[ "$1" == */runtime_guards.py && "$2" == validate-manifest ]]; then return 0; fi
  if [[ "$1" == */persistent_lifecycle_gate.py ]]; then
    if [[ "$CASE" == invalid ]]; then
      sed -i 's/"pgid": [0-9]*/"pgid": 0/' "$OUTPUT_DIRECTORY/control_session_identity.json"
    fi
    if [[ "$CASE" == idle || "$CASE" == noidle ]]; then
      # Inject only prior Start history and external control client behavior.
      START_REQUEST_STATE=SENT_CONFIRMED
      control_request() { echo "$1" >> "$OUTPUT_DIRECTORY/order"; [[ "$CASE" == idle ]]; }
    fi
    echo 'failed to send response to /planner_server/change_state (timeout)' >> "$OUTPUT_DIRECTORY/benchmark.log"
    return 37
  fi
  command python3 "$@"
}
setsid() {
  if [[ "$1" == /opt/benchmark_ws/launch.sh && "$CASE" == bridge ]]; then
    exec setsid python3 -c 'import signal, subprocess, time
signal.signal(2,signal.SIG_DFL)
child=subprocess.Popen(["/opt/ros/jazzy/lib/ros_gz_bridge/parameter_bridge","/probe@std_msgs/msg/String@gz.msgs.StringMsg"])
child.wait()
time.sleep(10)'
  fi
  if [[ "$1" == /opt/benchmark_ws/launch.sh && "$CASE" == orphan ]]; then
    exec setsid bash -c 'trap "exit 0" INT TERM; (trap "" INT TERM; exec sleep 20) & wait'
  fi
  if [[ "$1" == /opt/benchmark_ws/launch.sh || "$2" == */persistent_lifecycle_probe.py ]]; then
    exec setsid python3 -c 'import signal,time;signal.signal(2,signal.SIG_DFL);time.sleep(10)'
  fi
  [[ "$2" == */e1_control_session.py ]] || exit 91
  if [[ "$CASE" == real ]]; then exec setsid "$@"; fi
  if [[ "$CASE" == idle || "$CASE" == noidle ]]; then
    exec setsid python3 -c 'import socket,sys,signal
signal.signal(2,signal.SIG_DFL)
s=socket.socket(socket.AF_UNIX)
s.bind(sys.argv[1])
s.listen()
c,_=s.accept()
with open(sys.argv[2],"a") as f: print(c.recv(100).decode().strip(),file=f)
c.sendall(b"{\"ok\":true}")' "$5" "$OUTPUT_DIRECTORY/order"
  fi
  exec setsid python3 -c 'import socket,signal,time,sys;signal.signal(2,signal.SIG_DFL);s=socket.socket(socket.AF_UNIX);s.bind(sys.argv[1]);time.sleep(1 if sys.argv[2]=="invalid" else 30)' "$5" "$CASE"
}
""")
            sock = Path("/tmp/tag_ch2_e1_control_" + root.name + ".sock")
            try:
                result = subprocess.run(["bash", str(HERE / "run_e1_online.sh"), "--bookstore",
                                         "--readiness-only", "--enable-lifecycle-probe", "--source-revision", "1".zfill(40),
                                         "--deployment-manifest", "fixture", "--params-file", "fixture",
                                         "--output", tmp, "--algorithm-id",
                                         *(["FULL_PLANCOST_DA_DIRECTION_V1"] if case == "full"
                                           else ["ORIGINAL_MRTSP", "--skip-tag-ch2"])],
                                        env=dict(os.environ, BASH_ENV=str(env), CASE=case, TAG_CH2_SOURCE_CHECKOUT=tmp,
                                                 TAG_CH2_ALGORITHM_CHECKOUT=tmp, E2_EPISODE_ID=root.name),
                                        capture_output=True, text=True, timeout=25, start_new_session=True)
                self.assertEqual(result.returncode, 37, result.stderr)
                summary = (root / "process_cleanup_summary.txt").read_text()
                if case in ("idle", "noidle"):
                    self.assertEqual((root / "order").read_text().splitlines(),
                                     ["STOP", "QUIT"] if case == "idle" else ["STOP"])
                    expected = "CONFIRMED" if case == "idle" else "APPLICATION_STOP_UNCONFIRMED"
                    self.assertIn("application_stop=" + expected, summary)
                else:
                    self.assertIn("start_request_state=NOT_SENT", summary)
                    self.assertIn("application_stop=NOT_RUN", summary)
                def rows(name):
                    return [json.loads(line) for line in (root / name).read_text().splitlines()]
                events = rows("runner_exit_diagnostics.jsonl")
                failure = next(e for e in events if e["command_category"] == "lifecycle_gate_failed")
                self.assertEqual(failure["lifecycle_state_source"], "PERSISTENT_GET_STATE")
                self.assertEqual(failure["lifecycle_gate_result"], "FAIL")
                diagnosis = json.loads((root / "nav2_startup_failure.json").read_text())
                self.assertEqual(diagnosis["get_state"], "UNAVAILABLE")
                self.assertEqual(diagnosis["change_state_send_timeouts"][0]["service"],
                                 "/planner_server/change_state")
                trace = rows("process_cleanup_trace.jsonl")
                actions = [(r["action"], r["result"]) for r in trace if r["event"] == "AFTER"
                           and r["identity_file"] == "control_session_identity.json"]
                if case in ("real", "idle"):
                    self.assertEqual(actions, [("QUIT", "ACK")])
                    if case == "real":
                        self.assertFalse(sock.exists())
                        self.assertNotIn("Traceback", (root / "control_session.log").read_text())
                elif case == "invalid":
                    self.assertFalse(actions)
                elif case == "noidle":
                    self.assertEqual(actions, [("SIGINT", "SENT")])
                else:
                    self.assertEqual(actions, [("QUIT", "ConnectionRefusedError"), ("SIGINT", "SENT")])
                index = json.loads((root / "critical_evidence_index.json").read_text())
                self.assertIn("process_cleanup_summary.txt", index["files"])
                if case in ("idle", "noidle"):
                    self.assertIn("runtime_stop_trigger.json", index["missing_required_files"])
                else:
                    self.assertEqual(index["stage_aborted"], "PRE_START_LIFECYCLE_FAIL")
                    self.assertNotIn("runtime_stop_trigger.json", index["required_files"])
                    self.assertIn("persistent_lifecycle_gate_summary.json", index["missing_required_files"])
                    self.assertIn("oracle_cleanup=NOT_APPLICABLE", summary)
                    for role in ("explorer_process", "explorer_launch", "metrics_collector", "nav_stall_observer"):
                        self.assertIn("cleanup_" + role + "=NOT_APPLICABLE", summary)
                if case == "bridge":
                    events = [r for r in trace if r["identity_file"] == "benchmark_process_identity.json"]
                    self.assertEqual([r["event"] for r in events],
                                     ["BEFORE", "PINNED", "BRIDGE_SIGINT", "BRIDGE_EXITED", "AFTER", "EMPTY"])
                    self.assertIn(events[2]["target"], events[1]["pids"])
                    self.assertEqual(events[2]["target"], events[3]["target"])
                    self.assertEqual(events[4]["action"], "SIGINT")
                    self.assertIn("signal_handler", (root / "benchmark.log").read_text())
                if case == "orphan":
                    residual = [r for r in trace if r["event"] == "PIDFD_SENT"]
                    self.assertEqual(residual[-1]["action"], "SIGKILL")
                    self.assertEqual(len(residual[-1]["pids"]), 1)
                    self.assertTrue(any(r["event"] == "DRAINED" for r in trace))
                for file in ("nav2_startup_failure.json", "process_cleanup_trace.jsonl"):
                    self.assertIn(file, index["files"])
                for role in ("control_session", "benchmark_process", "persistent_probe"):
                    item = json.loads((root / (role + "_identity.json")).read_text())
                    self.assertEqual(item["pid"], item["sid"])
                    if case == "invalid" and role == "control_session":
                        self.assertEqual(item["pgid"], 0)
                        self.assertIn("unsafe saved process group", summary)
                        self.assertIn("cleanup_control_session=CLEANUP_UNCONFIRMED", summary)
                        continue
                    self.assertEqual(item["pid"], item["pgid"])
                    self.assertFalse(guard._group_alive(item["pid"]))
                    self.assertIn("cleanup_" + role + "=CONFIRMED", summary)
                self.assertIn("cleanup_tag_ch2_launch=NOT_APPLICABLE", summary)
            finally:
                sock.unlink(missing_ok=True)
