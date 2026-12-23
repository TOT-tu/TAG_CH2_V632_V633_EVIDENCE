#!/usr/bin/env python3
"""Read-only persistent lifecycle service probe used as a diagnostic side channel."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any


SERVICES = {
    "/planner_server": "/planner_server/get_state",
    "/controller_server": "/controller_server/get_state",
    "/bt_navigator": "/bt_navigator/get_state",
}


def wall_time() -> float:
    return time.time()


def mono_ns() -> int:
    return time.monotonic_ns()


def state_label(state_id: int | None) -> str | None:
    return {
        0: "unknown", 1: "unconfigured", 2: "inactive", 3: "active",
        4: "finalized", 10: "configuring", 11: "cleaningup",
        12: "shuttingdown", 13: "activating", 14: "deactivating",
    }.get(state_id)


@dataclass
class Pending:
    request_id: str
    sent_wall: float
    sent_mono: int
    discovery_ms: float | None
    timeout_recorded: bool = False


class ProbeLedger:
    """Bounded event ledger shared by ROS runtime and offline substitute tests."""

    def __init__(self, path: Path, run_id: str, process_id: int | None = None,
                 rmw: str | None = None):
        self.path = path
        self.run_id = run_id
        self.process_id = process_id or os.getpid()
        self.rmw = rmw
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, *, node_name: str, service_name: str, request_id: str,
              sent_wall: float, sent_mono: int, service_discovered: bool,
              discovery_ms: float | None, response_received: bool,
              state_id: int | None, elapsed_ms: float, timeout: bool = False,
              late: bool = False, exception: str | None = None) -> None:
        row: dict[str, Any] = {
            "run_id": self.run_id, "process_id": self.process_id,
            "node_name": node_name, "service_name": service_name,
            "request_id": request_id, "request_sent_wall_time": sent_wall,
            "request_sent_monotonic_ns": sent_mono,
            "service_discovered": service_discovered,
            "service_discovery_elapsed_ms": discovery_ms,
            "response_received": response_received,
            "response_wall_time": wall_time() if response_received else None,
            "response_monotonic_ns": mono_ns() if response_received else None,
            "response_state_id": state_id if response_received else None,
            "response_state_label": state_label(state_id) if response_received else None,
            "request_elapsed_ms": elapsed_ms, "request_timeout": timeout,
            "late_response": late, "exception_type": exception,
            "rmw_implementation": self.rmw,
        }
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, sort_keys=True) + "\n")


def run_self_test() -> int:
    """Exercise all state classes without ROS or a live service graph."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="tag_ch2_probe_") as directory:
        ledger = ProbeLedger(Path(directory) / "probe.jsonl", "self-test", rmw="TEST_RMW")
        sent = mono_ns(); now = wall_time()
        cases = [
            ("available", True, True, 3, False, False, None),
            ("not_available", False, False, None, True, False, None),
            ("inactive", True, True, 2, False, False, None),
            ("late", True, True, 3, False, True, None),
            ("exception", True, False, None, False, False, "ServiceException"),
            ("shutdown", False, False, None, False, False, "ClientShutdown"),
        ]
        for name, discovered, received, state, timeout, late, exception in cases:
            ledger.write(node_name=name, service_name=SERVICES["/planner_server"],
                         request_id=str(uuid.uuid4()), sent_wall=now,
                         sent_mono=sent, service_discovered=discovered,
                         discovery_ms=1.0 if discovered else None,
                         response_received=received, state_id=state,
                         elapsed_ms=3000.0 if timeout else 4.0,
                         timeout=timeout, late=late, exception=exception)
        rows = [json.loads(line) for line in (Path(directory) / "probe.jsonl").read_text().splitlines()]
        assert len(rows) == len(cases)
        assert rows[0]["response_state_label"] == "active"
        assert rows[2]["response_state_label"] == "inactive"
        assert rows[1]["response_state_id"] is None and rows[1]["request_timeout"]
        assert rows[3]["late_response"] is True
        assert rows[4]["exception_type"] == "ServiceException"
        assert rows[5]["exception_type"] == "ClientShutdown"
    print("persistent lifecycle probe self-test: PASS")
    return 0


