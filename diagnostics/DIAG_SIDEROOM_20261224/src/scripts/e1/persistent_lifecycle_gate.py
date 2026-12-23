#!/usr/bin/env python3
"""Production lifecycle gate using one long-lived rclpy node and fresh rounds."""
from __future__ import annotations
import argparse, json, os, signal, sys, time, uuid
from pathlib import Path

NODES = {
    "/planner_server": "/planner_server/get_state",
    "/controller_server": "/controller_server/get_state",
    "/bt_navigator": "/bt_navigator/get_state",
}
ACTIVE = 3

def make_phase_deadline(clock, limit):
    """Return a phase-local monotonic start/deadline pair."""
    started = clock()
    return started, started + limit

def make_request_deadline(clock, request_timeout, phase_deadline):
    return min(clock() + request_timeout, phase_deadline)

def record(path, value):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(value, sort_keys=True) + "\n")

def evaluate_round(responses):
    """A round passes only when all three fresh responses are ACTIVE."""
    if set(responses) != set(NODES):
        return False
    return all(item.get("ok") and item.get("state_id") == ACTIVE for item in responses.values())

def self_test():
    cases = [
        ({n: {"ok": True, "state_id": 3} for n in NODES}, True),
        ({**{n: {"ok": True, "state_id": 3} for n in NODES}, "/planner_server": {"ok": True, "state_id": 2}}, False),
        ({"/planner_server": {"ok": True, "state_id": 3}, "/controller_server": {"ok": False, "reason": "REQUEST_TIMEOUT"}, "/bt_navigator": {"ok": True, "state_id": 3}}, False),
        ({"/planner_server": {"ok": False, "reason": "SERVICE_NOT_AVAILABLE"}, "/controller_server": {"ok": True, "state_id": 3}, "/bt_navigator": {"ok": True, "state_id": 3}}, False),
    ]
    assert [evaluate_round(x) for x, _ in cases] == [expected for _, expected in cases]
    # Old ACTIVE cannot be combined with a new round.
    assert not evaluate_round({"/planner_server": {"ok": False, "reason": "SERVICE_NOT_AVAILABLE"}, "/controller_server": {"ok": True, "state_id": 3}, "/bt_navigator": {"ok": True, "state_id": 3}})
    print("persistent lifecycle gate self-test: PASS")
    return 0

