#!/usr/bin/env python3
"""Controlled Jazzy ROS transport test for the production metric collector."""
import json
import sys
import tempfile
import math
from pathlib import Path

import rclpy
from nav_msgs.msg import Odometry
from rosgraph_msgs.msg import Clock
from std_msgs.msg import String
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
from rclpy.executors import SingleThreadedExecutor

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/e2"))
from collect_episode_metrics import Collector  # noqa: E402


def boundary(episode, seq, name, stamp_ns, **extra):
    value = {"schema": "tag_ch2_episode_boundary_event_v1", "episode_id": episode,
             "event_seq": seq, "event": name, "clock_domain": "ROS_SIM_TIME",
             "sim_time_ns": stamp_ns, "dispatch_id": None, "goal_uuid": None,
             "terminal_status": None}
    value.update(extra)
    return json.dumps(value)


class SyntheticPublisher(Node):
    def __init__(self, episode):
        super().__init__("tag_ch2_metric_transport_fixture")
        qos = QoSProfile(depth=32, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.event_pub = self.create_publisher(String, "/explore/episode_boundary_event", qos)
        self.clock_pub = self.create_publisher(Clock, "/clock", 512)
        self.odom_pub = self.create_publisher(Odometry, "/odom", 512)
        self.episode = episode
        self.step = 0

    def publish_all(self, pump=None):
        # Samples bracket 10, 110 and 135 seconds with <=0.50 s gaps.
        def distance_at(t):
            return 0.24 * (t - 9.75)
        for stamp_s in (9.75, 10.25, 109.75, 110.25, 134.75, 135.25):
            x = distance_at(stamp_s)
            stamp_ns = int(stamp_s * 1e9)
            clock = Clock(); clock.clock.sec = int(stamp_s); clock.clock.nanosec = int((stamp_s % 1) * 1e9)
            self.clock_pub.publish(clock)
            odom = Odometry(); odom.header.stamp.sec = int(stamp_s); odom.header.stamp.nanosec = int((stamp_s % 1) * 1e9)
            odom.header.frame_id = "odom"; odom.pose.pose.position.x = x
            self.odom_pub.publish(odom)
            if pump:
                pump()
    def publish_events(self):
        for seq, name, stamp in ((1, "EXPLORATION_STARTED", 10), (2, "FRONTIER_EXHAUSTED", 110), (3, "RETURN_SUCCEEDED", 135)):
            message = String()
            extra = {"dispatch_id": 7, "goal_uuid": "a" * 32, "terminal_status": 4} if seq == 3 else {}
            message.data = boundary(self.episode, seq, name, stamp * 1_000_000_000, **extra)
            self.event_pub.publish(message)


def main():
    episode = "ROS-TRANSPORT-TEST-01"
    output = Path(tempfile.mkdtemp(prefix="tag_ch2_metric_transport_"))
    rclpy.init()
    collector = Collector(str(output), 0.01, episode, 0.50, 0.25, max_integration_gap_s=120.0)
    publisher = SyntheticPublisher(episode)
    executor = SingleThreadedExecutor(); executor.add_node(collector); executor.add_node(publisher)
    for _ in range(20):
        executor.spin_once(timeout_sec=0.05)
    invalid_clock = Clock(); invalid_clock.clock.sec = 0; publisher.clock_pub.publish(invalid_clock)
    invalid_odom = Odometry(); invalid_odom.header.stamp.sec = 0; invalid_odom.header.frame_id = "odom"
    invalid_odom.pose.pose.position.x = float("nan"); publisher.odom_pub.publish(invalid_odom)
    for _ in range(5):
        executor.spin_once(timeout_sec=0.05)
    pre_ready = json.loads((output / "collector_ready.json").read_text())
    assert pre_ready["ready"] is False and pre_ready["sim_clock_ready"] is False and pre_ready["odometry_ready"] is False, pre_ready
    publisher.publish_all(lambda: executor.spin_once(timeout_sec=0.002))
    for _ in range(30):
        executor.spin_once(timeout_sec=0.05)
    publisher.publish_events()
    for _ in range(30):
        executor.spin_once(timeout_sec=0.05)
    collector.shutdown_observed = True
    collector.close_reason = "CONTROLLED_TEST_COMPLETE"
    collector.close()
    ready = json.loads((output / "collector_ready.json").read_text())
    assert ready["ready"] is True and ready["episode_id"] == episode, ready
    result = json.loads((output / "episode_interval_metrics.json").read_text())
    assert result["time_measurement_status"] == "PASS", result
    assert result["distance_measurement_status"] == "PASS", result
    assert result["total_time_s"] == 125.0, result
    assert result["total_distance_m"] == 30.0, result
    assert (output / "episode_boundary_events.jsonl").read_text().count("RETURN_SUCCEEDED") == 1
    print(json.dumps({"status": "PASS", "output": str(output), "metrics": result,
                      "collector_ready": ready}, sort_keys=True))
    publisher.destroy_node(); collector.destroy_node(); rclpy.shutdown()


if __name__ == "__main__":
    main()
