#!/usr/bin/env python3
"""Controlled Jazzy ROS test: real lifecycle GetState services drive the production gate."""
import argparse, os, signal, subprocess, sys, tempfile, time
from pathlib import Path

SERVICES = ("/planner_server/get_state", "/controller_server/get_state", "/bt_navigator/get_state")

def server(state, sequence=None, delay=0.0):
    import rclpy
    from lifecycle_msgs.srv import GetState
    from rclpy.node import Node
    rclpy.init(); node = Node("controlled_lifecycle_server")
    current = {"state": state, "index": 0}
    def advance():
        if sequence and current["index"] + 1 < len(sequence):
            current["index"] += 1; current["state"] = sequence[current["index"]]
    if sequence: node.create_timer(2.0, advance)
    def callback(_request, response):
        if delay: time.sleep(delay)
        response.current_state.id = current["state"]
        response.current_state.label = {1: "unconfigured", 2: "inactive", 3: "active"}.get(current["state"], "unknown")
        return response
    handles = [node.create_service(GetState, name, callback) for name in SERVICES]
    try:
        rclpy.spin(node)
    except Exception as exc:
        if type(exc).__name__ != "ExternalShutdownException":
            raise
    finally:
        for h in handles: node.destroy_service(h)
        node.destroy_node()
        if rclpy.ok(): rclpy.shutdown()

def run_case(state, expected):
    with tempfile.TemporaryDirectory(prefix="tag_ch2_gate_ros_") as d:
        server_proc = subprocess.Popen([sys.executable, __file__, "--server", str(state)])
        try:
            time.sleep(2.0)
            result = subprocess.run([sys.executable, "persistent_lifecycle_gate.py", "--run-id", "controlled", "--output", f"{d}/events.jsonl", "--summary", f"{d}/summary.json", "--initial-deadline-s", "8", "--final-deadline-s", "3", "--request-timeout-s", "0.8"], text=True)
            if result.returncode != expected: raise AssertionError(f"state={state} rc={result.returncode} expected={expected}")
        finally:
            server_proc.terminate(); server_proc.wait(timeout=5)

def run_transition_case(sequence):
    import rclpy
    from lifecycle_msgs.srv import GetState
    from rclpy.node import Node
    with tempfile.TemporaryDirectory(prefix="tag_ch2_gate_transition_"):
        server_proc = subprocess.Popen([sys.executable, __file__, "--server-sequence", ",".join(map(str, sequence))])
        try:
            time.sleep(0.5); rclpy.init(); node=Node("transition_client"); client=node.create_client(GetState, "/planner_server/get_state"); observed=[]
            for _ in sequence:
                self_deadline=time.monotonic()+3
                while not client.wait_for_service(timeout_sec=0.1) and time.monotonic()<self_deadline: pass
                future=client.call_async(GetState.Request()); deadline=time.monotonic()+2
                while not future.done() and time.monotonic()<deadline: rclpy.spin_once(node, timeout_sec=0.05)
                observed.append(int(future.result().current_state.id)); time.sleep(2.05)
            node.destroy_client(client); node.destroy_node(); rclpy.shutdown()
            if observed != list(sequence): raise AssertionError(f"observed={observed} expected={sequence}")
        finally:
            server_proc.terminate(); server_proc.wait(timeout=5)

def run_timeout_case():
    with tempfile.TemporaryDirectory(prefix="tag_ch2_gate_timeout_") as d:
        server_proc = subprocess.Popen([sys.executable, __file__, "--server-delay", "2.0"])
        try:
            time.sleep(2.0)
            result = subprocess.run([sys.executable, "persistent_lifecycle_gate.py", "--run-id", "timeout", "--output", f"{d}/events.jsonl", "--summary", f"{d}/summary.json", "--initial-deadline-s", "3", "--final-deadline-s", "1", "--request-timeout-s", "0.2"], text=True)
            if result.returncode == 0: raise AssertionError("delayed services unexpectedly passed")
            if "REQUEST_TIMEOUT" not in Path(f"{d}/events.jsonl").read_text(): raise AssertionError("timeout evidence missing")
        finally:
            server_proc.terminate(); server_proc.wait(timeout=5)

def main():
    p=argparse.ArgumentParser(); p.add_argument("--server", type=int); p.add_argument("--server-sequence"); p.add_argument("--server-delay", type=float); args=p.parse_args()
    if args.server is not None: return server(args.server)
    if args.server_sequence: return server(int(args.server_sequence.split(',')[0]), [int(x) for x in args.server_sequence.split(',')])
    if args.server_delay is not None: return server(3, delay=args.server_delay)
    run_case(3, 0); run_case(2, 1); run_transition_case([1, 2, 3]); run_transition_case([3, 2]); run_timeout_case()
    print("controlled ROS lifecycle gate test: PASS")
    return 0

if __name__ == "__main__": raise SystemExit(main())