def run_ros(args):
    try:
        import rclpy
        from lifecycle_msgs.srv import GetState
        from rclpy.node import Node
        from rclpy.executors import ExternalShutdownException
    except Exception as exc:
        print(f"PERSISTENT_GATE_FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    stop = False
    def on_signal(_sig, _frame):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGTERM, on_signal); signal.signal(signal.SIGINT, on_signal)
    out = Path(args.output); out.parent.mkdir(parents=True, exist_ok=True)
    summary = {"schema": "tag_ch2_persistent_lifecycle_gate_v1", "run_id": args.run_id,
               "status": "RUNNING", "mode": "persistent", "nodes": list(NODES),
               "rounds": [], "initial_deadline_s": args.initial_deadline_s,
               "final_deadline_s": args.final_deadline_s, "request_timeout_s": args.request_timeout_s}
    rclpy.init(args=None); context = rclpy.get_default_context(); node = Node("tag_ch2_lifecycle_gate")
    clients = {n: node.create_client(GetState, srv) for n, srv in NODES.items()}
    first_active = None; first_active_mono_ns = None
    def round_query(index, phase, phase_deadline):
        nonlocal stop
        responses = {}; futures = {}; sent = time.monotonic(); rid = str(uuid.uuid4())
        for n, client in clients.items():
            if not client.wait_for_service(timeout_sec=0.0):
                responses[n] = {"ok": False, "reason": "SERVICE_NOT_AVAILABLE", "request_id": rid}
                continue
            try:
                futures[n] = (client.call_async(GetState.Request()), rid, time.monotonic())
            except Exception as exc:
                responses[n] = {"ok": False, "reason": "EXCEPTION", "exception": type(exc).__name__, "request_id": rid}
        request_deadline = min(sent + args.request_timeout_s, phase_deadline)
        while futures and time.monotonic() < request_deadline:
            if stop: break
            try: rclpy.spin_once(node, timeout_sec=0.05)
            except ExternalShutdownException: stop = True; break
            for n, (future, request_id, sent_at) in list(futures.items()):
                if not future.done(): continue
                try:
                    resp = future.result(); responses[n] = {"ok": True, "state_id": int(resp.current_state.id), "state_label": resp.current_state.label, "request_id": request_id, "elapsed_ms": (time.monotonic()-sent_at)*1000}
                except Exception as exc:
                    responses[n] = {"ok": False, "reason": "EXCEPTION", "exception": type(exc).__name__, "request_id": request_id}
                del futures[n]
        for n, (future, request_id, _sent_at) in list(futures.items()):
            responses[n] = {"ok": False, "reason": "REQUEST_TIMEOUT", "request_id": request_id}
            remove_pending = getattr(clients[n], "remove_pending_request", None)
            if remove_pending is not None:
                try:
                    remove_pending(future)
                except Exception:
                    pass
            try:
                future.cancel()
            except Exception:
                pass
        passed = evaluate_round(responses)
        event = {"run_id": args.run_id, "verification_round_id": f"{phase}-{index}-{uuid.uuid4()}", "phase": phase, "index": index, "responses": responses, "passed": passed, "recorded_wall_time": time.time()}
        record(out, event); summary["rounds"].append(event)
        return passed
    try:
        for phase, limit in (("INITIAL_WAIT", args.initial_deadline_s), ("FINAL_CONFIRMATION", args.final_deadline_s)):
            phase_start, phase_deadline = make_phase_deadline(time.monotonic, limit); phase_pass = False; index = 0
            while not stop and time.monotonic() < phase_deadline:
                pgid_alive = False
                if args.benchmark_pgid:
                    for proc in Path("/proc").iterdir():
                        if proc.name.isdigit():
                            try:
                                if os.getpgid(int(proc.name)) == args.benchmark_pgid:
                                    pgid_alive = True; break
                            except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
                                pass
                if args.benchmark_pid and not Path(f"/proc/{args.benchmark_pid}").exists() and not pgid_alive:
                    summary["benchmark_alive"] = False; break
                if round_query(index, phase, phase_deadline):
                    phase_pass = True
                    if first_active is None:
                        first_active = time.time(); first_active_mono_ns = time.monotonic_ns()
                    break
                index += 1; time.sleep(1)
            summary.setdefault("phase_results", {})[phase] = phase_pass
            if not phase_pass or stop: summary["status"] = "FAIL"; break
        else: summary["status"] = "PASS"
    finally:
        for c in clients.values(): node.destroy_client(c)
        node.destroy_node()
        try:
            if context.ok(): rclpy.shutdown(context=context)
        except Exception:
            summary["shutdown_error"] = True
        summary["first_all_active_wall_epoch_s"] = first_active
        summary["first_all_active_monotonic_ns"] = first_active_mono_ns
        summary["ended_wall_time"] = time.time()
        summary["status"] = summary.get("status", "UNKNOWN_TERMINATION") if not stop else "TERMINATED_BY_SUPERVISOR"
        Path(args.summary).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return 0 if summary["status"] == "PASS" else 1

def main():
    p = argparse.ArgumentParser(); p.add_argument("--self-test", action="store_true"); p.add_argument("--run-id", default="lifecycle-gate"); p.add_argument("--output", default="persistent_lifecycle_gate.jsonl"); p.add_argument("--summary", default="persistent_lifecycle_gate_summary.json"); p.add_argument("--initial-deadline-s", type=float, default=180); p.add_argument("--final-deadline-s", type=float, default=30); p.add_argument("--request-timeout-s", type=float, default=3); p.add_argument("--benchmark-pid", type=int); p.add_argument("--benchmark-pgid", type=int); a=p.parse_args(); return self_test() if a.self_test else run_ros(a)

if __name__ == "__main__": raise SystemExit(main())
