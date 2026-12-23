#!/usr/bin/env python3
import json, tempfile, unittest
from pathlib import Path
from scripts.e2.nav_stall_observer import PassiveObserver, validate_config

CFG=json.loads((Path(__file__).with_name("nav_stall_observer_config_v1.json")).read_text())
def odom(t,x=0.0):
    return {"header_stamp_ns":t,"frame_id":"odom","position":{"x":x,"y":0,"z":0},"orientation":{"x":0,"y":0,"z":0,"w":1},"twist":{"linear_x":0,"linear_y":0,"angular_z":0}}

class ObserverTest(unittest.TestCase):
    def test_snapshot_stream_boundaries(self):
        config = Path(__file__).with_name("nav_stall_observer_bookstore_velocity_v1.json")
        for base in (CFG, json.loads(config.read_text())):
            self.assertEqual(base["limits"]["max_costmap_snapshots_per_episode"], 128)
            self.assertEqual(base["limits"]["max_costmap_bytes_per_episode"], 40 * 1024**2)
            for goals, stall, byte_limit, expected in (
                (128, False, None, 128), (129, False, None, 128),
                (64, True, None, 128), (2, False, 50_000, 1),
            ):
                with self.subTest(goals=goals, config=base["topics"]), tempfile.TemporaryDirectory() as root:
                    cfg = json.loads(json.dumps(base))
                    if byte_limit:
                        cfg["limits"]["max_costmap_bytes_per_episode"] = byte_limit
                    observer = PassiveObserver(root, "run", "ep", validate_config(cfg))
                    size = 120
                    self.assertTrue(observer.cache_costmap({
                        "width": size, "height": size, "resolution": .05,
                        "origin_pose": {}, "data": [0] * size**2}))
                    wanted = []
                    for i in range(goals):
                        stamp = (1 + i * 30) * 10**9
                        observer.observe_clock(stamp)
                        observer.observe_odom(odom(stamp))
                        uid = f"{i+1:032x}"
                        observer.observe_status(i, "ACCEPTED", uid)
                        observer.observe_status(i, "EXECUTING", uid)
                        wanted.append((uid, "GOAL_ACTIVE"))
                        if stall:
                            for offset in (21, 22):
                                now = stamp + offset * 10**9
                                observer.observe_clock(now)
                                observer.observe_odom(odom(now))
                            wanted.append((uid, "FIRST_STALL_PROXY"))
                        observer.observe_status(i, "SUCCEEDED", uid)
                    self.assertEqual(observer.close(), len(wanted) == expected)
                    path = Path(root) / "costmap_snapshots/snapshot.jsonl"
                    rows = [json.loads(line) for line in path.read_text().splitlines()]
                    self.assertEqual([(r["goal_uuid"], r["snapshot_reason"]) for r in rows],
                                     wanted[:expected])
                    status = json.loads((Path(root) / "observer_status.json").read_text())
                    self.assertTrue(status["flush_complete"])
                    self.assertEqual(status["truncation_reasons"],
                                     [] if len(wanted) == expected else ["COSTMAP_RECORDING_TRUNCATED"])

    def test_bookstore_config_roles_types_and_invalid_type_rejection(self):
        bookstore=json.loads((Path(__file__).with_name("nav_stall_observer_bookstore_velocity_v1.json")).read_text())
        self.assertIs(validate_config(bookstore), bookstore)
        topics=bookstore["topics"]
        self.assertEqual((topics["upstream_velocity"], topics["collision_monitor_input"], topics["collision_monitor_output"]), ("/cmd_vel_nav", "/cmd_vel_smoothed", "/cmd_vel"))
        self.assertEqual(len({topics["upstream_velocity"], topics["collision_monitor_input"], topics["collision_monitor_output"]}), 3)
        bad=json.loads(json.dumps(bookstore)); bad["topic_message_types"]["collision_monitor_output"]="geometry_msgs/msg/TwistStamped"
        with self.assertRaises(ValueError): validate_config(bad)
        self.assertIs(validate_config(CFG), CFG)

    def make(self): return PassiveObserver(tempfile.mkdtemp(),"run-1","ep-1",CFG,now_ns=1_000_000_000)
    def test_valid_odom_yaw_and_invalid_orientation(self):
        o=self.make(); self.assertTrue(o.observe_clock(1_000_000_000)); self.assertTrue(o.observe_odom(odom(1_000_000_000))); bad=odom(1_100_000_000); bad["orientation"]["x"]=float("nan"); self.assertTrue(o.observe_odom(bad)); self.assertEqual(o.invalid_count,1)
    def test_clock_regression_and_stall_proxy_bounded(self):
        o=self.make(); o.observe_clock(1_000_000_000); o.observe_odom(odom(1_000_000_000)); o.observe_goal(1,{"frame_id":"map"}); o.last_clock_ns=25_000_000_000; o.observe_odom(odom(25_000_000_000,.01)); self.assertEqual(o.record_counts.get("stall_proxy_events.jsonl"),1); self.assertFalse(o.observe_clock(20_000_000_000)); self.assertFalse(o.clock_valid)
    def test_velocity_sources_not_duplicated_and_goal_status_feedback(self):
        o=self.make(); o.observe_velocity("upstream_velocity",{"topic":"/upstream","header_stamp_ns":1,"linear_x":1,"linear_y":0,"angular_z":0}); o.observe_velocity("collision_monitor_output",{"topic":"/downstream","header_stamp_ns":2,"linear_x":0,"linear_y":0,"angular_z":0}); o.observe_goal(2,{"frame_id":"map"}); o.observe_feedback(2,{"distance_remaining":.2,"header_stamp_ns":3}); o.observe_status(2,"GOAL_EXECUTING"); self.assertEqual(o.record_counts["velocity_upstream.jsonl"],1); self.assertEqual(o.record_counts["velocity_collision_output.jsonl"],1)

    def test_velocity_roles_share_rate_but_sample_independently(self):
        o=self.make()
        for i in range(20):
            stamp=i*20_000_000
            o.observe_velocity("upstream_velocity",{"header_stamp_ns":stamp,"linear_x":.4,"linear_y":0,"angular_z":0})
            o.observe_velocity("collision_monitor_input",{"header_stamp_ns":stamp,"linear_x":.3,"linear_y":0,"angular_z":0})
            o.observe_velocity("collision_monitor_output",{"header_stamp_ns":stamp,"linear_x":.1,"linear_y":0,"angular_z":0})
        for name in ("velocity_upstream.jsonl","velocity_collision_input.jsonl","velocity_collision_output.jsonl"):
            self.assertGreater(o.record_counts.get(name,0),0)
            self.assertLessEqual(o.record_counts[name],5)
    def test_costmap_limit_and_shutdown(self):
        cfg=json.loads(json.dumps(CFG)); cfg["limits"]["max_costmap_snapshots_per_episode"]=1; o=PassiveObserver(tempfile.mkdtemp(),"r","e",cfg); msg={"width":1,"height":1,"resolution":.05,"origin_pose":{},"data":[0]}; self.assertTrue(o.observe_costmap(msg)); self.assertFalse(o.observe_costmap(msg)); self.assertFalse(o.close()); self.assertTrue(json.loads((o.output/"observer_shutdown.json").read_text())["truncated"])
    def test_unknown_pose_not_claimed_and_reproducible(self):
        o=self.make(); o.observe_goal(3,{"frame_id":"map"}); rec=json.loads((Path(o.output)/"goal_dispatch_records.jsonl").read_text().splitlines()[0]); self.assertIsNone(rec["goal_uuid"]); self.assertEqual(rec["dispatch_id"],3)
    def test_terminal_closes_goal_and_late_feedback_isolated(self):
        o=self.make(); o.observe_goal(1,{"frame_id":"map"},"old"); o.observe_status(1,"GOAL_CANCELED","old"); o.observe_feedback(1,{"distance_remaining":9,"header_stamp_ns":1},"old"); o.observe_goal(2,{"frame_id":"map"}); self.assertNotIn("uuid:old",o.active_goals); self.assertEqual(o.active_goals["dispatch:2"]["stall_events"],0); last=json.loads((Path(o.output)/"navigate_feedback.jsonl").read_text().splitlines()[-1]); self.assertEqual(last["payload"]["association_status"],"LATE_FEEDBACK_AFTER_TERMINAL")
    def test_output_budget_and_nonfinite_preservation(self):
        cfg=json.loads(json.dumps(CFG)); cfg["limits"]["max_output_bytes"]=500; o=PassiveObserver(tempfile.mkdtemp(),"r","e",cfg); o.observe_odom(odom(1)); bad=odom(2); bad["orientation"]["x"]=float("inf"); o.observe_odom(bad); self.assertTrue(o.truncated or o.total_bytes<=500)
    def test_performance_ten_hz_bounded(self):
        o=self.make();
        for i in range(100): o.observe_clock(i*100_000_000); o.observe_odom(odom(i*100_000_000,i*.01))
        self.assertLessEqual(o.total_bytes,100*1024*1024); self.assertGreater(len(o.callback_samples_ms),0)
    def test_sampling_and_terminal_events_are_enforced(self):
        o=self.make()
        for i in range(50): o.observe_odom(odom(i*20_000_000,0.01*i))
        self.assertLessEqual(o.record_counts.get("odom_pose.jsonl",0),11)
        o.observe_goal(4,{"frame_id":"map"}); o.observe_status(4,"GOAL_EXECUTING"); o.observe_status(4,"GOAL_ABORTED")
        for i in range(50): o.observe_feedback(4,{"header_stamp_ns":i*50_000_000,"distance_remaining":1})
        self.assertLessEqual(o.record_counts.get("navigate_feedback.jsonl",0),14)
        self.assertIn("dispatch:4",o.terminal_goals); self.assertNotIn("dispatch:4",o.active_goals)
    def test_status_creates_uuid_goal_and_event_snapshots(self):
        o=self.make(); msg={"topic":"/local_costmap/costmap","frame_id":"map","header_stamp_ns":1,"resolution":.05,"width":1,"height":1,"origin_pose":{},"data":[0]}; o.cache_costmap(msg); uuid="aa"*16; o.observe_status(None,"EXECUTING",uuid); self.assertIn("uuid:"+uuid,o.active_goals); self.assertEqual(o.record_counts.get("costmap_snapshots/snapshot.jsonl"),1); o.observe_status(None,"EXECUTING",uuid); self.assertEqual(o.record_counts.get("costmap_snapshots/snapshot.jsonl"),1); o.observe_status(None,"ABORTED",uuid); self.assertNotIn("uuid:"+uuid,o.active_goals); o.observe_status(None,"EXECUTING",uuid); self.assertNotIn("uuid:"+uuid,o.active_goals)
    def test_costmap_cache_replaces_without_pre_goal_snapshots(self):
        o=self.make(); msg={"topic":"/local_costmap/costmap","frame_id":"map","header_stamp_ns":1,"resolution":.05,"width":1,"height":1,"origin_pose":{},"data":[0]}; [o.cache_costmap(dict(msg,header_stamp_ns=i)) for i in range(100)]; self.assertEqual(o.snapshot_count,0); self.assertEqual(o.latest_costmap["header_stamp_ns"],99)

if __name__=="__main__": unittest.main()
