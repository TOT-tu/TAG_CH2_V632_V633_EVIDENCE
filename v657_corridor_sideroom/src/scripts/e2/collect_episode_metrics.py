#!/usr/bin/env python3
"""ROS-side pilot sampler; missing measurements remain explicit and never PASS."""
import argparse, csv, hashlib, json, math, os, re, signal, time
from pathlib import Path
try:
    from experiment_metrics import episode_interval_metrics
except ImportError:
    from scripts.e2.experiment_metrics import episode_interval_metrics
try:
    from formal_episode_artifacts import BoundedArtifactRecorder, stamp_ns
except ImportError:
    from scripts.e2.formal_episode_artifacts import BoundedArtifactRecorder, stamp_ns
try:
    from rclpy.node import Node
    from nav_msgs.msg import OccupancyGrid, Odometry
    from rosgraph_msgs.msg import Clock
    from std_msgs.msg import String
    from tf2_msgs.msg import TFMessage
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
except ImportError:
    Node = None

from dataclasses import dataclass

END_EVENTS = {"FRONTIER_EXHAUSTED", "OURS_SATISFICING_STOP", "ALL_BLACKLISTED"}


@dataclass
class OdomSample:
    stamp_ns: int
    distance_m: float
    frame_id: str
    segment_id: int


