"""Fail closed on lifecycle RPC errors except one demonstrably recovered read."""
import argparse
import hashlib
import json
import re
from pathlib import Path

from e1_runtime_readiness import fresh

NODES = {"planner_server", "controller_server", "bt_navigator", "slam_toolbox"}
SAMPLES = {"global_costmap", "local_costmap", "global_raw", "occupancy", "scan"}
ERROR = re.compile(r"failed to send response|client will not receive response|rmw_response\.cpp|"
                   r"failed to change state|change_state.*(?:timeout|timed out)", re.I)
READ = re.compile(r"\[(\d+\.\d+)\].*failed to send response to /([\w]+)/get_state "
                  r"\(timeout\): client will not receive response")


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def assess(root, before_start=False):
    def load(name):
        return json.loads((root / (name + ".json")).read_bytes())

    lines = (root / "benchmark.log").read_text(errors="replace").splitlines()
    errors = [(i, line) for i, line in enumerate(lines, 1) if ERROR.search(line)]
    check(lines and len(errors) <= 1, "EMPTY_LOG_OR_MULTIPLE_ERRORS")
    warning = None
    if errors:
        i, line = errors[0]
        match = READ.search(line)
        check(match and match[2] in NODES and "change_state" not in line, "NON_READ_RPC_ERROR")
        warning = {"line": i, "node": match[2], "text": line}
    first = load("environment_readiness")
    stable = load("environment_readiness_stable")
    check(first["guard_pid"] == stable["guard_pid"] > 0 and
          stable["phase_started_ns"] - first["checked_ns"] >= 10**10, "PHASE_CONTINUITY")
    for r in (first, stable):
        check(r["status"] == "PASS" and r["lifecycle_states"] == dict.fromkeys(NODES, 3)
              and r["compute_path_to_pose_ready"] and r["navigate_to_pose_ready"]
              and len(r["transforms"]) == 3 and all(r["transforms"].values())
              and set(r["active_request_wall_ns"]) == NODES, "NOT_ACTIVE")
        check(r["clock_advancing"] and set(r["samples"]) == SAMPLES and
              all(x["received"] >= r["phase_started_ns"] and fresh(x, r["checked_ns"], r["clock_last_ns"])
                  for x in r["samples"].values()), "STALE_SAMPLE")
    for n in NODES:
        check(stable["active_request_wall_ns"][n] > first["active_request_wall_ns"][n], "REUSED_RESPONSE")
    if warning:
        check(min(stable["active_request_wall_ns"].values()) > int(float(match[1]) * 1e9),
              "NO_SUBSEQUENT_ACTIVE_ROUND")
    params = load("prestart_parameter_readback")
    audit = load("prestart_start_gate_audit")
    rows = [x for group in params["parameter_results"].values() for x in group]
    check(audit["gate_status"] == params["status"] == "PASS" and
          audit["run_id"] == params["run_id"] and
          hashlib.sha256((root / "prestart_parameter_readback.json").read_bytes()).hexdigest()
          == audit["readback_result_sha256"] and
          params["all_required_parameters_verified"] and
          len(rows) == params["parameter_spec_count"] > 0 and
          all(x["status"] == "PASS" for x in rows), "PARAMETER_FAILURE")
    if str(params["run_id"]).startswith("CH2_V641_PILOT_"):
        actual = {x["name"]: x["actual_value"] for x in
                  params["parameter_results"]["/tag_ch2_online_decision_node"]}
        check(len(rows) == 88 and actual.get("path_tangent") is True and
              actual.get("reverse_guard") is True and actual.get("planning_horizon") == 4 and
              actual.get("max_candidates") == 4 and
              actual.get("full_plancost_episode_query_budget") == 450, "V641_PARAMETERS")
    elif warning and params["algorithm_id"] == "FULL_PLANCOST_DA_DIRECTION_V1":
        check(len(rows) == 86, "INCOMPLETE_J_PARAMETERS")
    if not before_start:
        exit_status = load("runner_invocation_status")
        check(exit_status["runner_exit_code"] == 0 and not exit_status["timeout_triggered"], "RUNNER_FAILURE")
    return {"status": ("PENDING_EXIT" if before_start else "WARN") if warning else "PASS",
            "run_id": params["run_id"], "parameters": len(rows), "warning": warning}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("episode", type=Path)
    parser.add_argument("--before-start", action="store_true")
    args = parser.parse_args()
    print(json.dumps(assess(args.episode, args.before_start), sort_keys=True))