def run_ros(args: argparse.Namespace) -> int:
    try:
        import rclpy
        from lifecycle_msgs.srv import GetState
        from rclpy.node import Node
        from rclpy.executors import ExternalShutdownException
    except Exception as error:
        print(f"PERSISTENT_PROBE_FAILED: {type(error).__name__}: {error}", file=sys.stderr)
        return 2

    try:
        rmw = rclpy.get_rmw_implementation_identifier()
    except Exception:
        rmw = os.environ.get("RMW_IMPLEMENTATION")
    status = Path(args.status)
    status.write_text(json.dumps({"schema": "tag_ch2_persistent_lifecycle_probe_status_v1",
                                  "run_id": args.run_id, "process_id": os.getpid(),
                                  "status": "STARTING", "rmw_implementation": rmw,
                                  "started_wall_time": wall_time()}, indent=2) + "\n")
    rclpy.init(args=None)
    node = Node("tag_ch2_lifecycle_service_probe")
    ledger = ProbeLedger(Path(args.output), args.run_id, os.getpid(), rmw)
    clients = {node_name: node.create_client(GetState, service)
               for node_name, service in SERVICES.items()}
    pending: dict[str, tuple[Any, Pending]] = {}
    last_sent: dict[str, float] = {name: 0.0 for name in SERVICES}
    started = time.monotonic()
    status.write_text(json.dumps({"schema": "tag_ch2_persistent_lifecycle_probe_status_v1",
                                  "run_id": args.run_id, "process_id": os.getpid(),
                                  "status": "RUNNING", "rmw_implementation": rmw,
                                  "started_wall_time": wall_time()}, indent=2) + "\n")
    termination = "STOPPED_GRACEFULLY"
    shutdown_called = False
    try:
        while time.monotonic() - started < args.duration_s:
            now = time.monotonic()
            for node_name, client in clients.items():
                if node_name in pending:
                    future, request = pending[node_name]
                    elapsed = (mono_ns() - request.sent_mono) / 1e6
                    if not future.done() and not request.timeout_recorded and elapsed >= args.request_timeout_s * 1000:
                        request.timeout_recorded = True
                        ledger.write(node_name=node_name, service_name=SERVICES[node_name],
                                     request_id=request.request_id, sent_wall=request.sent_wall,
                                     sent_mono=request.sent_mono, service_discovered=True,
                                     discovery_ms=request.discovery_ms, response_received=False,
                                     state_id=None, elapsed_ms=elapsed, timeout=True)
                    if future.done():
                        try:
                            response = future.result()
                            late = request.timeout_recorded
                            ledger.write(node_name=node_name, service_name=SERVICES[node_name],
                                         request_id=request.request_id, sent_wall=request.sent_wall,
                                         sent_mono=request.sent_mono, service_discovered=True,
                                         discovery_ms=request.discovery_ms, response_received=True,
                                         state_id=int(response.current_state.id),
                                         elapsed_ms=elapsed, late=late)
                        except Exception as error:
                            ledger.write(node_name=node_name, service_name=SERVICES[node_name],
                                         request_id=request.request_id, sent_wall=request.sent_wall,
                                         sent_mono=request.sent_mono, service_discovered=True,
                                         discovery_ms=request.discovery_ms, response_received=False,
                                         state_id=None, elapsed_ms=elapsed, late=request.timeout_recorded,
                                         exception=type(error).__name__)
                        del pending[node_name]
                    continue
                if now - last_sent[node_name] < args.interval_s:
                    continue
                last_sent[node_name] = now
                discovered = client.wait_for_service(timeout_sec=0.0)
                sent_wall = wall_time(); sent_mono = mono_ns(); request_id = str(uuid.uuid4())
                if not discovered:
                    ledger.write(node_name=node_name, service_name=SERVICES[node_name],
                                 request_id=request_id, sent_wall=sent_wall, sent_mono=sent_mono,
                                 service_discovered=False, discovery_ms=None, response_received=False,
                                 state_id=None, elapsed_ms=0.0, exception="SERVICE_NOT_AVAILABLE")
                    continue
                future = client.call_async(GetState.Request())
                pending[node_name] = (future, Pending(request_id, sent_wall, sent_mono, 0.0))
            try:
                rclpy.spin_once(node, timeout_sec=0.1)
            except ExternalShutdownException:
                termination = "TERMINATED_BY_SUPERVISOR"
                break
            except KeyboardInterrupt:
                termination = "TERMINATED_BY_SUPERVISOR"
                break
    except KeyboardInterrupt:
        termination = "TERMINATED_BY_SUPERVISOR"
    except Exception as error:
        termination = "PROBE_FAILED"
        print(f"PERSISTENT_PROBE_FAILED: {type(error).__name__}: {error}", file=sys.stderr)
    finally:
        for client in clients.values():
            node.destroy_client(client)
        node.destroy_node()
        try:
            if rclpy.ok():
                rclpy.shutdown()
                shutdown_called = True
        except Exception as error:
            termination = "PROBE_FAILED"
            print(f"PERSISTENT_PROBE_SHUTDOWN_FAILED: {type(error).__name__}: {error}", file=sys.stderr)
        status.write_text(json.dumps({"schema": "tag_ch2_persistent_lifecycle_probe_status_v1",
                                      "run_id": args.run_id, "process_id": os.getpid(),
                                      "status": termination, "rmw_implementation": rmw,
                                      "shutdown_called": shutdown_called,
                                      "stopped_wall_time": wall_time()}, indent=2) + "\n")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--run-id", default="diagnostic")
    parser.add_argument("--output", default="persistent_lifecycle_probe.jsonl")
    parser.add_argument("--status", default="persistent_probe_status.json")
    parser.add_argument("--duration-s", type=float, default=260.0)
    parser.add_argument("--interval-s", type=float, default=3.0)
    parser.add_argument("--request-timeout-s", type=float, default=2.5)
    args = parser.parse_args()
    return run_self_test() if args.self_test else run_ros(args)


if __name__ == "__main__":
    raise SystemExit(main())