class EpisodeMetricAccumulator:
    """Production event/odometry association with bounded interpolation."""
    def __init__(self, episode_id: str, max_odom_bracket_gap_s: float = 0.50,
                 max_single_side_delta_s: float = 0.25, max_integration_gap_s: float = 2.0,
                 velocity_consistency_limit_mps: float = 3.0):
        self.episode_id = episode_id
        self.max_gap_ns = int(max_odom_bracket_gap_s * 1e9)
        self.max_side_ns = int(max_single_side_delta_s * 1e9)
        self.max_integration_gap_ns = int(max_integration_gap_s * 1e9)
        self.velocity_consistency_limit_mps = velocity_consistency_limit_mps
        self.events = []
        self.samples = []
        self.distance = 0.0
        self._last_pose = None
        self._last_stamp = None
        self._frame_id = None
        self.rejections = []
        self.segment_id = 0
        self.discontinuity = False
        self.continuity_issues = []

    @staticmethod
    def _valid_goal_uuid(value):
        return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-fA-F]{32}", value))

    def add_odom(self, stamp_ns: int, x: float, y: float, frame_id: str):
        if stamp_ns <= 0 or not math.isfinite(float(stamp_ns)) or not math.isfinite(x) or not math.isfinite(y):
            self.rejections.append({"kind": "ODOMETRY", "reason": "INVALID_TIMESTAMP_OR_POSE"})
            return False
        if self._last_stamp is not None and stamp_ns <= self._last_stamp:
            reason = "ODOMETRY_DUPLICATE_TIMESTAMP" if stamp_ns == self._last_stamp else "TIME_BACKWARDS"
            self.rejections.append({"kind": "ODOMETRY", "reason": reason, "stamp_ns": stamp_ns})
            return False
        if self._last_stamp is not None and stamp_ns - self._last_stamp > self.max_integration_gap_ns:
            self.rejections.append({"kind": "ODOMETRY", "reason": "ODOMETRY_GAP_EXCEEDED", "stamp_ns": stamp_ns})
            self.continuity_issues.append({"reason": "ODOMETRY_GAP_EXCEEDED", "stamp_ns": stamp_ns})
            self._last_pose = None
            self._last_stamp = stamp_ns
            self.segment_id += 1
            self.discontinuity = True
            self._frame_id = frame_id
            self.samples.append(OdomSample(stamp_ns, self.distance, frame_id, self.segment_id))
            return True
        if self._frame_id is not None and frame_id != self._frame_id:
            self.rejections.append({"kind": "ODOMETRY", "reason": "FRAME_CHANGED", "frame_id": frame_id})
            self._last_pose = None
            self.segment_id += 1
            self.discontinuity = True
        if self._last_pose is not None:
            step = math.hypot(x - self._last_pose[0], y - self._last_pose[1])
            dt_s = (stamp_ns - self._last_stamp) / 1e9
            velocity = step / dt_s if dt_s > 0 else float("inf")
            if velocity > self.velocity_consistency_limit_mps:
                self.rejections.append({"kind": "ODOMETRY", "reason": "ODOMETRY_DISCONTINUITY", "step_m": step})
                self.continuity_issues.append({"reason": "ODOMETRY_DISCONTINUITY", "stamp_ns": stamp_ns, "velocity_mps": velocity})
                self._last_pose = None
                self.segment_id += 1
                self.discontinuity = True
            else:
                self.distance += step
        self._frame_id = frame_id
        self._last_pose = (x, y)
        self._last_stamp = stamp_ns
        self.samples.append(OdomSample(stamp_ns, self.distance, frame_id, self.segment_id))
        return True

    def add_event_json(self, text: str):
        try:
            event = json.loads(text)
        except (TypeError, ValueError):
            self.rejections.append({"kind": "EVENT", "reason": "INVALID_JSON"})
            return False
        required = ("schema", "episode_id", "event_seq", "event", "clock_domain", "sim_time_ns")
        if any(key not in event for key in required) or event["schema"] != "tag_ch2_episode_boundary_event_v1":
            self.rejections.append({"kind": "EVENT", "reason": "SCHEMA_INVALID"})
            return False
        if event["episode_id"] != self.episode_id or event["clock_domain"] != "ROS_SIM_TIME" or int(event["sim_time_ns"]) <= 0:
            self.rejections.append({"kind": "EVENT", "reason": "IDENTITY_OR_TIME_INVALID", "event": event.get("event")})
            return False
        if event["event"] not in {"EXPLORATION_STARTED", "RETURN_SUCCEEDED", *END_EVENTS}:
            self.rejections.append({"kind": "EVENT", "reason": "EVENT_NOT_ALLOWED", "event": event.get("event")})
            return False
        if any(old["event_seq"] == event["event_seq"] for old in self.events):
            self.rejections.append({"kind": "EVENT", "reason": "DUPLICATE_EVENT_SEQ", "event_seq": event["event_seq"]})
            return False
        if event["event"] == "RETURN_SUCCEEDED":
            if not isinstance(event.get("dispatch_id"), int) or event["dispatch_id"] <= 0:
                self.rejections.append({"kind": "EVENT", "reason": "RETURN_DISPATCH_ID_INVALID"})
                return False
            if not self._valid_goal_uuid(event.get("goal_uuid")):
                self.rejections.append({"kind": "EVENT", "reason": "RETURN_UUID_NOT_VERIFIED"})
                return False
            if event.get("terminal_status") != 4:
                self.rejections.append({"kind": "EVENT", "reason": "RETURN_TERMINAL_STATUS_INVALID"})
                return False
        if event["event"] in END_EVENTS and any(old["event"] in END_EVENTS for old in self.events):
            self.rejections.append({"kind": "EVENT", "reason": "CONFLICTING_EXPLORATION_END"})
            return False
        if any(old["event"] == event["event"] for old in self.events):
            self.rejections.append({"kind": "EVENT", "reason": "DUPLICATE_OR_CONFLICTING_BOUNDARY", "event": event["event"]})
            return False
        if self.events and int(event["sim_time_ns"]) < int(self.events[-1]["sim_time_ns"]):
            self.rejections.append({"kind": "EVENT", "reason": "EVENT_TIME_BACKWARDS"})
            return False
        self.events.append(event)
        return True

    def associate(self):
        associations = []
        for event in self.events:
            stamp = int(event["sim_time_ns"])
            left = next((sample for sample in reversed(self.samples) if sample.stamp_ns <= stamp), None)
            right = next((sample for sample in self.samples if sample.stamp_ns >= stamp), None)
            record = {"event_id": f"{self.episode_id}:{event['event_seq']}",
                      "event": event["event"], "source_sim_time_ns": stamp,
                      "left_odom_stamp_ns": None, "right_odom_stamp_ns": None,
                      "left_cumulative_distance_m": None, "right_cumulative_distance_m": None,
                      "association_method": "BOUNDED_LINEAR_INTERPOLATION",
                      "associated_distance_m": None, "association_status": "NOT_MEASURED",
                      "rejection_reason": None}
            if left is None or right is None:
                record["rejection_reason"] = "ODOMETRY_BRACKET_MISSING"
            elif right.stamp_ns - left.stamp_ns > self.max_gap_ns or stamp - left.stamp_ns > self.max_side_ns or right.stamp_ns - stamp > self.max_side_ns:
                record["rejection_reason"] = "ODOMETRY_BRACKET_OUTSIDE_BOUNDS"
            elif left.frame_id != right.frame_id or left.segment_id != right.segment_id:
                record["rejection_reason"] = "ODOMETRY_FRAME_MISMATCH"
            else:
                ratio = 0.0 if right.stamp_ns == left.stamp_ns else (stamp - left.stamp_ns) / (right.stamp_ns - left.stamp_ns)
                record.update(left_odom_stamp_ns=left.stamp_ns, right_odom_stamp_ns=right.stamp_ns,
                              left_cumulative_distance_m=left.distance_m, right_cumulative_distance_m=right.distance_m,
                              associated_distance_m=left.distance_m + ratio * (right.distance_m - left.distance_m),
                              interpolation_ratio=ratio, association_status="PASS")
            associations.append(record)
        return associations

    def interval_metrics(self):
        associations = self.associate()
        by_event = {record["event"]: record for record in associations if record["association_status"] == "PASS"}
        end_event = next((e["event"] for e in self.events if e["event"] in END_EVENTS), "FRONTIER_EXHAUSTED")
        names = ("EXPLORATION_STARTED", end_event, "RETURN_SUCCEEDED")
        event_by_name = {event["event"]: event for event in self.events}
        missing_events = [name for name in names if name not in event_by_name]
        missing = [name for name in names if name not in by_event]
        events = {"episode_id_start": self.episode_id, "episode_id_end": self.episode_id, "time_domain": "sim"}
        time_complete = not missing_events and int(event_by_name[names[0]]["sim_time_ns"]) <= int(event_by_name[names[1]]["sim_time_ns"]) <= int(event_by_name[names[2]]["sim_time_ns"])
        if time_complete:
            events.update(start_sim_time=int(event_by_name[names[0]]["sim_time_ns"]) / 1e9,
                          frontier_end_sim_time=int(event_by_name[names[1]]["sim_time_ns"]) / 1e9,
                          return_success_sim_time=int(event_by_name[names[2]]["sim_time_ns"]) / 1e9)
        distance_complete = not missing and all(name in by_event for name in names)
        if distance_complete:
            segments = [next(sample.segment_id for sample in self.samples if sample.stamp_ns == record["left_odom_stamp_ns"]) for record in (by_event[n] for n in names)]
            if len(set(segments)) != 1 or any(issue["stamp_ns"] >= int(event_by_name[names[0]]["sim_time_ns"]) and issue["stamp_ns"] <= int(event_by_name[names[2]]["sim_time_ns"]) for issue in self.continuity_issues):
                distance_complete = False
                result_reason = "ODOMETRY_INTERVAL_NOT_CONTINUOUS"
            else:
                result_reason = None
        else:
            result_reason = None
        if distance_complete:
            events.update(start_distance_m=by_event[names[0]]["associated_distance_m"],
                          frontier_end_distance_m=by_event[names[1]]["associated_distance_m"],
                          return_success_distance_m=by_event[names[2]]["associated_distance_m"])
        result = episode_interval_metrics(events, [])
        if not time_complete:
            result["explore_time_s"] = result["return_time_s"] = result["total_time_s"] = "NOT_MEASURED"
            result["missing_reasons"].append("EVENT_TIME_BOUNDARY_INVALID")
        if not distance_complete:
            result["explore_distance_m"] = result["return_distance_m"] = result["total_distance_m"] = "NOT_MEASURED"
            result["missing_reasons"].append("ODOMETRY_ASSOCIATION_INCOMPLETE")
            if result_reason:
                result["missing_reasons"].append(result_reason)
        result.update({"episode_id": self.episode_id, "time_domain": "sim",
                       "distance_source": "odometry_accumulated_distance_m",
                       "source_event_ids": [record["event_id"] for record in associations],
                       "measurement_status": "PASS" if time_complete and distance_complete and not result["missing_reasons"] else "NOT_MEASURED",
                       "time_measurement_status": "PASS" if time_complete else "NOT_MEASURED",
                       "distance_measurement_status": "PASS" if distance_complete else "NOT_MEASURED",
                       "missing_reasons": result["missing_reasons"] + missing_events + (["ODOMETRY_ASSOCIATION_INCOMPLETE"] if missing and "ODOMETRY_ASSOCIATION_INCOMPLETE" not in result["missing_reasons"] else []),
                       "associations": associations, "rejections": self.rejections})
        return_event = event_by_name.get("RETURN_SUCCEEDED")
        result["exploration_end_event"] = end_event
        result["return_goal_uuid"] = return_event.get("goal_uuid") if return_event else None
        result["return_dispatch_id"] = return_event.get("dispatch_id") if return_event else None
        result["return_terminal_status"] = return_event.get("terminal_status") if return_event else None
        return result


