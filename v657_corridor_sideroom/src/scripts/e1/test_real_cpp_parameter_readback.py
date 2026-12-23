#!/usr/bin/env python3
"""Real C++ node parameter-contract test; requires a sourced Jazzy overlay."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time

import rclpy
from rcl_interfaces.srv import GetParameters, ListParameters


ROOT = Path(__file__).resolve().parents[2]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--install-prefix", required=True, type=Path)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--domain-id", required=True)
    parser.add_argument("--strategy", default="FULL_PLANCOST_DA_DIRECTION_V1")
    parser.add_argument("--candidate-gain-exponent", type=float, default=0.0)
    args = parser.parse_args()
    executable = args.install_prefix / "tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_online_decision_node"
    if not executable.is_file():
        raise SystemExit(f"missing real C++ executable: {executable}")
    names = [
        "candidate_gain_exponent", "cleanup_timeout_s", "corridor_half_width_m", "cost_epsilon",
        "cost_max_age_s", "decision_cycle_duration_s", "distance_weight", "dp_budget",
        "episode_query_budget", "gain_exponent", "max_candidates", "max_refreezes", "occupied_threshold",
        "oracle_cleanup_wait_timeout_s", "oracle_query_wait_timeout_s", "output_directory",
        "phase1_alpha", "planner_action_name", "planner_id", "planner_use_start",
        "planning_horizon", "prepare_timeout_s", "query_budget", "query_deadline_s",
        "required_source_revision", "risk_max_age_s", "risk_weight_navigation_cost",
        "risk_weight_occupied", "risk_weight_unknown", "run_id", "sensor_range_m",
        "server_wait_timeout_s", "use_sim_time",
    ]
    command = ["ros2", "run", "tag_ch2_ros_adapter", "tag_ch2_online_decision_node", "--ros-args",
               "-p", "use_sim_time:=true", "-p", f"required_source_revision:={args.source_revision}",
               "-p", "output_directory:=/tmp/tag_ch2_real_cpp_parameter_readback",
               "-p", f"tag_ch2_selection_strategy:={args.strategy}",
               "-p", "distance_weight:=1.0", "-p", "sensor_range_m:=0.0", "-p", "gain_exponent:=0.0",
               "-p", f"candidate_gain_exponent:={args.candidate_gain_exponent}",
               "-p", "run_id:=1", "-p", "max_candidates:=4", "-p", "planning_horizon:=3",
               "-p", "query_budget:=16", "-p", "episode_query_budget:=450", "-p", "dp_budget:=32",
               "-p", "phase1_alpha:=0.4"]
    log_path = args.output.with_suffix(".node.log")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("wb") as log:
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                   preexec_fn=os.setsid)
    result = {"schema": "tag_ch2_real_cpp_parameter_readback_test_v1", "source_revision": args.source_revision,
              "binary_sha256": sha256(executable), "domain_id": str(args.domain_id),
              "node": "/tag_ch2_online_decision_node", "requested_parameter_count": len(names)}
    try:
        rclpy.init()
        node = rclpy.create_node("tag_ch2_real_cpp_parameter_readback_test")
        list_client = node.create_client(ListParameters, "/tag_ch2_online_decision_node/list_parameters")
        get_client = node.create_client(GetParameters, "/tag_ch2_online_decision_node/get_parameters")
        ready = list_client.wait_for_service(timeout_sec=15.0) and get_client.wait_for_service(timeout_sec=15.0)
        result["service_ready"] = ready
        if not ready:
            raise RuntimeError("real C++ parameter services not ready")
        list_request = ListParameters.Request(); list_request.depth = 0
        list_future = list_client.call_async(list_request)
        rclpy.spin_until_future_complete(node, list_future, timeout_sec=10.0)
        listed = sorted(list_future.result().result.names)
        result["listed_names"] = listed
        result["max_refreezes_declared"] = "max_refreezes" in listed
        request = GetParameters.Request(); request.names = names
        future = get_client.call_async(request)
        rclpy.spin_until_future_complete(node, future, timeout_sec=10.0)
        values = future.result().values if future.done() and future.result() else []
        by_name = dict(zip(names, values))
        cge_actual = by_name["candidate_gain_exponent"].double_value if "candidate_gain_exponent" in by_name else None
        ge_actual = by_name["gain_exponent"].double_value if "gain_exponent" in by_name else None
        mr_actual = by_name["max_refreezes"].integer_value if "max_refreezes" in by_name else None
        result["returned_count"] = len(values)
        result["expected_candidate_gain_exponent"] = args.candidate_gain_exponent
        result["actual_candidate_gain_exponent"] = cge_actual
        result["actual_gain_exponent"] = ge_actual
        result["actual_max_refreezes"] = mr_actual
        cge_ok = (cge_actual is not None and abs(cge_actual - args.candidate_gain_exponent) <= 1e-9)
        ge_ok = (ge_actual is not None and abs(ge_actual - 0.0) <= 1e-9)
        mr_ok = (mr_actual == 0 and "max_refreezes" in listed)
        result["status"] = "PASS" if (len(values) == len(names) and cge_ok and ge_ok and mr_ok) else "FAIL"
        node.destroy_node(); rclpy.shutdown()
    finally:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("status") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
