#!/usr/bin/env python3
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/e2"))
from collect_episode_metrics import EpisodeMetricAccumulator, validate_completion_crosscheck


def event(episode, seq, name, stamp, **extra):
    payload = {"schema": "tag_ch2_episode_boundary_event_v1", "episode_id": episode,
               "event_seq": seq, "event": name, "clock_domain": "ROS_SIM_TIME",
               "sim_time_ns": stamp * 1_000_000_000, "dispatch_id": None,
               "goal_uuid": None, "terminal_status": None}
    payload.update(extra)
    return json.dumps(payload)


class EpisodeBoundaryTests(unittest.TestCase):
    def test_blacklisted_is_measurable_but_not_exhausted(self):
        acc = EpisodeMetricAccumulator("me")
        for i in range(8):
            acc.add_odom((i+1)*10**9, i*0.1, 0., "odom")
        self.assertTrue(acc.add_event_json(event("me",1,"EXPLORATION_STARTED",2)))
        self.assertTrue(acc.add_event_json(event("me",2,"ALL_BLACKLISTED",4)))
        self.assertFalse(acc.add_event_json(event("me",3,"FRONTIER_EXHAUSTED",5)))
        self.assertEqual(acc.rejections[-1]["reason"],"CONFLICTING_EXPLORATION_END")
        self.assertTrue(acc.add_event_json(event("me",4,"RETURN_SUCCEEDED",6,
                                                 dispatch_id=2,goal_uuid="a"*32,terminal_status=4)))
        result = acc.interval_metrics()
        self.assertEqual(result["exploration_end_event"],"ALL_BLACKLISTED")
        self.assertEqual(result["explore_time_s"],2)
        from formal_episode_artifacts import BoundedArtifactRecorder
        from unittest.mock import Mock
        recorder = Mock()
        BoundedArtifactRecorder.on_boundary(recorder,acc.events[1])
        recorder._capture.assert_called_once_with('exploration_end',recorder.latest_map,4*10**9)

    def test_complete_episode_metrics(self):
        acc = EpisodeMetricAccumulator("PILOT-METRIC-TEST-01")
        def distance_at(t):
            return 0.24 * (t - 9.75)
        for index in range(252):
            stamp_s = 9.75 + index * 0.5
            distance_m = distance_at(stamp_s)
            acc.add_odom(int(stamp_s * 1_000_000_000), distance_m, 0.0, "odom")
        self.assertTrue(acc.add_event_json(event("PILOT-METRIC-TEST-01", 1, "EXPLORATION_STARTED", 10)))
        self.assertTrue(acc.add_event_json(event("PILOT-METRIC-TEST-01", 2, "FRONTIER_EXHAUSTED", 110)))
        self.assertTrue(acc.add_event_json(event("PILOT-METRIC-TEST-01", 3, "RETURN_SUCCEEDED", 135,
                                                 dispatch_id=7, goal_uuid="a" * 32, terminal_status=4)))
        result = acc.interval_metrics()
        self.assertEqual(result["measurement_status"], "PASS")
        self.assertEqual(result["total_time_s"], 125.0)
        self.assertEqual(result["explore_distance_m"], 24.0)
        self.assertEqual(result["return_distance_m"], 6.0)
        self.assertEqual(result["total_distance_m"], 30.0)
        self.assertEqual(result["time_measurement_status"], "PASS")
        self.assertEqual(result["distance_measurement_status"], "PASS")
        self.assertTrue(all(item["association_status"] == "PASS" for item in result["associations"]))

    def test_bounded_interpolation_positive(self):
        acc = EpisodeMetricAccumulator("e")
        acc.add_odom(1_000_000_000, 0.0, 0.0, "odom")
        acc.add_odom(1_500_000_000, 1.0, 0.0, "odom")
        acc.add_event_json(event("e", 1, "EXPLORATION_STARTED", 1.25))
        association = acc.associate()[0]
        self.assertEqual(association["association_status"], "PASS")
        self.assertAlmostEqual(association["interpolation_ratio"], 0.5)
        self.assertAlmostEqual(association["associated_distance_m"], 0.5)

    def test_missing_start_and_wrong_episode_are_not_measured(self):
        acc = EpisodeMetricAccumulator("episode-a")
        acc.add_odom(10_000_000_000, 0, 0, "odom")
        acc.add_odom(11_000_000_000, 1, 0, "odom")
        self.assertFalse(acc.add_event_json(event("episode-b", 1, "FRONTIER_EXHAUSTED", 10)))
        self.assertEqual(acc.interval_metrics()["measurement_status"], "NOT_MEASURED")

    def test_duplicate_and_zero_timestamp_are_rejected(self):
        acc = EpisodeMetricAccumulator("e")
        self.assertFalse(acc.add_event_json(event("e", 1, "EXPLORATION_STARTED", 0)))
        self.assertTrue(acc.add_event_json(event("e", 1, "EXPLORATION_STARTED", 10)))
        self.assertFalse(acc.add_event_json(event("e", 1, "EXPLORATION_STARTED", 10)))

    def test_return_identity_and_terminal_status_are_required(self):
        acc = EpisodeMetricAccumulator("e")
        base = event("e", 1, "RETURN_SUCCEEDED", 10)
        self.assertFalse(acc.add_event_json(base))
        self.assertFalse(acc.add_event_json(event("e", 2, "RETURN_SUCCEEDED", 10,
                                                  dispatch_id=1, goal_uuid="not-a-uuid", terminal_status=4)))
        self.assertFalse(acc.add_event_json(event("e", 3, "RETURN_SUCCEEDED", 10,
                                                  dispatch_id=1, goal_uuid="a" * 32, terminal_status=5)))
        self.assertTrue(acc.add_event_json(event("e", 4, "RETURN_SUCCEEDED", 10,
                                                 dispatch_id=1, goal_uuid="a" * 32, terminal_status=4)))

    def test_event_order_duplicate_and_cross_episode_rejected(self):
        acc = EpisodeMetricAccumulator("e")
        self.assertTrue(acc.add_event_json(event("e", 1, "EXPLORATION_STARTED", 10)))
        self.assertFalse(acc.add_event_json(event("e", 2, "FRONTIER_EXHAUSTED", 9)))
        self.assertFalse(acc.add_event_json(event("other", 3, "FRONTIER_EXHAUSTED", 11)))
        self.assertFalse(acc.add_event_json(event("e", 4, "EXPLORATION_STARTED", 12)))

    def test_bracket_and_time_anomaly_are_bounded(self):
        acc = EpisodeMetricAccumulator("e", max_odom_bracket_gap_s=0.5, max_single_side_delta_s=0.25)
        acc.add_odom(1_000_000_000, 0, 0, "odom")
        acc.add_odom(2_000_000_000, 1, 0, "odom")
        acc.add_odom(1_500_000_000, 2, 0, "odom")
        self.assertEqual(len(acc.rejections), 1)
        acc.add_event_json(event("e", 1, "EXPLORATION_STARTED", 1.5))
        self.assertEqual(acc.interval_metrics()["measurement_status"], "NOT_MEASURED")

    def test_time_is_preserved_when_distance_association_is_missing(self):
        acc = EpisodeMetricAccumulator("e")
        self.assertTrue(acc.add_event_json(event("e", 1, "EXPLORATION_STARTED", 10)))
        self.assertTrue(acc.add_event_json(event("e", 2, "FRONTIER_EXHAUSTED", 110)))
        self.assertTrue(acc.add_event_json(event("e", 3, "RETURN_SUCCEEDED", 135,
                                                 dispatch_id=1, goal_uuid="a" * 32, terminal_status=4)))
        result = acc.interval_metrics()
        self.assertEqual(result["time_measurement_status"], "PASS")
        self.assertEqual(result["total_time_s"], 125.0)
        self.assertEqual(result["distance_measurement_status"], "NOT_MEASURED")
        self.assertEqual(result["total_distance_m"], "NOT_MEASURED")

    def test_frame_change_and_discontinuity_are_rejected(self):
        acc = EpisodeMetricAccumulator("e")
        acc.add_odom(1_000_000_000, 0, 0, "odom")
        acc.add_odom(1_500_000_000, 100, 0, "odom")
        acc.add_odom(2_000_000_000, 101, 0, "base_link")
        self.assertTrue(any(r["reason"] == "ODOMETRY_DISCONTINUITY" for r in acc.rejections))
        self.assertTrue(any(r["reason"] == "FRAME_CHANGED" for r in acc.rejections))

    def test_completion_crosscheck_rejects_uuid_mismatch(self):
        acc = EpisodeMetricAccumulator("e")
        acc.add_odom(9_000_000_000, 0, 0, "odom")
        acc.add_odom(10_000_000_000, 1, 0, "odom")
        acc.add_odom(11_000_000_000, 2, 0, "odom")
        acc.add_event_json(event("e", 1, "EXPLORATION_STARTED", 10))
        acc.add_event_json(event("e", 2, "FRONTIER_EXHAUSTED", 10.5))
        acc.add_event_json(event("e", 3, "RETURN_SUCCEEDED", 11,
                                 dispatch_id=1, goal_uuid="a" * 32, terminal_status=4))
        result = acc.interval_metrics()
        self.assertEqual(validate_completion_crosscheck(result, {
            "episode_complete": True, "return_goal_uuid": "b" * 32
        })["status"], "RETURN_IDENTITY_MISMATCH")

    def test_cross_segment_distance_is_not_admitted(self):
        acc = EpisodeMetricAccumulator("e")
        for stamp, x in ((9.75, 0.0), (10.25, 0.1), (10.75, 0.2),
                         (11.25, 0.3), (11.75, 0.4)):
            acc.add_odom(int(stamp * 1e9), x, 0.0, "odom")
        acc.add_odom(12_250_000_000, 0.5, 0.0, "base_link")
        acc.add_event_json(event("e", 1, "EXPLORATION_STARTED", 10))
        acc.add_event_json(event("e", 2, "FRONTIER_EXHAUSTED", 12))
        acc.add_event_json(event("e", 3, "RETURN_SUCCEEDED", 12.25,
                                 dispatch_id=1, goal_uuid="a" * 32, terminal_status=4))
        result = acc.interval_metrics()
        self.assertEqual(result["distance_measurement_status"], "NOT_MEASURED")


if __name__ == "__main__":
    unittest.main()
