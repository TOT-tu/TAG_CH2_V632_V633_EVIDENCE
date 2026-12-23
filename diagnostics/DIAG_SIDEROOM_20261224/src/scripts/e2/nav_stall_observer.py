#!/usr/bin/env python3
"""Passive ROS observer used by E1/E2 diagnostics.

The observer creates subscriptions only; it never creates an ActionClient,
publishes a command, sends/cancels a goal, or calls a control service.
"""
from __future__ import annotations
import argparse, hashlib, json, math, os, signal, time
from collections import OrderedDict
from pathlib import Path

SCHEMA = "tag_ch2_nav_stall_observation_v2"
TERMINAL = {"SUCCEEDED", "ABORTED", "CANCELED", "CANCELLED", "REJECTED"}

def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)

class PassiveObserver:
    def __init__(self, output, run_id, episode_id, config=None, now_ns=None):
        self.output=Path(output); self.output.mkdir(parents=True,exist_ok=True)
        self.run_id,self.episode_id=str(run_id),str(episode_id); self.cfg=config or {}; self.limits=self.cfg.get("limits",{}); self.sampling=self.cfg.get("sampling_hz",{})
        self.max_bytes=int(self.limits.get("max_output_bytes",100*1024*1024)); self.max_costmap_bytes=int(self.limits.get("max_costmap_bytes_per_episode",40*1024*1024)); self.max_high_rate_bytes=int(self.limits.get("max_high_rate_bytes",50*1024*1024)); self.max_metadata_bytes=int(self.limits.get("max_metadata_bytes",10*1024*1024))
        self.started_ns=now_ns or time.monotonic_ns(); self.seq=0; self.total_bytes=0; self.category_bytes={"high_rate":0,"costmap":0,"metadata":0}; self.record_counts={}; self.dropped_count=0; self.invalid_count=0; self.truncated=False; self.truncation_reasons=[]; self.costmap_truncated=False
        self.last_clock_ns=None; self.clock_valid=False; self.last_clock_receive_ns=None; self.last_odom_receive_ns=None; self.last_odom=None; self.active_goals={}; self.terminal_goals=OrderedDict(); self.max_terminal_goals=256; self.snapshot_count=0; self.costmap_bytes=0; self.files={}; self.shutdown=False; self.flush_complete=False; self.last_sample={}; self.callback_samples_ms=[]; self.flush_samples_ms=[]; self.queue_max=0; self.latest_costmap=None; self.goal_snapshot_keys=set(); self.stall_snapshot_keys=set()
    @staticmethod
    def _json_safe(v):
        if isinstance(v,float) and not math.isfinite(v): return "NaN" if math.isnan(v) else ("Infinity" if v>0 else "-Infinity")
        if isinstance(v,dict): return {k:PassiveObserver._json_safe(x) for k,x in v.items()}
        if isinstance(v,list): return [PassiveObserver._json_safe(x) for x in v]
        return v
    def _base(self,typ,source,topic,msg_type,frame="",stamp_ns=None):
        self.seq+=1; return {"schema":SCHEMA,"run_id":self.run_id,"episode_id":self.episode_id,"record_seq":self.seq,"record_type":typ,"source_node_or_component":source,"source_topic":topic,"message_type":msg_type,"frame_id":frame,"header_stamp_ns":stamp_ns,"latest_clock_ns":self.last_clock_ns,"receive_monotonic_ns":time.monotonic_ns(),"record_validity":"VALID","payload":{}}
    def _budget(self,c): return {"costmap":self.max_costmap_bytes,"high_rate":self.max_high_rate_bytes,"metadata":self.max_metadata_bytes}.get(c,self.max_metadata_bytes)
    def _append(self,name,record,category="metadata",event=False):
        raw=(json.dumps(self._json_safe(record),sort_keys=True,allow_nan=False)+"\n").encode()
        if self.total_bytes+len(raw)>self.max_bytes or self.category_bytes[category]+len(raw)>self._budget(category):
            self.dropped_count+=1
            reason="COSTMAP_RECORDING_TRUNCATED" if category=="costmap" else ("GLOBAL_OUTPUT_LIMIT" if self.total_bytes+len(raw)>self.max_bytes else f"{category.upper()}_BUDGET_EXHAUSTED")
            if reason not in self.truncation_reasons:self.truncation_reasons.append(reason)
            if category=="costmap":self.costmap_truncated=True
            elif self.total_bytes+len(raw)>self.max_bytes:self.truncated=True
            return False
        p=self.output/name;p.parent.mkdir(parents=True,exist_ok=True)
        with p.open("ab") as f:f.write(raw)
        self.total_bytes+=len(raw);self.category_bytes[category]+=len(raw);self.record_counts[name]=self.record_counts.get(name,0)+1;self.files[name]={"schema":SCHEMA,"source":category,"format":"jsonl"};return True
    def _allowed(self,source,stamp=None):
        configured = self.sampling.get(source)
        if configured is None and source.startswith("velocity:"):
            configured = self.sampling.get("velocity")
        hz=float(configured or 0)
        if hz<=0:return True
        now=stamp if stamp is not None else time.monotonic_ns();prev=self.last_sample.get(source)
        if prev is not None and now>=prev and now-prev<int(1e9/hz):return False
        self.last_sample[source]=now;return True
    def _measure(self,start):self.callback_samples_ms.append((time.perf_counter_ns()-start)/1e6)
    def observe_clock(self,clock_ns):
        st=time.perf_counter_ns();self.last_clock_receive_ns=time.monotonic_ns();reg=self.last_clock_ns is not None and clock_ns<self.last_clock_ns
        if reg:
            self.invalid_count+=1;r=self._base("CLOCK_ANOMALY","/clock","/clock","rosgraph_msgs/msg/Clock",stamp_ns=clock_ns);r.update(record_validity="TIME_REGRESSION",payload={"previous_clock_ns":self.last_clock_ns});self._append("observer_clock_anchors.jsonl",r,"high_rate",True);ok=False;self.clock_valid=False
        else:
            self.last_clock_ns=int(clock_ns);self.clock_valid=True;ok=True
            if self._allowed("clock",clock_ns):
                r=self._base("CLOCK_ANCHOR","/clock","/clock","rosgraph_msgs/msg/Clock",stamp_ns=clock_ns);r["payload"]={"clock_ns":int(clock_ns),"time_basis":"ros_sim_time"};ok=self._append("observer_clock_anchors.jsonl",r,"high_rate")
        self._measure(st);return ok
    @staticmethod
    def _finite(v):return all(isinstance(x,(int,float)) and math.isfinite(float(x)) for x in v)
    @staticmethod
    def _yaw(q):
        x,y,z,w=q
        if not PassiveObserver._finite(q) or math.sqrt(x*x+y*y+z*z+w*w)<1e-12:return None
        return math.atan2(2*w*z,1-2*(y*y+z*z))
    def observe_odom(self,msg):
        st=time.perf_counter_ns();stamp=msg.get("header_stamp_ns")
        if not self._allowed("odom",stamp):self._measure(st);return True
        self.last_odom_receive_ns=time.monotonic_ns();p,q,tw=msg.get("position",{}),msg.get("orientation",{}),msg.get("twist",{});vals=[p.get(k) for k in ("x","y","z")]+[q.get(k) for k in ("x","y","z","w")]+[tw.get(k,0) for k in ("linear_x","linear_y","angular_z")];valid=self._finite(vals);yaw=self._yaw([q.get(k,0) for k in ("x","y","z","w")]);state="VALID" if valid and yaw is not None else "INVALID_ORIENTATION" if valid else "INVALID_NUMERIC";self.invalid_count+=state!="VALID"
        r=self._base("ODOMETRY","robot",msg.get("topic","/odom"),msg.get("message_type","nav_msgs/msg/Odometry"),msg.get("frame_id",""),stamp);r.update(record_validity=state,payload={"position":p,"orientation":q,"yaw_rad":yaw,"twist":tw,"child_frame_id":msg.get("child_frame_id","")});ok=self._append("odom_pose.jsonl",r,"high_rate")
        if valid and yaw is not None and self.last_clock_ns is not None:
            self.last_odom=(p.get("x",0),p.get("y",0),self.last_clock_ns,msg.get("frame_id",""))
            for g in self.active_goals.values():
                if g.get("start") is None:g["start"]=self.last_odom
            self._check_stall()
        self._measure(st);return ok
    def observe_velocity(self,source,msg):
        st=time.perf_counter_ns();stamp=msg.get("header_stamp_ns")
        if not self._allowed("velocity:"+source,stamp):self._measure(st);return True
        r=self._base("VELOCITY",source,msg.get("topic",source),msg.get("message_type","geometry_msgs/msg/Twist"),stamp_ns=stamp);r["payload"]={"linear_x":msg.get("linear_x"),"linear_y":msg.get("linear_y"),"angular_z":msg.get("angular_z"),"time_basis":"header_stamp_ns" if stamp is not None else "receive_monotonic_ns"};name={"upstream_velocity":"velocity_upstream.jsonl","collision_monitor_input":"velocity_collision_input.jsonl","collision_monitor_output":"velocity_collision_output.jsonl"}.get(source,"velocity_other.jsonl");ok=self._append(name,r,"high_rate");self._measure(st);return ok
    def _key(self,did,uuid):return f"uuid:{uuid}" if uuid else f"dispatch:{did}"
    def _remember_terminal(self,key):
        self.terminal_goals[key]=time.monotonic_ns(); self.terminal_goals.move_to_end(key)
        while len(self.terminal_goals)>self.max_terminal_goals:self.terminal_goals.popitem(last=False)
    def observe_goal(self,did,goal,goal_uuid=None,event_type="GOAL_REQUEST"):
        key=self._key(did,goal_uuid);self.terminal_goals.pop(key,None);self.active_goals[key]={"goal_uuid":goal_uuid,"dispatch_id":did,"start":self.last_odom,"stall_events":0,"status":"REQUESTED"};r=self._base("ACTION_GOAL","explorer",goal.get("action_name","navigate_to_pose"),"nav2_msgs/action/NavigateToPose",goal.get("frame_id","map"),goal.get("stamp_ns"));r.update(goal_uuid=goal_uuid,dispatch_id=did,goal_kind=goal.get("goal_kind","frontier"),event_type=event_type,payload=goal);return self._append("goal_dispatch_records.jsonl",r,"metadata",True)
    def observe_status(self,did,status,goal_uuid=None,source="ROS_ACTION_STATUS"):
        key=self._key(did,goal_uuid);value=str(status).upper();terminal=value in TERMINAL or any(value.endswith(s) for s in ("_SUCCEEDED","_ABORTED","_CANCELED","_CANCELLED","_REJECTED")); activating=value in {"ACCEPTED","EXECUTING","CANCELING","CANCELLING"}
        if key in self.terminal_goals: activating=False
        if terminal:self.active_goals.pop(key,None);self._remember_terminal(key)
        elif activating and key not in self.active_goals:
            self.active_goals[key]={"goal_uuid":goal_uuid,"dispatch_id":did,"start":self.last_odom,"stall_events":0,"status":value,"source":"ROS_ACTION_STATUS","goal_kind":"UNKNOWN","goal_pose":"NOT_RECORDED","first_observed_status":value,"first_observed_monotonic_ns":time.monotonic_ns(),"first_observed_sim_ns":self.last_clock_ns,"observation_start_validity":"VALID" if self.last_odom else "WAITING_FOR_ODOMETRY"}
            if self.latest_costmap is not None:self.snapshot_costmap("GOAL_ACTIVE",goal_uuid=goal_uuid)
        elif key in self.active_goals:self.active_goals[key]["status"]=value
        r=self._base("ACTION_STATUS",source,"/navigate_to_pose/_action/status","action_msgs/msg/GoalStatusArray");r.update(goal_uuid=goal_uuid,dispatch_id=did,event_type=value,payload={"status":value});return self._append("navigate_status.jsonl",r,"metadata",True)
    def observe_feedback(self,did,feedback,goal_uuid=None):
        st=time.perf_counter_ns();stamp=feedback.get("header_stamp_ns") if isinstance(feedback,dict) else None
        if not self._allowed("feedback",stamp):self._measure(st);return True
        key=self._key(did,goal_uuid);feedback=dict(feedback)
        if key in self.terminal_goals:feedback["association_status"]="LATE_FEEDBACK_AFTER_TERMINAL"
        r=self._base("ACTION_FEEDBACK","nav2","/navigate_to_pose/_action/feedback","nav2_msgs/action/NavigateToPose_Feedback",stamp_ns=stamp);r.update(goal_uuid=goal_uuid,dispatch_id=did,event_type="FEEDBACK",payload=feedback);ok=self._append("navigate_feedback.jsonl",r,"high_rate");self._measure(st);return ok
    def cache_costmap(self,msg):
        data=list(msg.get("data",[])); raw=json.dumps(data,separators=(",",":"),allow_nan=False); size=len(raw.encode())
        if size>self.max_costmap_bytes:
            self.truncation_reasons=list(dict.fromkeys(self.truncation_reasons+["COSTMAP_CACHE_TOO_LARGE"])); return False
        self.latest_costmap=dict(msg); self.latest_costmap["data"]=data; self.latest_costmap["receive_monotonic_ns"]=time.monotonic_ns(); self.latest_costmap["raw_size_bytes"]=size; return True
    def snapshot_costmap(self,reason,dispatch_id=None,goal_uuid=None):
        if self.latest_costmap is None:return False
        return self.observe_costmap(self.latest_costmap,reason,dispatch_id,goal_uuid)
    def observe_costmap(self,msg,reason="LATEST_CACHE",dispatch_id=None,goal_uuid=None):
        data=msg.get("data",[]);raw=json.dumps(data,separators=(",",":"),allow_nan=False);size=len(raw.encode())
        if self.snapshot_count>=int(self.limits.get("max_costmap_snapshots_per_episode",128)) or self.costmap_bytes+size>self.max_costmap_bytes:self.costmap_truncated=True;self.truncation_reasons=list(dict.fromkeys(self.truncation_reasons+["COSTMAP_RECORDING_TRUNCATED"]));return False
        self.snapshot_count+=1;self.costmap_bytes+=size;r=self._base("COSTMAP_SNAPSHOT","costmap",msg.get("topic","/local_costmap/costmap"),"nav_msgs/msg/OccupancyGrid",msg.get("frame_id",""),msg.get("header_stamp_ns"));trigger_ns=time.monotonic_ns();r.update(snapshot_id=f"snapshot-{self.snapshot_count:04d}",dispatch_id=dispatch_id,goal_uuid=goal_uuid,snapshot_reason=reason,costmap_receive_monotonic_ns=msg.get("receive_monotonic_ns"),snapshot_trigger_monotonic_ns=trigger_ns,snapshot_trigger_sim_ns=self.last_clock_ns,map_age_at_trigger_ns=(trigger_ns-msg.get("receive_monotonic_ns")) if msg.get("receive_monotonic_ns") is not None else None,payload={"resolution":msg.get("resolution"),"width":msg.get("width"),"height":msg.get("height"),"origin_pose":msg.get("origin_pose"),"data_encoding":"int8","raw_size_bytes":size,"sha256":hashlib.sha256(raw.encode()).hexdigest(),"data":data});return self._append("costmap_snapshots/snapshot.jsonl",r,"costmap",True)
    def _check_stall(self):
        if not self.active_goals or not self.last_odom or self.last_clock_ns is None:return
        for key,g in list(self.active_goals.items()):
            start=g.get("start")
            if not start or g["stall_events"]>=int(self.limits.get("max_stall_proxy_events_per_goal",2)) or start[3]!=self.last_odom[3] or self.last_clock_ns<start[2]:continue
            elapsed=self.last_clock_ns-start[2];dist=math.hypot(self.last_odom[0]-start[0],self.last_odom[1]-start[1])
            if elapsed>=20_000_000_000 and dist<.2:
                g["stall_events"]+=1;r=self._base("STALL_PROXY","observer","/odom","derived",stamp_ns=self.last_clock_ns);r.update(goal_uuid=g.get("goal_uuid"),dispatch_id=g.get("dispatch_id"),event_type="STALL_PROXY",payload={"window_start_sim_ns":start[2],"window_end_sim_ns":self.last_clock_ns,"window_duration_sim_ns":elapsed,"start_pose":{"x":start[0],"y":start[1]},"end_pose":{"x":self.last_odom[0],"y":self.last_odom[1]},"net_displacement_m":dist,"odometry_sample_count":2,"frame_id":start[3],"rule":"20s and <0.2m","not_nav2_progress_failure":True});self._append("stall_proxy_events.jsonl",r,"metadata",True)
                if key not in self.stall_snapshot_keys:
                    self.stall_snapshot_keys.add(key); self.snapshot_costmap("FIRST_STALL_PROXY",dispatch_id=g.get("dispatch_id"),goal_uuid=g.get("goal_uuid"))
    @staticmethod
    def process_start_ticks():
        try:return int(Path(f"/proc/{os.getpid()}/stat").read_text().split()[21])
        except (OSError,ValueError,IndexError):return None
    def _status(self,status):return {"schema":"tag_ch2_nav_stall_observer_status_v2","run_id":self.run_id,"episode_id":self.episode_id,"pid":os.getpid(),"process_start_ticks":self.process_start_ticks(),"start_monotonic_ns":self.started_ns,"stop_monotonic_ns":time.monotonic_ns(),"shutdown_observed":self.shutdown,"flush_complete":self.flush_complete,"output_complete":not(self.truncated or self.costmap_truncated),"truncated":self.truncated or self.costmap_truncated,"costmap_truncated":self.costmap_truncated,"truncation_reasons":self.truncation_reasons,"record_counts":self.record_counts,"total_bytes":self.total_bytes,"category_bytes":self.category_bytes,"dropped_count":self.dropped_count,"invalid_message_count":self.invalid_count,"status":status,"callback_latency_samples":len(self.callback_samples_ms),"queue_max":self.queue_max}
    def write_status(self,status):_atomic_json(self.output/"observer_status.json",self._status(status))
    def performance(self):
        vals=sorted(self.callback_samples_ms)
        def pct(p):return None if not vals else vals[min(len(vals)-1,max(0,math.ceil(p*len(vals))-1))]
        return {"schema":"tag_ch2_nav_stall_observer_performance_v2","callback_sample_count":len(vals),"callback_latency_p50_ms":pct(.5),"callback_latency_p95_ms":pct(.95),"callback_latency_p99_ms":pct(.99),"callback_latency_max_ms":max(vals) if vals else None,"flush_invocation_count":len(self.flush_samples_ms),"flush_duration_ms":max(self.flush_samples_ms) if self.flush_samples_ms else None,"queue_max":self.queue_max,"dropped_count":self.dropped_count,"real_rtf_overhead":"NOT_VERIFIED"}
    def close(self):
        if self.shutdown:return not(self.truncated or self.costmap_truncated)
        self.shutdown=True;st=time.perf_counter_ns();self.flush_complete=True;self.flush_samples_ms.append((time.perf_counter_ns()-st)/1e6);self.write_status("PARTIAL" if(self.truncated or self.costmap_truncated) else "PASS");_atomic_json(self.output/"observer_shutdown.json",{"schema":"tag_ch2_nav_stall_observer_shutdown_v2","shutdown_observed":True,"flush_complete":True,"truncated":self.truncated or self.costmap_truncated,"closed_monotonic_ns":time.monotonic_ns()});_atomic_json(self.output/"observer_performance.json",self.performance());return not(self.truncated or self.costmap_truncated)