def validate_completion_crosscheck(metrics: dict, analysis: dict) -> dict:
    """Cross-check a completed metric record against analyze_e1_runtime output."""
    expected_uuid = metrics.get("return_goal_uuid")
    completion = analysis.get("episode_completion", analysis)
    analyzer_uuid = completion.get("return_goal_uuid")
    analyzer_dispatch = completion.get("return_goal_dispatch_id")
    ok = bool(completion.get("episode_complete") is True and completion.get("return_success") is True and
              completion.get("termination_confidence") == "CONFIRMED" and expected_uuid and
              expected_uuid.lower() == str(analyzer_uuid).lower() and
              metrics.get("return_dispatch_id") == analyzer_dispatch and metrics.get("return_terminal_status") == 4)
    return {"status": "PASS" if ok else "RETURN_IDENTITY_MISMATCH",
            "metric_return_goal_uuid": expected_uuid, "analyzer_return_goal_uuid": analyzer_uuid,
            "metric_return_dispatch_id": metrics.get("return_dispatch_id"),
            "analyzer_return_dispatch_id": analyzer_dispatch,
            "analyzer_episode_complete": completion.get("episode_complete") is True,
            "analyzer_return_success": completion.get("return_success") is True,
            "termination_confidence": completion.get("termination_confidence")}

