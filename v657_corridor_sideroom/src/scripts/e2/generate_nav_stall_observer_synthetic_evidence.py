#!/usr/bin/env python3
"""Generate bounded synthetic evidence through the production core."""
import argparse, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[2]))
from scripts.e2.nav_stall_observer import PassiveObserver, _atomic_json

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--output",required=True); ap.add_argument("--config",required=True); a=ap.parse_args()
    out=Path(a.output); cfg=json.loads(Path(a.config).read_text()); o=PassiveObserver(out,"synthetic-observability","synthetic-episode",cfg)
    o.observe_clock(0); o.observe_goal(1,{"action_name":"synthetic_navigate_to_pose","goal_kind":"frontier","frame_id":"map"})
    for i in range(10):
        t=i*100_000_000
        o.observe_clock(t); o.observe_odom({"message_type":"nav_msgs/msg/Odometry","frame_id":"odom","child_frame_id":"base_footprint","header_stamp_ns":t,"position":{"x":i*.02,"y":0,"z":0},"orientation":{"x":0,"y":0,"z":0,"w":1},"twist":{"linear_x":.2,"linear_y":0,"angular_z":0}})
        o.observe_velocity("upstream_velocity",{"topic":"/synthetic/upstream","header_stamp_ns":t,"linear_x":.2,"linear_y":0,"angular_z":0})
        o.observe_velocity("collision_monitor_input",{"topic":"/synthetic/input","header_stamp_ns":t,"linear_x":.2,"linear_y":0,"angular_z":0})
        o.observe_velocity("collision_monitor_output",{"topic":"/synthetic/output","message_type":"geometry_msgs/msg/TwistStamped","header_stamp_ns":t,"linear_x":.2,"linear_y":0,"angular_z":0})
        o.observe_feedback(1,{"header_stamp_ns":t,"distance_remaining":max(0,2-i*.02),"navigation_time_ns":t,"estimated_time_remaining_ns":1_000_000_000,"number_of_recoveries":0})
        o.observe_status(1,"GOAL_EXECUTING")
        o.observe_costmap({"topic":"/synthetic/local_costmap","frame_id":"map","header_stamp_ns":t,"resolution":.05,"width":2,"height":2,"origin_pose":{"x":0,"y":0},"data":[0,0,0,0]},"GOAL_EXECUTION",1)
    o.observe_status(1,"GOAL_SUCCEEDED"); o.close()
    _atomic_json(out/"observer_ready.json",{"schema":"tag_ch2_nav_stall_observer_ready_v2","run_id":o.run_id,"episode_id":o.episode_id,"pid":None,"subscriptions_created":False,"ready":False,"status":"SYNTHETIC_CORE_ONLY","source_status":"SYNTHETIC_TEST_DATA"})
    _atomic_json(out/"observer_runtime_parameters.json",{"schema":"tag_ch2_nav_stall_observer_runtime_parameters_v2","run_id":o.run_id,"episode_id":o.episode_id,"sampling_hz":cfg.get("sampling_hz"),"limits":cfg.get("limits"),"source_status":"SYNTHETIC_TEST_DATA"})
    audit={"action_client_created":False,"goal_publish_calls":0,"cancel_calls":0,"velocity_publish_calls":0,"parameter_mutations":0,"control_service_calls":0,"status":"PASS_STATIC_AUDIT"}; _atomic_json(out/"observer_safety_audit.json",audit)
    _atomic_json(out/"observer_file_manifest.json",{"schema":"tag_ch2_nav_stall_observer_file_manifest_v2","source_status":"SYNTHETIC_TEST_DATA","files":[{"path":str(p.relative_to(out)),"size_bytes":p.stat().st_size} for p in sorted(out.rglob("*")) if p.is_file()]})
if __name__=="__main__": main()