def load_config(path):return json.loads(Path(path).read_text())
def validate_config(config):
    if not isinstance(config,dict) or not str(config.get("schema","")).startswith("tag_ch2_nav_stall_observer_config_"): raise ValueError("invalid observer config schema")
    limits=config.get("limits",{}); sampling=config.get("sampling_hz",{}); topics=config.get("topics",{})
    for key in ("max_output_bytes","max_costmap_bytes_per_episode","max_costmap_snapshots_per_episode"):
        if int(limits.get(key,0))<=0: raise ValueError(f"invalid limit: {key}")
    for key in ("odom","velocity","feedback","clock"):
        if float(sampling.get(key,0))<=0: raise ValueError(f"invalid sampling_hz: {key}")
    message_types=config.get("topic_message_types",{})
    if not isinstance(message_types,dict): raise ValueError("invalid topic_message_types")
    for role in ("upstream_velocity","collision_monitor_input","collision_monitor_output"):
        if role in message_types and message_types[role] != "geometry_msgs/msg/Twist":
            raise ValueError(f"unsupported velocity message type for {role}: {message_types[role]}")
    configured=[]
    for role in ("clock","odom","local_costmap","global_costmap","upstream_velocity","collision_monitor_input","collision_monitor_output"):
        value=topics.get(role)
        if value is not None and not isinstance(value,str): raise ValueError(f"invalid topic: {role}")
        if value: configured.append((value,role))
    seen={}
    for topic,role in configured:
        if topic in seen and role != seen[topic]: raise ValueError(f"topic role collision: {topic}")
        seen[topic]=role
    return config