def collector_status(sample_count, shutdown_observed, close_reason):
    return 'PASS' if sample_count > 0 and shutdown_observed else 'NOT_MEASURED'

class Collector(Node or object):
    def __init__(self, out, period, episode_id, max_odom_bracket_gap_s, max_single_side_delta_s, ready_file=None, max_integration_gap_s=2.0, max_ready_data_age_wall_s=5.0):
        super().__init__('tag_ch2_e2_metrics_collector')
        self.out = Path(out); self.period = period; self.episode_id = episode_id; self.clock = None; self.pose = None
        self.ready_file = Path(ready_file) if ready_file else self.out / 'collector_ready.json'
        self.ready_file.parent.mkdir(parents=True, exist_ok=True)
        self.ready_file.unlink(missing_ok=True)
        self.map = None; self.last_sim = None; self.last_wall = time.monotonic()
        self.last_valid_clock_receive_monotonic = None; self.last_valid_odom_receive_monotonic = None
        self.last_valid_clock = None; self.clock_invalid_reason = None
        self.max_ready_data_age_wall_s = float(max_ready_data_age_wall_s)
        self.process_start_ticks = self._process_start_ticks()
        self.rows = []; self.close_reason = 'RUNNING'; self.shutdown_observed = False
        self.boundaries = EpisodeMetricAccumulator(episode_id, max_odom_bracket_gap_s, max_single_side_delta_s, max_integration_gap_s)
        request_file=self.out.parent/'episode_request.json'
        identity={'algorithm_runtime_sha':os.environ.get('TAG_CH2_ALGORITHM_RUNTIME_SHA','NOT_VERIFIED'),
                  'explorer_runtime_sha':os.environ.get('TAG_CH2_EXPLORER_RUNTIME_SHA','NOT_VERIFIED'),
                  'episode_request_sha256':hashlib.sha256(request_file.read_bytes()).hexdigest() if request_file.is_file() else 'NOT_VERIFIED'}
        self.artifacts = BoundedArtifactRecorder(episode_id,identity)
        self.timer = self.create_timer(.05, self.sample)
        self.create_subscription(Clock, '/clock', self.on_clock, 512)
        self.create_subscription(OccupancyGrid, '/map', self.on_map, 10)
        self.create_subscription(TFMessage, '/tf', self.on_tf, 100)
        self.create_subscription(Odometry, '/odom', self.on_odom, 512)
        self.create_subscription(String, '/explore/episode_boundary_event', self.on_boundary_event,
                                 QoSProfile(depth=32, reliability=ReliabilityPolicy.RELIABLE,
                                            durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.write_ready()
    @staticmethod
    def _process_start_ticks():
        try:
            return int(Path('/proc/self/stat').read_text().split()[21])
        except (OSError, IndexError, ValueError):
            return None

    def _clock_ready(self, now):
        return (self.last_valid_clock is not None and self.last_valid_clock > 0 and
                self.last_valid_clock_receive_monotonic is not None and
                now - self.last_valid_clock_receive_monotonic <= self.max_ready_data_age_wall_s)

    def _odom_ready(self, now):
        return (self.pose is not None and self.last_valid_odom_receive_monotonic is not None and
                now - self.last_valid_odom_receive_monotonic <= self.max_ready_data_age_wall_s)

    def write_ready(self):
        now = time.monotonic()
        clock_ready = self._clock_ready(now); odom_ready = self._odom_ready(now)
        map_ready = (self.artifacts.latest_map_valid and
                     self.artifacts.map_receive_monotonic_ns is not None and
                     time.monotonic_ns()-self.artifacts.map_receive_monotonic_ns <= int(self.max_ready_data_age_wall_s*1e9))
        tf_ready = map_ready and self.artifacts.tf_ready()
        payload = {'schema': 'tag_ch2_metrics_collector_ready_v1', 'pid': __import__('os').getpid(),
                   'process_start_ticks': self.process_start_ticks,
                   'episode_id': self.episode_id, 'event_subscription_ready': True,
                   'sim_clock_ready': clock_ready, 'odometry_ready': odom_ready,
                   'episode_identity_ready': bool(self.episode_id),
                   'map_ready': map_ready, 'numeric_tf_ready': tf_ready,
                   'map_stamp_ns': stamp_ns(self.artifacts.latest_map.header.stamp) if map_ready else None,
                   'last_valid_clock_receive_monotonic_ns': int(self.last_valid_clock_receive_monotonic * 1e9) if self.last_valid_clock_receive_monotonic else None,
                   'last_valid_odom_receive_monotonic_ns': int(self.last_valid_odom_receive_monotonic * 1e9) if self.last_valid_odom_receive_monotonic else None,
                   'ready': clock_ready and odom_ready and bool(self.episode_id)}
        tmp = self.ready_file.with_name(self.ready_file.name + '.tmp')
        tmp.write_text(json.dumps(payload, sort_keys=True) + '\n')
        tmp.replace(self.ready_file)
    def on_clock(self, msg):
        value = msg.clock.sec + msg.clock.nanosec / 1e9
        if not math.isfinite(value) or value <= 0 or (self.last_valid_clock is not None and value < self.last_valid_clock):
            self.clock_invalid_reason = 'CLOCK_INVALID_OR_BACKWARDS'; self.write_ready(); return
        self.clock = value; self.last_valid_clock = value
        self.last_valid_clock_receive_monotonic = time.monotonic()
        self.write_ready()
    def on_map(self, msg):
        self.map = msg
        self.artifacts.on_map(msg)
        self.artifacts.maybe_persist_rolling_latest(self.out / 'rolling_latest')
        self.write_ready()
    def on_tf(self, msg):
        self.artifacts.on_tf(msg)
    def on_odom(self, msg):
        p = msg.pose.pose.position; cur = (float(p.x), float(p.y))
        stamp_ns = int(msg.header.stamp.sec) * 1_000_000_000 + int(msg.header.stamp.nanosec)
        accepted = self.boundaries.add_odom(stamp_ns, cur[0], cur[1], msg.header.frame_id)
        if accepted and stamp_ns > 0 and all(math.isfinite(v) for v in cur) and msg.header.frame_id:
            self.pose = cur; self.last_valid_odom_receive_monotonic = time.monotonic()
        self.write_ready()

    def on_boundary_event(self, msg):
        if self.boundaries.add_event_json(msg.data):
            self.artifacts.on_boundary(json.loads(msg.data))
        self.write_ready()
    def sample(self):
        if self.clock is None or (self.last_sim is not None and self.clock - self.last_sim < self.period): return
        self.last_sim = self.clock
        self.rows.append({'sim_time_s': self.clock, 'wall_time_s': time.monotonic() - self.last_wall,
                          'distance_m': self.boundaries.distance, 'map_received': self.map is not None,
                          'pose_received': self.pose is not None, 'coverage_percent': 'NOT_MEASURED'})
    def request_shutdown(self, reason):
        # Never re-enter the executor or ROS context from a signal handler.
        if not self.shutdown_observed:
            self.close_reason = reason
            self.shutdown_observed = True
    def close(self):
        self.out.mkdir(parents=True, exist_ok=True)
        try:
            artifact_status=self.artifacts.flush(self.out/'full_map_artifacts')
        except (OSError,ValueError,OverflowError) as error:
            artifact_status={'status':'NOT_VERIFIED','error_type':type(error).__name__,'error':str(error)}
            (self.out/'artifact_failure.json').write_text(json.dumps(artifact_status,sort_keys=True)+'\n')
        fields = ['sim_time_s','wall_time_s','distance_m','map_received','pose_received','coverage_percent']
        with (self.out / 'episode_timeseries.csv').open('w', newline='') as h:
            w = csv.DictWriter(h, fieldnames=fields); w.writeheader(); w.writerows(self.rows)
        geometry = None
        if self.map is not None:
            i = self.map.info; geometry = {'frame_id': self.map.header.frame_id, 'resolution_m': i.resolution,
                'width': i.width, 'height': i.height, 'origin_x': i.origin.position.x, 'origin_y': i.origin.position.y,
                'known_cell_count': sum(1 for v in self.map.data if v >= 0)}
        status = collector_status(len(self.rows), self.shutdown_observed, self.close_reason)
        payload = {'schema':'tag_ch2_e2_metrics_collector_v2','status':status,'close_reason':self.close_reason,
                   'shutdown_observed':self.shutdown_observed,'coverage_reference':'NOT_VERIFIED',
                   'samples':len(self.rows),'distance_m':self.boundaries.distance,'map_geometry':geometry,
                   'full_map_artifacts':artifact_status,
                   'missing_values':'NOT_MEASURED'}
        (self.out / 'collector_status.json').write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
        (self.out / 'episode_boundary_events.jsonl').write_text(
            ''.join(json.dumps(event, sort_keys=True) + '\n' for event in self.boundaries.events))
        (self.out / 'episode_boundary_associations.json').write_text(
            json.dumps(self.boundaries.associate(), indent=2, sort_keys=True) + '\n')
        (self.out / 'episode_interval_metrics.json').write_text(
            json.dumps(self.boundaries.interval_metrics(), indent=2, sort_keys=True) + '\n')

def main():
    p = argparse.ArgumentParser(); p.add_argument('--output', required=True); p.add_argument('--period-s', type=float, default=1.0)
    p.add_argument('--episode-id', required=True); p.add_argument('--max-odom-bracket-gap-s', type=float, default=0.50)
    p.add_argument('--max-single-side-delta-s', type=float, default=0.25); p.add_argument('--max-integration-gap-s', type=float, default=2.0); p.add_argument('--max-ready-data-age-wall-s', type=float, default=5.0); p.add_argument('--ready-file'); a = p.parse_args()
    if Node is None: raise SystemExit('RCLPY_UNAVAILABLE')
    rclpy.init(); n = Collector(a.output, a.period_s, a.episode_id, a.max_odom_bracket_gap_s, a.max_single_side_delta_s, a.ready_file, a.max_integration_gap_s, a.max_ready_data_age_wall_s)
    def handle(signum, _frame): n.request_shutdown(signal.Signals(signum).name)
    signal.signal(signal.SIGINT, handle); signal.signal(signal.SIGTERM, handle)
    try:
        while not n.shutdown_observed and rclpy.ok():
            rclpy.spin_once(n, timeout_sec=0.1)
    except KeyboardInterrupt: n.request_shutdown('KEYBOARD_INTERRUPT')
    finally:
        if n.close_reason == 'RUNNING': n.close_reason = 'SPIN_EXIT'
        try:
            n.close()
        finally:
            try:
                n.destroy_node()
            finally:
                if rclpy.ok(): rclpy.shutdown()
if __name__ == '__main__': main()
