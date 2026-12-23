#!/usr/bin/env python3
"""Persistent ROS control client used by the E1 runner lifecycle."""
from __future__ import annotations

import argparse
import json
import os
import socket
import time
from pathlib import Path

import rclpy
from frontier_exploration_ros2.srv import ControlExploration
from std_msgs.msg import String


class ControlSession:
    def __init__(self, socket_path: Path, timeline: Path):
        self.socket_path = socket_path
        self.timeline_path = timeline
        self.last_state = None
        self.last_state_monotonic_ns = 0
        self.events = []
        self.node = rclpy.create_node("tag_ch2_e1_control_session")
        self.client = self.node.create_client(ControlExploration, "/control_exploration")
        self.node.create_subscription(String, "/explore/control_state", self._state_callback, 10)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass
        self.server.bind(str(socket_path))
        self.bound_socket = socket_path.lstat()
        self.server.listen(4)
        self.server.settimeout(0.1)

    def _record(self, kind: str, payload: dict) -> None:
        event = {"kind": kind, "monotonic_ns": time.monotonic_ns(), **payload}
        self.events.append(event)
        self.timeline_path.write_text(json.dumps({"events": self.events}, indent=2) + "\n")

    def _state_callback(self, message: String) -> None:
        try:
            state = json.loads(message.data)
        except json.JSONDecodeError:
            self._record("STATE_INVALID", {"raw": message.data})
            return
        self.last_state = state
        self.last_state_monotonic_ns = time.monotonic_ns()
        self._record("STATE", state)

    def _wait_service(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.client.wait_for_service(timeout_sec=0.2):
                return
            rclpy.spin_once(self.node, timeout_sec=0.05)
        raise TimeoutError("control service discovery timeout")

    def _call(self, action: int, timeout: float = 5.0) -> dict:
        self._wait_service(10.0)
        request = ControlExploration.Request()
        request.action = action
        request.delay_seconds = 0.0
        request.quit_after_stop = False
        sent_at = time.monotonic_ns()
        future = self.client.call_async(request)
        deadline = time.monotonic() + timeout
        while not future.done() and time.monotonic() < deadline:
            rclpy.spin_once(self.node, timeout_sec=0.05)
        if not future.done():
            self._record("SERVICE_TIMEOUT", {"action": action, "sent_monotonic_ns": sent_at})
            raise TimeoutError("control service response timeout")
        response = future.result()
        result = {
            "accepted": bool(response.accepted),
            "scheduled": bool(response.scheduled),
            "state_code": int(response.state),
            "message": response.message,
            "sent_monotonic_ns": sent_at,
            "response_monotonic_ns": time.monotonic_ns(),
        }
        self._record("START_RESPONSE" if action == ControlExploration.Request.ACTION_START else "STOP_RESPONSE", result)
        return result

    def _wait_idle(self, timeout: float = 30.0, since_monotonic_ns: int = 0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if (self.last_state and self.last_state.get("state") == "idle" and
                    self.last_state_monotonic_ns > since_monotonic_ns):
                result = {"confirmed": True, "state": self.last_state, "confirmed_monotonic_ns": time.monotonic_ns()}
                self._record("IDLE_CONFIRMED", result)
                return result
            rclpy.spin_once(self.node, timeout_sec=0.05)
        self._record("IDLE_UNCONFIRMED", {"reason": "state topic timeout"})
        return {"confirmed": False, "reason": "state topic timeout"}

    def serve(self) -> int:
        self._record("SESSION_STARTED", {"pid": os.getpid()})
        while rclpy.ok():
            try:
                connection, _ = self.server.accept()
            except socket.timeout:
                rclpy.spin_once(self.node, timeout_sec=0.05)
                continue
            with connection:
                command = connection.recv(128).decode().strip().upper()
                try:
                    if command == "START":
                        response = self._call(ControlExploration.Request.ACTION_START)
                        result = {"ok": response["accepted"] and not response["scheduled"], "response": response}
                    elif command == "STOP":
                        response = self._call(ControlExploration.Request.ACTION_STOP)
                        idle = self._wait_idle(30.0, response["sent_monotonic_ns"]) if response["accepted"] and not response["scheduled"] else {"confirmed": False, "reason": "stop not accepted immediately"}
                        result = {"ok": response["accepted"] and not response["scheduled"] and idle["confirmed"], "response": response, "idle": idle}
                    elif command == "STATE":
                        result = {"ok": self.last_state is not None, "state": self.last_state}
                    elif command == "QUIT":
                        result = {"ok": True}
                        connection.sendall((json.dumps(result) + "\n").encode())
                        return 0
                    else:
                        result = {"ok": False, "error": "unknown command"}
                except Exception as exc:  # bounded protocol error is recorded and returned
                    self._record("COMMAND_ERROR", {"command": command, "error": str(exc)})
                    result = {"ok": False, "error": str(exc)}
                connection.sendall((json.dumps(result) + "\n").encode())
        return 0


def request(socket_path: Path, command: str) -> int:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        # The Explorer service may spend up to 30 s confirming an idle state
        # after STOP. Keep the client timeout above that server-side bound so
        # a valid STOP response cannot be misclassified as a transport timeout.
        client.settimeout(45.0)
        client.connect(str(socket_path))
        client.sendall((command + "\n").encode())
        result = json.loads(client.recv(65536).decode())
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("ok") else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--timeline", type=Path)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("command", nargs="?", choices=("START", "STOP", "STATE", "QUIT"))
    args = parser.parse_args()
    if args.serve:
        from rclpy.executors import ExternalShutdownException
        from rclpy.impl.implementation_singleton import rclpy_implementation

        rclpy.init()
        session = ControlSession(args.socket, args.timeline or args.socket.with_suffix(".json"))
        try:
            return session.serve()
        except KeyboardInterrupt:
            # SIGINT may interrupt accept() before rclpy invalidates its context.
            return 0
        except ExternalShutdownException:
            if rclpy.ok():
                raise
            return 0
        except rclpy_implementation.RCLError as exc:
            # Jazzy may invalidate a timer while the executor is waking up.
            if rclpy.ok() or "failed to create timer: the given context is not valid" not in str(exc):
                raise
            return 0
        finally:
            session.server.close()
            try:
                session.node.destroy_node()
            finally:
                rclpy.try_shutdown()
                try:
                    if os.path.samestat(args.socket.lstat(), session.bound_socket):
                        args.socket.unlink()
                except FileNotFoundError:
                    pass
    if not args.command:
        parser.error("command is required unless --serve is given")
    return request(args.socket, args.command)


if __name__ == "__main__":
    raise SystemExit(main())
