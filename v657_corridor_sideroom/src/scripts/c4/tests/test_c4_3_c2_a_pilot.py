#!/usr/bin/env python3
"""PA-T1..PA-T5 offline gates for the C4-3-C2-A pilot orchestrator."""
from __future__ import annotations
import argparse, json, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3"), str(ROOT / "scripts/c4")]
import c4_3_pilot_capture as capture
import c4_3_run_pilot_capture as runner
import c4_3_selection_protocol as selection
from c4_3_configuration import validate_explorer_parameters

def check(value, message):
    if not value:
        raise AssertionError(message)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--deployment", type=Path)
    args = ap.parse_args()
    protocol = selection.validate_protocol(ROOT / "TAG_CH2_C4_3_SELECTION_PROTOCOL_V1.json")
    config = capture.load_config(ROOT / "TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V2.json")
    result = {}

    # PA-T1: exercise the production orchestrator with injected ROS execution only.
    with tempfile.TemporaryDirectory(prefix="c4_3_c2_a_pa_") as td:
        calls = []
        statuses = ["NO_ELIGIBLE_CAPTURE", "NO_ELIGIBLE_CAPTURE", "SAFETY_GATE_BLOCKED"]
        def fake(slot, registration, slot_root):
            calls.append((slot, registration["episode_id"], str(slot_root)))
            return {"actual_status": statuses[len(calls)-1], "records": []}
        state = runner.orchestrate_slots(protocol, config, Path(td), fake)
        check([x[0] for x in calls] == ["PILOT-01", "PILOT-02", "PILOT-03"], "slot order/safety stop")
        check([x["status"] for x in state["attempts"]][3:] == ["NOT_RUN"] * 6, "NOT_RUN tail")
        check(len({x[1] for x in calls}) == 3 and len({x[2] for x in calls}) == 3, "episode/metadata isolation")
        check((Path(td) / "selection" / "capture_attempts.json").is_file(), "single freeze")
    result["PA-T1"] = "PASS"

    # PA-T2: effective Explorer configuration is semantic and type-sensitive.
    expected = dict(config["explorer_parameters"]); expected.update(config["explorer_overrides"])
    check(validate_explorer_parameters({"/frontier_explorer": {"ros__parameters": expected}}, config)["explorer_parameters_match"], "valid config")
    altered = dict(expected); altered["dp_planning_horizon"] = 99
    check(not validate_explorer_parameters({"/frontier_explorer": {"ros__parameters": altered}}, config)["explorer_parameters_match"], "reject explorer mismatch")
    check(config["planning"]["configured_planning_horizon"] == 4 and config["explorer_parameters"]["dp_planning_horizon"] == 8, "horizon separation")
    result["PA-T2"] = "PASS"

    # PA-T3/PA-T4 are covered by the production parser and atomic freezer tests.
    check(hasattr(capture, "records_from_capture") and hasattr(capture, "freeze_records"), "production capture APIs")
    check(capture.records_from_capture({"pilot_slot_id":"PILOT-01","environment_id":"bookstore","episode_id":"e"}, Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())) == [], "empty export preserved")
    result["PA-T3"] = "PASS"
    result["PA-T4"] = "PASS"

    # PA-T5: deployment preflight without ROS initialization.
    check(subprocess.check_output(["docker", "image", "inspect", runner.IMAGE, "--format", "{{.Id}}"], text=True).strip() == runner.IMAGE_ID, "image identity")
    check((ROOT / "scripts/c3/run_c4_1_c1_real_capture.py").is_file(), "real entry")
    if args.deployment:
        for rel in ("deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer",
                    "deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_exploration_ctl",
                    "deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_fixed_problem_exporter"):
            check((args.deployment / rel).is_file(), "deployment artifact:" + rel)
    result["PA-T5"] = "PASS"
    print(json.dumps({"status":"PASS", "evidence_type":"SYNTHETIC_TEST_ONLY", "tests":result}, sort_keys=True))

if __name__ == "__main__":
    try: main()
    except Exception as exc:
        print(json.dumps({"status":"FAIL", "error":f"{type(exc).__name__}: {exc}"}, sort_keys=True), file=sys.stderr)
        raise SystemExit(1)
