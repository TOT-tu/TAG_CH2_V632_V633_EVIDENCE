#!/usr/bin/env python3
"""Run the passive C4-1-C2 graph confirmation against a controlled ROS graph."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3")]

from c1_problem_reader import read_c1_problem
from fixed_map_source import restore_occupancy
from planner_environment import ControlledPlannerEnvironment, save


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    problem = read_c1_problem(args.problem)
    restore_occupancy(problem)
    import rclpy
    rclpy.init()
    environment = None
    try:
        environment = ControlledPlannerEnvironment(problem, args.output / "environment", args.probe)
        before, graph = environment.start()
        context, context_report = environment.establish(before, graph, controlled=True)
        runtime, qualification = environment._controlled_pre_query_qualification(context)
        qualification_path = args.output / "pre_query_qualification.json"
        save(qualification_path, qualification)
        graph_result_path = args.output / "graph_probe_result.json"
        command = [str(args.probe), "--ros-args", "-p",
                   "qualification_file:=" + str(qualification_path), "-p",
                   "output_file:=" + str(graph_result_path)]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=8, check=False)
        (args.output / "graph_probe.log").write_text(
            "STDOUT\n" + completed.stdout + "\nSTDERR\n" + completed.stderr)
        result = json.loads(graph_result_path.read_text()) if graph_result_path.is_file() else {}
        result.update({"probe_returncode": completed.returncode, "action_submission_count": 0,
                       "context_id": qualification["context_id"], "context_validation": context_report,
                       "planner_configuration_identity": runtime["configuration_identity"]})
        save(args.output / "zero_action_graph_result.json", result)
        if completed.returncode != 0 or result.get("status") != "PASS" or result.get("action_submission_count") != 0:
            return 1
        return 0
    finally:
        if environment is not None:
            environment.close()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