class NavStallObserverNode:
    def __init__(self,output,run_id,episode_id,config,source_revision=""):
        try:
            import rclpy
            from rclpy.node import Node
            from rclpy.qos import QoSProfile,ReliabilityPolicy,DurabilityPolicy,HistoryPolicy
            from rosgraph_msgs.msg import Clock
            from nav_msgs.msg import Odometry,OccupancyGrid
            from geometry_msgs.msg import Twist,TwistStamped
            from action_msgs.msg import GoalStatusArray
            from nav2_msgs.action._navigate_to_pose import NavigateToPose_FeedbackMessage
        except ImportError as exc:raise RuntimeError(f"ROS production observer dependencies unavailable: {exc}") from exc
        self.rclpy=rclpy;self.node=Node("tag_ch2_nav_stall_observer");self.core=PassiveObserver(output,run_id,episode_id,config);self.source_revision=source_revision;self.ready_path=Path(output)/"observer_ready.json";self.created=[];topics=config.get("topics",{});q=QoSProfile(history=HistoryPolicy.KEEP_LAST,depth=10,reliability=ReliabilityPolicy.BEST_EFFORT,durability=DurabilityPolicy.VOLATILE)
        self.clock_topic=topics.get("clock","/clock");self.odom_topic=topics.get("odom","/odom");self.node.create_subscription(Clock,self.clock_topic,self._clock,q);self.created.append((self.clock_topic,"rosgraph_msgs/msg/Clock"));self.node.create_subscription(Odometry,self.odom_topic,self._odom,q);self.created.append((self.odom_topic,"nav_msgs/msg/Odometry"));self.node.create_subscription(OccupancyGrid,topics.get("local_costmap","/local_costmap/costmap"),self._costmap,q);self.created.append((topics.get("local_costmap","/local_costmap/costmap"),"nav_msgs/msg/OccupancyGrid"));self.node.create_subscription(GoalStatusArray,"/navigate_to_pose/_action/status",self._status,q);self.created.append(("/navigate_to_pose/_action/status","action_msgs/msg/GoalStatusArray"));self.feedback_type="nav2_msgs/action/NavigateToPose_FeedbackMessage";self.node.create_subscription(NavigateToPose_FeedbackMessage,"/navigate_to_pose/_action/feedback",self._feedback,q);self.created.append(("/navigate_to_pose/_action/feedback",self.feedback_type));self.velocity_topics={}
        for role,typ,cls,cb in (("upstream_velocity","geometry_msgs/msg/Twist",Twist,self._twist),("collision_monitor_input","geometry_msgs/msg/Twist",Twist,self._twist),("collision_monitor_output","geometry_msgs/msg/Twist",Twist,self._twist)):
            topic=topics.get(role)
            if topic:
                self.node.create_subscription(cls,topic,lambda m,r=role,fn=cb:fn(r,m),q);self.created.append((topic,typ));self.velocity_topics[role]=topic
        self.write_ready("NOT_READY")
    @staticmethod
    def stamp(s):return int(s.sec)*1_000_000_000+int(s.nanosec)
    def _clock(self,m):self.core.observe_clock(self.stamp(m.clock));self._ready()
    def _odom(self,m):self.core.observe_odom({"topic":self.odom_topic,"message_type":"nav_msgs/msg/Odometry","frame_id":m.header.frame_id,"child_frame_id":m.child_frame_id,"header_stamp_ns":self.stamp(m.header.stamp),"position":{"x":m.pose.pose.position.x,"y":m.pose.pose.position.y,"z":m.pose.pose.position.z},"orientation":{"x":m.pose.pose.orientation.x,"y":m.pose.pose.orientation.y,"z":m.pose.pose.orientation.z,"w":m.pose.pose.orientation.w},"twist":{"linear_x":m.twist.twist.linear.x,"linear_y":m.twist.twist.linear.y,"angular_z":m.twist.twist.angular.z}});self._ready()
    def _costmap(self,m):self.core.cache_costmap({"topic":"/local_costmap/costmap","frame_id":m.header.frame_id,"header_stamp_ns":self.stamp(m.header.stamp),"resolution":m.info.resolution,"width":m.info.width,"height":m.info.height,"origin_pose":{"x":m.info.origin.position.x,"y":m.info.origin.position.y},"data":list(m.data)})
    def _twist(self,role,m):self.core.observe_velocity(role,{"topic":self.velocity_topics.get(role),"message_type":"geometry_msgs/msg/Twist","linear_x":m.linear.x,"linear_y":m.linear.y,"angular_z":m.angular.z})
    def _twist_stamped(self,role,m):self.core.observe_velocity(role,{"topic":self.velocity_topics.get(role),"message_type":"geometry_msgs/msg/TwistStamped","header_stamp_ns":self.stamp(m.header.stamp),"linear_x":m.twist.linear.x,"linear_y":m.twist.linear.y,"angular_z":m.twist.angular.z})
    def _feedback(self,m):
        fb=m.feedback; self.core.observe_feedback(None,{"distance_remaining":fb.distance_remaining,"navigation_time_ns":self.stamp(fb.navigation_time),"estimated_time_remaining_ns":self.stamp(fb.estimated_time_remaining),"number_of_recoveries":fb.number_of_recoveries},bytes(m.goal_id.uuid).hex())
    def _status(self,m):
        names={1:"ACCEPTED",2:"EXECUTING",3:"CANCELING",4:"SUCCEEDED",5:"CANCELED",6:"ABORTED"}
        for s in m.status_list:self.core.observe_status(None,names.get(int(s.status),"UNKNOWN"),bytes(s.goal_info.goal_id.uuid).hex())
    def write_ready(self,status):
        fresh=lambda x:x is not None and time.monotonic_ns()-x<=5_000_000_000;_atomic_json(self.ready_path,{"schema":"tag_ch2_nav_stall_observer_ready_v2","run_id":self.core.run_id,"episode_id":self.core.episode_id,"pid":os.getpid(),"process_start_ticks":self.core.process_start_ticks(),"subscriptions_created":bool(self.created),"subscription_count":len(self.created),"clock_ready":self.core.clock_valid and fresh(self.core.last_clock_receive_ns),"odometry_ready":fresh(self.core.last_odom_receive_ns),"last_valid_clock_receive_monotonic_ns":self.core.last_clock_receive_ns,"last_valid_odom_receive_monotonic_ns":self.core.last_odom_receive_ns,"ready":status=="READY","status":status,"source_revision":self.source_revision,"topics":self.created})
    def _ready(self):
        f=lambda x:x is not None and time.monotonic_ns()-x<=5_000_000_000
        if self.core.clock_valid and f(self.core.last_clock_receive_ns) and f(self.core.last_odom_receive_ns):self.write_ready("READY")
    def spin(self):
        while self.rclpy.ok():
            self.rclpy.spin_once(self.node, timeout_sec=0.2)
    def close(self):self.core.close();self.node.destroy_node()

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--output",required=True);ap.add_argument("--run-id",required=True);ap.add_argument("--episode-id",required=True);ap.add_argument("--config",required=True);ap.add_argument("--source-revision",default="");ap.add_argument("--synthetic-fixture",action="store_true");a=ap.parse_args()
    if a.synthetic_fixture:o=PassiveObserver(a.output,a.run_id,a.episode_id,load_config(a.config));o.write_status("NOT_READY");o.close();return 0
    try:
        import rclpy;rclpy.init();n=NavStallObserverNode(a.output,a.run_id,a.episode_id,load_config(a.config),a.source_revision)
        def stop(*_):
            try: rclpy.try_shutdown()
            except Exception: pass
        signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
        try: n.spin()
        except Exception: pass
        n.close()
    except Exception as exc:_atomic_json(Path(a.output)/"observer_ready.json",{"schema":"tag_ch2_nav_stall_observer_ready_v2","run_id":a.run_id,"episode_id":a.episode_id,"ready":False,"status":"START_FAILED","error":str(exc)});return 1
    return 0
if __name__=="__main__":raise SystemExit(main())
