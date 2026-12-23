#!/usr/bin/env python3
"""Controlled transport harness using the same production observer interface.

It deliberately uses synthetic normalized messages and never creates an
ActionClient or publishes to a real Nav2 endpoint.
"""
import json,tempfile,unittest
import os
from pathlib import Path
from scripts.e2.nav_stall_observer import PassiveObserver
CFG=json.loads((Path(__file__).with_name("nav_stall_observer_config_v1.json")).read_text())
class SyntheticTransportTest(unittest.TestCase):
 def test_normal_motion(self):
  o=PassiveObserver(tempfile.mkdtemp(),"synthetic-normal","ep",CFG);o.observe_clock(1_000_000_000);o.observe_odom({"position":{"x":0,"y":0,"z":0},"orientation":{"x":0,"y":0,"z":0,"w":1},"twist":{"linear_x":.2,"linear_y":0,"angular_z":0}});o.observe_velocity("upstream_velocity",{"linear_x":.2,"linear_y":0,"angular_z":0});o.observe_velocity("collision_monitor_output",{"linear_x":.2,"linear_y":0,"angular_z":0});self.assertTrue(o.close())
 def test_downstream_limited_and_odom_stall_proxy(self):
  o=PassiveObserver(tempfile.mkdtemp(),"synthetic-limit","ep",CFG,now_ns=0);o.observe_clock(0);o.observe_goal(1,{"frame_id":"map","position":{"x":2,"y":0},"orientation":{"x":0,"y":0,"z":0,"w":1}});o.observe_odom({"header_stamp_ns":0,"frame_id":"odom","position":{"x":0,"y":0,"z":0},"orientation":{"x":0,"y":0,"z":0,"w":1},"twist":{}});o.last_clock_ns=21_000_000_000;o.observe_odom({"header_stamp_ns":21_000_000_000,"frame_id":"odom","position":{"x":.01,"y":0,"z":0},"orientation":{"x":0,"y":0,"z":0,"w":1},"twist":{}});self.assertEqual(o.record_counts.get("stall_proxy_events.jsonl"),1);self.assertTrue(o.close())
 def test_time_and_source_anomaly(self):
  o=PassiveObserver(tempfile.mkdtemp(),"synthetic-anomaly","ep",CFG);o.observe_clock(5);self.assertFalse(o.observe_clock(4));o.observe_velocity("upstream_velocity",{"topic":"/same","header_stamp_ns":1,"linear_x":1,"linear_y":0,"angular_z":0});o.observe_velocity("collision_monitor_output",{"topic":"/same","header_stamp_ns":1,"linear_x":0,"linear_y":0,"angular_z":0});self.assertEqual(o.record_counts["velocity_upstream.jsonl"],1);self.assertEqual(o.record_counts["velocity_collision_output.jsonl"],1)
 def test_isolated_rclpy_transport(self):
  import rclpy
  from rclpy.node import Node
  from rosgraph_msgs.msg import Clock
  from nav_msgs.msg import Odometry
  os.environ.setdefault("ROS_DOMAIN_ID","42")
  rclpy.init(args=None);node=Node("synthetic_nav_stall_transport");o=PassiveObserver(tempfile.mkdtemp(),"ros-transport","ep",CFG)
  cp=node.create_publisher(Clock,"/synthetic_nav_stall/clock",10);op=node.create_publisher(Odometry,"/synthetic_nav_stall/odom",10)
  node.create_subscription(Clock,"/synthetic_nav_stall/clock",lambda m:o.observe_clock(m.clock.sec*1_000_000_000+m.clock.nanosec),10)
  def on_odom(m):
   o.observe_odom({"message_type":"nav_msgs/msg/Odometry","frame_id":m.header.frame_id,"child_frame_id":m.child_frame_id,"header_stamp_ns":m.header.stamp.sec*1_000_000_000+m.header.stamp.nanosec,"position":{"x":m.pose.pose.position.x,"y":m.pose.pose.position.y,"z":m.pose.pose.position.z},"orientation":{"x":m.pose.pose.orientation.x,"y":m.pose.pose.orientation.y,"z":m.pose.pose.orientation.z,"w":m.pose.pose.orientation.w},"twist":{"linear_x":m.twist.twist.linear.x,"linear_y":m.twist.twist.linear.y,"angular_z":m.twist.twist.angular.z}})
  node.create_subscription(Odometry,"/synthetic_nav_stall/odom",on_odom,10)
  for i in range(5):
   c=Clock();c.clock.sec=0;c.clock.nanosec=i*100_000_000;cp.publish(c);m=Odometry();m.header.frame_id="odom";m.pose.pose.orientation.w=1.0;m.pose.pose.position.x=i*.1;op.publish(m);rclpy.spin_once(node,timeout_sec=.05);rclpy.spin_once(node,timeout_sec=.05)
  self.assertGreaterEqual(o.record_counts.get("odom_pose.jsonl",0),1);o.close();node.destroy_node();rclpy.shutdown()
if __name__=="__main__":unittest.main()
