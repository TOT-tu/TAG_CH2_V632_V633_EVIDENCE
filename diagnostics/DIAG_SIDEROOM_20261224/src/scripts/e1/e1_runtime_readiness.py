#!/usr/bin/env python3
"""Read-only pre-Start readiness gate for the E1 controlled runtime."""
from __future__ import annotations

import argparse
import json
import math
import os
from functools import partial
import time
from pathlib import Path


ACTIVE = 3


def atomic_json(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def valid_sample(key, msg):
    if key == "scan":
        return sum(math.isfinite(x) and msg.range_min <= x <= msg.range_max for x in msg.ranges)
    if key == "global_raw":
        w, h = msg.metadata.size_x, msg.metadata.size_y
    else:
        w, h = msg.info.width, msg.info.height
    return len(msg.data) if len(msg.data) == w * h else 0


def fresh(sample, now, ros):
    return bool(sample and sample["valid"] and ros and sample["stamp"] > 0
                and 0 <= now - sample["received"] <= 3_000_000_000
                and 0 <= ros - sample["stamp"] <= 3_000_000_000)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timeout-s", type=float, default=180.0)
    parser.add_argument("--stable-output", type=Path)
    args = parser.parse_args()

    import rclpy
    from lifecycle_msgs.srv import GetState
    from nav2_msgs.action import ComputePathToPose, NavigateToPose
    from nav_msgs.msg import OccupancyGrid
    from rclpy.action import ActionClient
    from rclpy.time import Time
    from rosgraph_msgs.msg import Clock
    from tf2_ros import Buffer, TransformListener

    rclpy.init(args=None)
    node = rclpy.create_node("tag_ch2_e1_readiness_guard")
    counts = {"occupancy": 0, "global_costmap": 0, "local_costmap": 0}
    clock = {"first": None, "last": None, "last_advance_steady_ns": None}
    from nav2_msgs.msg import Costmap
    from sensor_msgs.msg import LaserScan
    from rclpy.qos import qos_profile_sensor_data
    samples = {}

    def receive(key, msg):
        stamp = msg.header.stamp
        counts[key] += 1
        samples[key] = {"received": time.monotonic_ns(), "valid": valid_sample(key, msg),
                        "stamp": stamp.sec * 1_000_000_000 + stamp.nanosec}

    for key, kind, topic in (
        ("occupancy", OccupancyGrid, "/map"),
        ("global_costmap", OccupancyGrid, "/global_costmap/costmap"),
        ("local_costmap", OccupancyGrid, "/local_costmap/costmap"),
        ("global_raw", Costmap, "/global_costmap/costmap_raw"),
        ("scan", LaserScan, "/scan"),
    ):
        counts[key] = 0
        node.create_subscription(kind, topic, partial(receive, key),
                                 qos_profile_sensor_data if key == "scan" else 10)

    def observe_clock(message: Clock) -> None:
        value = message.clock.sec * 1_000_000_000 + message.clock.nanosec
        if clock["first"] is None:
            clock["first"] = value
        if clock["last"] is not None and value > clock["last"]:
            clock["last_advance_steady_ns"] = time.monotonic_ns()
        clock["last"] = value

    node.create_subscription(Clock, "/clock", observe_clock, 10)
    navigate = ActionClient(node, NavigateToPose, "/navigate_to_pose")
    planner = ActionClient(node, ComputePathToPose, "/compute_path_to_pose")
    lifecycle = {
        name: node.create_client(GetState, f"/{name}/get_state")
        for name in ("slam_toolbox", "planner_server", "controller_server", "bt_navigator")
    }

    def sample(output, timeout):
        started = time.monotonic_ns()
        states = dict.fromkeys(lifecycle)
        active_requests = {}
        counts.update(dict.fromkeys(counts, 0))
        samples.clear()
        clock.update(first=None, last=None, last_advance_steady_ns=None)
        tf_buffer = Buffer()
        listener = TransformListener(tf_buffer, node, spin_thread=False)
        try:
            return collect(output, timeout, started, states, active_requests, tf_buffer)
        finally:
            listener.unregister()

    def collect(output, timeout, started, states, active_requests, tf_buffer):
        deadline = time.monotonic() + timeout
        result = {}
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.05)
            for name, client in lifecycle.items():
                if states[name] == ACTIVE or not client.service_is_ready():
                    continue
                sent = time.time_ns()
                future = client.call_async(GetState.Request())
                rclpy.spin_until_future_complete(node, future, timeout_sec=1.0)
                if future.done() and future.result() is not None:
                    states[name] = int(future.result().current_state.id)
                    if states[name] == ACTIVE:
                        active_requests[name] = sent
                elif not future.done():
                    client.remove_pending_request(future)
            transforms = {}
            for key, target, source in (
                ("map_to_odom", "map", "odom"),
                ("odom_to_base", "odom", "base_footprint"),
                ("map_to_base", "map", "base_footprint"),
            ):
                try:
                    tf_buffer.lookup_transform(target, source, Time())
                    transforms[key] = True
                except Exception:
                    transforms[key] = False
            clock_fresh = (
                clock["last_advance_steady_ns"] is not None and
                time.monotonic_ns() - clock["last_advance_steady_ns"] <= 2_000_000_000)
            result = {
                "schema": "tag_ch2_e1_runtime_readiness_v1",
                "lifecycle_states": states,
                "guard_pid": os.getpid(),
                "phase_started_ns": started,
                "active_request_wall_ns": active_requests,
                "message_counts": counts,
                "clock_first_ns": clock["first"],
                "clock_last_ns": clock["last"],
                "clock_advancing": bool(
                    clock_fresh and clock["first"] is not None and clock["last"] > clock["first"]),
                "transforms": transforms,
                "compute_path_to_pose_ready": planner.server_is_ready(),
                "navigate_to_pose_ready": navigate.server_is_ready(),
                "planner_goal_submission_count": 0,
                "navigate_goal_submission_count": 0,
            }
            failures = []
            failures += [f"{name.upper()}_NOT_ACTIVE" for name, state in states.items() if state != ACTIVE]
            failures += [f"{name.upper()}_MISSING" for name, count in counts.items() if count <= 0]
            now = time.monotonic_ns()
            result["samples"] = samples
            result["checked_ns"] = now
            failures += [key.upper() + "_STALE_OR_INVALID" for key in counts
                         if not fresh(samples.get(key), now, clock["last"])]
            if not result["clock_advancing"]:
                failures.append("CLOCK_NOT_ADVANCING")
            failures += [f"TF_{name.upper()}_MISSING" for name, ready in transforms.items() if not ready]
            if not result["compute_path_to_pose_ready"]:
                failures.append("COMPUTE_PATH_TO_POSE_NOT_READY")
            if not result["navigate_to_pose_ready"]:
                failures.append("NAVIGATE_TO_POSE_NOT_READY")
            result["failures"] = failures
            result["status"] = "PASS" if not failures else "WAITING"
            if not failures:
                atomic_json(output, result)
                print("E1_RUNTIME_READINESS_PASS")
                return 0
        result["status"] = "FAIL"
        atomic_json(output, result)
        print("E1_RUNTIME_READINESS_FAIL: " + ",".join(result.get("failures", [])))
        return 1

    try:
        rc = sample(args.output, args.timeout_s)
        if rc or not args.stable_output:
            return rc
        # Service clients survive the gap. Drain subscriptions without retaining
        # any readiness result, transform or sensor sample for the next phase.
        resume = time.monotonic() + 10.0
        while time.monotonic() < resume:
            rclpy.spin_once(node, timeout_sec=0.05)
        return sample(args.stable_output, 30.0)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
