#!/usr/bin/env python3
"""Freeze the bounded Bookstore baseline comparison from immutable run evidence."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "TAG_CH2_BOOKSTORE_VERIFIED_BASELINE_RESTORE_20261214"
RAW = Path("/home/robot")
PREFIX = "TAG_CH2_BOOKSTORE_VERIFIED_BASELINE_RESTORE_20261214_"
RUNS = {
    96003: "S0_RUN96003", 96004: "S0_RUN96004", 96005: "S0_RUN96005",
    96006: "S0_RUN96006", 96007: "S0_RUN96007",
    96008: "S1_READINESS_RUN96008", 96009: "HIST_S1_RUN96009",
}


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write(name, data):
    (OUT / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def evidence(run):
    root = RAW / (PREFIX + RUNS[run])
    runtime = root / "bookstore/attempt/runtime"
    summary = read(runtime / "real_execution_summary.json") or {}
    observations = read(runtime / "navigation_readiness_observations.json") or []
    if not observations:
        observations = (read(runtime / "readiness_failure_diagnosis.json") or {}).get("observations", [])
    green = [row for row in observations if not row.get("readiness_failures")]
    scan = observations[-1].get("laser_scan", {}) if observations else {}
    sources = {
        "benchmark_log": runtime / "benchmark.log",
        "readiness_observations": runtime / "navigation_readiness_observations.json",
        "failure_diagnosis": runtime / "readiness_failure_diagnosis.json",
        "summary": runtime / "real_execution_summary.json",
    }
    return {
        "run_id": run, "raw_root": str(root),
        "runner_exit": read(root / "runner_exit.json"),
        "container_cleanup": read(root / "container_cleanup.json"),
        "readiness": read(runtime / "environment_ready.json"),
        "error": summary.get("error"), "recorded_summary_status": summary.get("status"),
        "summary_status_caveat": "96008 false PASS overwritten by old finally block" if run == 96008 else None,
        "explorer_start_requested": summary.get("start_requested", False),
        "green_observation_count": len(green),
        "green_span_ms": (green[-1]["relative_steady_time_ms"] - green[0]["relative_steady_time_ms"])
                         if green else 0,
        "last_scan": {k: scan.get(k) for k in ("message_count", "in_range_count", "finite_count", "nonfinite_count", "valid")},
        "last_readiness_failures": observations[-1].get("readiness_failures") if observations else None,
        "source": {name: str(path) for name, path in sources.items()},
        "source_integrity": {name: {"bytes": path.stat().st_size,
                                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                             for name, path in sources.items() if path.is_file()},
    }


def main():
    OUT.mkdir(exist_ok=True)
    data = {str(run): evidence(run) for run in RUNS}
    config = read(ROOT / "scripts/experiment1/config/experiment1_s1_staged_capture_v2.json")
    wrapper = ROOT / "scripts/experiment1/verified_bookstore_benchmark_launch.sh"
    base = {
        "historical_76002": {"launch": "/opt/benchmark_ws/launch.sh bookstore", "status": "HISTORICAL_SUCCESS",
                             "source": "TAG_CH2_OURS_ENDGAME_BOOKSTORE_PILOT_REPORT.md"},
        "historical_77002": {"spawn": [-4.956198621824216, 5.530404044356381, .11, -2.653717756491],
                             "status": "HISTORICAL_SUCCESS", "source": "TAG_CH2_E2_ENDGAME_MULTI_START_IMPLEMENTATION_REPORT.md"},
        "launch_sha256": "8813cea52654d9c1c880886f18f6007addbf59a55d0bdce9c29f7862dc829fdb",
        "image_id": "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59",
    }
    write("BOOKSTORE_HISTORICAL_SUCCESS_BASELINE.json", base)
    write("BOOKSTORE_SUCCESS_BASELINE_COMPARISON.json", {
        "historical": base, "current_wrapper_sha256": hashlib.sha256(wrapper.read_bytes()).hexdigest(),
        "current_configuration_id": config["configuration_id"], "cpu_lidar_override": 0,
        "current_S1_pose": config["scenes"]["bookstore"]["start_pose"],
        "observation": "S0 and historical E2 S1 pass; current S1 scan becomes all nonfinite",
        "note": "Current wrapper uses a temporary project view and is not byte identical to historical in-place spawn override",
    })
    write("BOOKSTORE_BASELINE_RESTORE_PLAN.json", {
        "status": "PARTIAL_BASELINE_RESTORE", "next_gate": "CURRENT_S1_VALID_SCAN_REQUIRED",
        "formal_exploration_authorized_by_readiness": False,
        "forbidden_shortcut": "Do not waive LaserScan or substitute historical S1 for current S1",
    })
    write("BOOKSTORE_S1_SPAWN_OVERRIDE_MANIFEST.json", {
        "wrapper": str(wrapper.relative_to(ROOT)), "wrapper_sha256": hashlib.sha256(wrapper.read_bytes()).hexdigest(),
        "original_image_launch_sha256": base["launch_sha256"],
        "current_S1": config["scenes"]["bookstore"]["start_pose"],
        "historical_S1": base["historical_77002"]["spawn"],
        "original_launch_unchanged": True,
        "runtime_confirmation": data["96008"]["source"]["benchmark_log"],
    })
    write("BOOKSTORE_RUNTIME_ATTEMPT_LEDGER.json", {
        "gazebo_starts": 5, "explorer_starts": 0, "formal_episodes": 0,
        "c1_problems": 0, "formal_c2_c3_queries": 0, "attempts": list(data.values()),
    })
    for name, key in [("BOOKSTORE_S0_BASELINE_READINESS.json", "96007"),
                      ("BOOKSTORE_S1_BASELINE_READINESS.json", "96008")]:
        item = data[key]
        write(name, {"status": "PASS" if key == "96007" and item["green_span_ms"] >= 10000 else "FAIL",
                     "evidence": item, "readiness_gate": "PERSISTENT_GETSTATE_AND_VALID_LASER_SCAN"})
    write("BOOKSTORE_FULL_EXPLORATION_RESULT.json", {
        "status": "NOT_RUN", "reason": "CURRENT_S1_READINESS_FAIL", "explorer_starts": 0,
        "frontier_exhausted": "NOT_RUN", "return_succeeded": "NOT_RUN", "stop": "NOT_RUN",
    })
    write("BOOKSTORE_C1_QUALIFICATION.json", {
        "status": "NOT_RUN", "strict_loaded_problems": 0, "current_S1_data_admitted": False,
    })
    write("BOOKSTORE_STAGED_SELECTION_V2.json", {
        "status": "NOT_RUN", "Early": 0, "Middle": 0, "Late": 0,
    })
    write("TAG_CH2_S1_CROSS_SCENE_COHORT_V3.json", {
        "status": "NOT_READY_FOR_C2C3_REVIEW", "corridor_93007": {"problems": 6, "planned_relations": 77},
        "corridor_94001": {"problems": 4, "planned_relations": 165},
        "corridor_total": {"problems": 10, "planned_relations": 242},
        "bookstore_current_S1": {"problems": 0, "status": "NOT_RUN"},
    })
    write("TAG_CH2_S1_REFERENCE_WORKLOAD_PLAN_V3.json", {
        "status": "ON_HOLD", "frozen_corridor_planned_relations": 242,
        "bookstore_current_S1_planned_relations": "NOT_AVAILABLE", "formal_queries_performed": 0,
    })
    write("TAG_CH2_TASK_TEST_MATRIX.json", {
        "status": "INCOMPLETE", "cases": [
            {"requirement": "S0 stable readiness", "status": "PASS", "run": 96007},
            {"requirement": "Current S1 stable readiness", "status": "FAIL", "run": 96008,
             "cause": "LASER_SCAN_NOT_FRESH_VALID"},
            {"requirement": "Historical S1 diagnostic readiness", "status": "PASS", "run": 96009},
            {"requirement": "C1 full exploration", "status": "NOT_RUN", "reason": "S1 gate failed"},
            {"requirement": "C2/C3", "status": "NOT_RUN"},
            {"requirement": "ROS identity", "status": "PASS", "source": data["96007"]["raw_root"]},
            {"requirement": "False PASS fix negative real ROS regression", "status": "NOT_RUN",
             "reason": "96008 exposed bug on previous source; fix tested statically and by passing 96009"},
            {"requirement": "Legacy V1 S1 scene preflight test", "status": "FAIL",
             "reason": "Historical V1 configuration expects old custom launcher SHA; no V1 file was altered"},
        ]})
    write("TAG_CH2_TASK_DELIVERY_RESULT.json", {
        "status": "INCOMPLETE", "final_gate": "PARTIAL_BASELINE_RESTORE",
        "algorithm_runtime_base_sha": "0f97f7d3784d1fd0519276976d5aa35aabe6f914",
        "explorer_sha": "11bf6c2a542d05c924d1902e1e72588f9932ece2",
        "git_delivery": "INCOMPLETE_RESULT_DELIVERY", "gazebo_starts": 5, "explorer_starts": 0,
    })
    (OUT / "TAG_CH2_BOOKSTORE_VERIFIED_BASELINE_RESTORE_REPORT.md").write_text(
        "# Bookstore verified baseline restore and S1 capture\n\n"
        "Status: **INCOMPLETE / PARTIAL_BASELINE_RESTORE**. Current S1 failed stable Readiness; "
        "no Explorer Start or formal C1 capture occurred.\n\n"
        "Historical original launch SHA `8813cea5…829fdb` was verified in the fixed Jazzy image. "
        "Run96007 S0 used the unmodified original launcher and passed 10.115 s stable readiness "
        "with 713 valid LaserScan ranges. Run96009 historical E2 S1 passed 10.115 s "
        "with 687 valid ranges. Run96008 current S1 (5.2, 5.6, 0.11, -pi/2) "
        "started with the verified original launch contents and a four-field temporary spawn override; "
        "after one 319-range frame the scan became 720/720 nonfinite, so G4 failed. "
        "Static center clearance is 2.750 m, which does not establish sensor visibility.\n\n"
        "96008's old prestart finally path erroneously overwrote the failure with a PASS summary/exit. "
        "The raw readiness diagnosis is authoritative and shows failure. The source has been corrected "
        "to retain the error; the corrected failure path has not been re-executed in real ROS. "
        "96005 failed because the first temporary launcher omitted `models/` and was cleaned; "
        "96006 had a 1-second stability check and is not accepted. 96003/96004 stopped before Gazebo.\n\n"
        "All seven run identities are retained. Gazebo starts: 5; Explorer Starts: 0; "
        "formal episodes: 0; C1 Problems: 0; C2/C3 queries: 0. "
        "S1 full exploration, staged selection and cross-scene admission are NOT_RUN/NOT_READY. "
        "Corridor data remain 10 Problems/242 planned relations.\n\n"
        "Offline focused tests: 18/18 PASS. The broader V1 S1 test currently fails its "
        "historical launcher SHA preflight after the prior task changed that launch script; "
        "this task did not rewrite the historical V1 configuration. The corrected "
        "negative readiness exit path has no new real ROS regression run.\n\n"
        "RUNTIME_DEPENDENCY_GIT_COVERAGE: PASS after explicit staging of all listed source and report files. "
        "CORE_READINESS_EVIDENCE_COMPLETE: PASS for S0 and historical S1, FAIL for current S1. "
        "FULL_DIAGNOSTIC_EVIDENCE_COMPLETE: PARTIAL; raw scan statistics and launcher log are available. "
        "Large raw logs stay under `/home/robot/TAG_CH2_BOOKSTORE_VERIFIED_BASELINE_RESTORE_20261214_*`.\n",
        encoding="utf-8")


if __name__ == "__main__":
    main()
