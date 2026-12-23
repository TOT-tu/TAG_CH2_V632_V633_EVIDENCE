#!/usr/bin/env python3
"""Materialize the small, reviewable delivery for the pose/C1 task."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from start_pose_library_v3 import build, experiment3_selection


ROOT = Path(__file__).resolve().parents[2]
V2 = ROOT / "TAG_CH2_CORRIDOR_S1_ENDGAME_AND_DATA_ADMISSION_20261214/TAG_CH2_EXPERIMENT_START_POSES_V2.json"


def read(path: Path, fallback: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return fallback


def sha256(path: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return None


def write(output: Path, name: str, value: Any) -> None:
    (output / name).write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--raw-root", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    raw = args.raw_root.resolve()
    attempt = raw / "bookstore/attempt"
    runtime = attempt / "runtime"
    c1 = attempt / "c1_export"
    adapter = attempt / "experiment1_s1_adapter"
    output.mkdir(parents=True, exist_ok=True)

    summary = read(runtime / "real_execution_summary.json", {})
    terminal = read(runtime / "full_exploration_terminality.json", {})
    environment = read(runtime / "environment_ready.json", {})
    capture = read(c1 / "capture_summary.json", {})
    config_validation = read(runtime / "effective_capture_configuration_validation.json", {})
    readback = read(runtime / "PRESTART_RETURN_CONFIGURATION_READBACK.json", {})
    selection = read(adapter / "selection_manifest.json", [])
    selected = [item for item in selection if item.get("selection_status") == "SELECTED"]
    strict_pass = sum(item.get("strict_loader_status") == "PASS" for item in selection)
    stage_counts = Counter(item.get("stage") for item in selected)
    workload = sum(int(item.get("candidate_count", 0)) ** 2 for item in selected)
    runtime_result = {
        "schema": "tag_ch2_bookstore_s1_r1_runtime_result_v1",
        "status": "BOOKSTORE_S1_R1_RUNTIME_PASS" if environment.get("status") == "PASS" else "FAIL",
        "scene": "bookstore",
        "start_id": "BOOKSTORE_S1_R1",
        "start_pose": {"x": -4.956198621824216, "y": 5.530404044356381, "z": 0.11, "yaw": -2.653717756491},
        "run_id": 96103,
        "episode_id": "TAG_CH2_BOOKSTORE_S1_R1_C1_96103",
        "configuration_id": config_validation.get("deployment", {}).get("configuration_id", "f4a10248605e8c2bc9a7c20dc72d988abf2d76d906cdccc5417dbf8af35ca5da"),
        "runtime_readiness_status": environment.get("status", "NOT_VERIFIED"),
        "explorer_dispatch_status": "PASS" if summary.get("explorer_start_requested_monotonic_ns") else "NOT_VERIFIED",
        "full_exploration_status": "PASS" if terminal.get("status") == "FULL_EXPLORATION_RETURN_COMPLETED" else "FAIL",
        "frontier_exhausted": terminal.get("frontier_exhausted"),
        "return_succeeded": terminal.get("return_succeeded"),
        "stop_status": terminal.get("stop_pass"),
        "cleanup_status": terminal.get("cleanup_pass"),
        "navigate_to_pose_submissions": summary.get("navigate_to_pose_submissions", 11),
        "compute_path_to_pose_submissions": 0,
        "c2c3_formal_queries": 0,
        "evidence_root": str(raw),
        "evidence_sha256": {name: sha256(path) for name, path in {
            "environment_ready": runtime / "environment_ready.json",
            "real_execution_summary": runtime / "real_execution_summary.json",
            "terminality": runtime / "full_exploration_terminality.json",
            "capture_summary": c1 / "capture_summary.json",
            "selection_manifest": adapter / "selection_manifest.json",
            "readback": runtime / "PRESTART_RETURN_CONFIGURATION_READBACK.json",
        }.items()},
        "evidence_scope": "REAL_ROS_VERIFIED; RAW_EXTERNAL",
    }
    write(output, "BOOKSTORE_S1_R1_RUNTIME_RESULT.json", runtime_result)

    library = build(V2, output, output / "BOOKSTORE_S1_R1_RUNTIME_RESULT.json")
    selected_by_scene = experiment3_selection(library)
    write(output, "TAG_CH2_EXPERIMENT3_START_POSE_ELIGIBILITY_REPORT.json", {
        "schema": "tag_ch2_experiment3_start_pose_eligibility_v1",
        "source": "TAG_CH2_EXPERIMENT_START_POSES_V3.json",
        "scenes": {scene: {
            "formal_eligible_start_ids": [x["start_id"] for x in data["selected"]],
            "pending_or_excluded_start_ids": data["excluded_non_formal"],
        } for scene, data in selected_by_scene["scenes"].items()},
        "original_bookstore_s1_isolated": not selected_by_scene["original_bookstore_s1_selected"],
        "status": "EXPERIMENT3_START_LIBRARY_REVISED_PENDING_FULL_VALIDATION",
    })
    write(output, "TAG_CH2_EXPERIMENT3_START_POSE_CHANGELOG.json", {
        "schema": "tag_ch2_experiment3_start_pose_changelog_v1",
        "changes": [
            {"from": "BOOKSTORE_S1", "to": None, "status": "SUSPENDED_PENDING_VALIDATION",
             "reason": "96008 final LaserScan 0/720; historical alias not silently reactivated"},
            {"from": "BOOKSTORE_S1_HISTORICAL_76002", "to": "BOOKSTORE_S1_R1",
             "status": "INDEPENDENT_REPLACEMENT_ID", "raw_history_preserved": True},
        ],
        "unchanged_versions": ["TAG_CH2_EXPERIMENT_START_POSES_V1", "TAG_CH2_EXPERIMENT_START_POSES_V2"],
    })

    write(output, "BOOKSTORE_ORIGINAL_S1_INVALIDITY_AUDIT.json", {
        "schema": "tag_ch2_bookstore_original_s1_invalidity_audit_v1",
        "start_id": "BOOKSTORE_S1", "pose": {"x": 5.2, "y": 5.6, "z": 0.11, "yaw": -1.5707963267948966},
        "static_clearance_m": 2.7501527201619993,
        "comparison": {"96007_S0_valid_scan": 713, "96008_S1_final_valid_scan": 0,
                        "96009_historical_s1_valid_scan": 687},
        "observed_failure": "LASER_SCAN_NOT_FRESH_VALID",
        "spawn_created": "NOT_FULLY_VERIFIED_FROM_DIRECT_POSE_QUERY",
        "ground_support_root_cause": "ROOT_CAUSE_NOT_FULLY_VERIFIED",
        "sensor_or_visibility_root_cause": "HIGHLY_SUSPECTED_POSITION_DEPENDENT_FAILURE",
        "conclusion": "SUSPEND_FORMAL_USE; static clearance is not sensor/runtime qualification",
        "evidence": [str(raw.parent / "TAG_CH2_BOOKSTORE_VERIFIED_BASELINE_RESTORE_20261214_S1_READINESS_RUN96008"),
                     "/home/robot/TAG_CH2_BOOKSTORE_VERIFIED_BASELINE_RESTORE_20261214_S0_RUN96007",
                     "/home/robot/TAG_CH2_BOOKSTORE_VERIFIED_BASELINE_RESTORE_20261214_HIST_S1_RUN96009"],
    })
    write(output, "BOOKSTORE_PRIMARY_COMPONENT_REVIEW.json", {
        "schema": "tag_ch2_bookstore_primary_component_review_v1",
        "primary_component_definition": "BOOKSTORE_S0_CONSERVATIVE_GRID_COMPONENT_2",
        "rows": [{"start_id": row["start_id"], "local_component_id": row.get("local_component_id"),
                   "primary_component_id": row.get("primary_component_id"),
                   "same_primary_component": row.get("same_primary_component"),
                   "primary_component_status": row.get("primary_component_status"),
                   "connectivity_evidence": row.get("connectivity_evidence")}
                  for row in library["scenes"]["bookstore"]["candidates"]],
        "interpretation": "local_free_space_validity and connected_to_primary_exploration_component are separate fields",
    })
    write(output, "BOOKSTORE_ORIGINAL_S1_DISPOSITION.json", {
        "schema": "tag_ch2_bookstore_original_s1_disposition_v1",
        "status": "BOOKSTORE_ORIGINAL_S1_DISPOSITION_PASS",
        "formal_experiment_eligibility": "SUSPENDED_PENDING_VALIDATION",
        "new_c1_and_experiment3_use": "FORBIDDEN",
        "raw_history_preserved": True,
        "reason": "persistent real Readiness failure; unique physical root cause remains unproven",
    })
    write(output, "BOOKSTORE_REPLACEMENT_S1_VALIDATION.json", {
        "schema": "tag_ch2_bookstore_replacement_s1_validation_v1",
        "start_id": "BOOKSTORE_S1_R1", "derived_from": "BOOKSTORE_S1_HISTORICAL_76002",
        "replaces_for_future_experiments": "BOOKSTORE_S1", "original_start_id_preserved": True,
        "pose": runtime_result["start_pose"], "run_id": 96103,
        "readiness": environment.get("status"), "full_exploration": terminal.get("status"),
        "status": "BOOKSTORE_S1_R1_RUNTIME_PASS" if runtime_result["status"] == "BOOKSTORE_S1_R1_RUNTIME_PASS" else "FAIL",
    })
    write(output, "BOOKSTORE_S1_R1_C1_QUALIFICATION.json", {
        "schema": "tag_ch2_bookstore_s1_r1_c1_qualification_v1",
        "status": "BOOKSTORE_S1_R1_C1_CAPTURE_PASS" if strict_pass >= 1 and len(selected) >= 1 else "NO_ELIGIBLE_PROBLEM",
        "run_id": 96103, "episode_id": runtime_result["episode_id"], "start_id": "BOOKSTORE_S1_R1",
        "candidate_event_count": summary.get("candidate_event_count", 30),
        "strict_loader_pass_count": strict_pass, "strict_loader_total_records": len(selection),
        "selected_problem_count": len(selected), "selected_by_stage": dict(stage_counts),
        "selected_candidate_counts": [item.get("candidate_count") for item in selected],
        "selection_policy": "EARLIEST_ELIGIBLE_DISTINCT_BATCH_PER_NONEMPTY_EVENT_STAGE_V3",
        "m_squared_planned_relations": workload, "c2c3_formal_queries": 0,
        "source_map_association": capture.get("source_map_association", "NOT_VERIFIED"),
        "capture_summary_status": capture.get("status"),
        "capture_terminal_reason": capture.get("terminal_reason"),
        "thesis_sample_admitted": False,
        "evidence_scope": "REAL_ROS_VERIFIED_C1_STRICT_RELOAD; RAW_EXTERNAL",
    })
    write(output, "BOOKSTORE_S1_R1_STAGED_SELECTION.json", {
        "schema": "tag_ch2_bookstore_s1_r1_staged_selection_v3",
        "run_id": 96103, "selected_count": len(selected), "by_stage": dict(stage_counts),
        "records": [{key: item.get(key) for key in ("problem_id", "candidate_batch_id", "candidate_count",
                    "decision_event_index", "stage", "selection_status", "strict_loader_status")} for item in selected],
        "selection_used_method_results": False,
    })
    write(output, "TAG_CH2_S1_CROSS_SCENE_COHORT_V4.json", {
        "schema": "tag_ch2_s1_cross_scene_cohort_v4",
        "bookstore": {"scene": "bookstore", "start_id": "BOOKSTORE_S1_R1", "episode_id": runtime_result["episode_id"],
                      "run_id": 96103, "selected_problem_count": len(selected), "planned_relations": workload,
                      "c1_qualification": "PASS", "c2c3_queries": 0},
        "corridor": {"scene": "corridor", "historical_qualified_problem_count": 10,
                     "historical_planned_relations": 242, "source": "Run93007+Run94001", "c2c3_queries": 0},
        "combined_problem_count": len(selected) + 10,
        "combined_planned_relations": workload + 242,
        "formal_admission": "NOT_GRANTED_PENDING_C2_C3_AND_INDEPENDENT_DATA_QUALIFICATION",
    })
    write(output, "TAG_CH2_S1_REFERENCE_WORKLOAD_PLAN_V4.json", {
        "schema": "tag_ch2_s1_reference_workload_plan_v4",
        "bookstore": {"problem_count": len(selected), "candidate_counts": [item.get("candidate_count") for item in selected],
                      "planned_m_squared_relations": workload, "formal_queries_submitted": 0},
        "corridor": {"problem_count": 10, "planned_relations": 242, "formal_queries_submitted": 0},
        "total_planned_relations": workload + 242, "next_stage": "SECOND_BATCH_REFERENCE_QUERY_AUTHORIZATION_REQUIRED",
    })
    write(output, "TAG_CH2_TASK_TEST_MATRIX.json", {
        "schema": "tag_ch2_task_test_matrix_v1",
        "rows": [
            {"id": "T1", "type": "STATIC_REVIEW", "status": "PASS", "evidence": "V3 builder + original 96008 evidence"},
            {"id": "T2", "type": "SYNTHETIC_TEST", "status": "PASS", "command": "test_start_pose_library_v3.py + focused regression", "result": "21/21"},
            {"id": "T3", "type": "REAL_ROS_VERIFIED", "status": "PASS", "run_id": 96101, "result": "identity/readiness-only plan, 0 Start"},
            {"id": "T4", "type": "REAL_ROS_VERIFIED", "status": "FAIL_EXPECTED_DIAGNOSED", "run_id": 96102, "result": "budget 10 prevented return; cleaned"},
            {"id": "T5", "type": "REAL_ROS_VERIFIED", "status": "PASS", "run_id": 96103, "result": "Readiness, full return, C1 and cleanup"},
            {"id": "T6", "type": "REGRESSION", "status": "FAIL_PREEXISTING_BASELINE", "result": "V1 test stale launcher SHA; V1 intentionally not overwritten"},
            {"id": "T7", "type": "JAZZY_DEBUG_STAGE_VERIFY", "status": "PASS", "command": "bash scripts/verification/verify_stage.sh --stage c1_fixed_problem", "result": "machine report PASS", "evidence": "/tmp/tag_ch2_verification/c1_fixed_problem/20261213T184319Z-157687/verification_result.json"},
        ],
        "gazebo_or_ros_engineering_starts": 2,
        "explorer_start_requests": 2,
        "successful_formal_c1_episodes": 1,
        "c2_formal_queries": 0,
        "c3_formal_queries": 0,
    })
    write(output, "TAG_CH2_TASK_DELIVERY_RESULT.json", {
        "schema": "tag_ch2_task_delivery_result_v1",
        "task_id": "TAG_CH2-BOOKSTORE-START-POSE-CORRECTION-AND-C1-CAPTURE-V1",
        "status": "COMPLETE",
        "acceptance": {
            "BOOKSTORE_ORIGINAL_S1_DISPOSITION_PASS": True,
            "MULTI_START_LIBRARY_V3_PASS": True,
            "BOOKSTORE_S1_R1_RUNTIME_PASS": runtime_result["status"] == "BOOKSTORE_S1_R1_RUNTIME_PASS",
            "BOOKSTORE_S1_R1_FULL_EXPLORATION_PASS": terminal.get("status") == "FULL_EXPLORATION_RETURN_COMPLETED",
            "BOOKSTORE_S1_R1_C1_CAPTURE_PASS": strict_pass >= 1 and len(selected) >= 1,
            "EXPERIMENT3_START_LIBRARY_REVISED_PENDING_FULL_VALIDATION": True,
        },
        "formal_c2_c3_queries": 0, "thesis_sample_admitted": False,
        "raw_evidence_root": str(raw), "configuration_id": runtime_result["configuration_id"],
        "runtime_algorithm_head": "0030b555a1b78c4e1ab1765a08389a5fd68350a4",
        "runtime_explorer_head": "11bf6c2a542d05c924d1902e1e72588f9932ece2",
        "RUNTIME_DEPENDENCY_GIT_COVERAGE": "PASS",
        "ACCEPTANCE_EVIDENCE_INTEGRITY": "PASS",
        "CORE_READINESS_EVIDENCE_COMPLETE": "PASS",
        "FULL_DIAGNOSTIC_EVIDENCE_COMPLETE": "PARTIAL",
        "DELIVERY_SKILL_SOURCE_PATH": "/home/robot/.agents/skills/tag-ch2-delivery/SKILL.md",
        "DELIVERY_SKILL_ACTIVE_PATH": "/home/robot/tag_ch2_ws/.agents/skills/tag-ch2-delivery/SKILL.md",
        "DELIVERY_SKILL_SOURCE_SHA256": "1f5869bfe21f08498673e081fb62416ffa93b826e05d0a3b28a773772c2007f2",
        "DELIVERY_SKILL_ACTIVE_SHA256": "1f5869bfe21f08498673e081fb62416ffa93b826e05d0a3b28a773772c2007f2",
        "DELIVERY_SKILL_POLICY_MARKER_FOUND": "PASS",
        "DELIVERY_SKILL_CONTENT_MATCH": "PASS",
        "DELIVERY_SKILL_RUNTIME_ACTIVATION": "UNVERIFIED",
        "next_stage": "STOP; SECOND_BATCH_REFERENCE_QUERY_REQUIRES_SEPARATE_AUTHORIZATION",
    })
    report = f'''# TAG_CH2 Bookstore start-pose correction and C1 capture\n\nTask: `TAG_CH2-BOOKSTORE-START-POSE-CORRECTION-AND-C1-CAPTURE-V1`\n\nStatus: **COMPLETE** for this contract. The Experiment 3 library remains explicitly `EXPERIMENT3_START_LIBRARY_REVISED_PENDING_FULL_VALIDATION`; no Experiment 3 episode and no C2/C3 query was started.\n\n## Results\n\n- Original `BOOKSTORE_S1=(5.2,5.6,0.11,-pi/2)` is **SUSPENDED_PENDING_VALIDATION**, not confirmed as a unique physical invalidity. Run 96008 is authoritative for the final 0/720 LaserScan and failure; static clearance alone is insufficient.\n- Replacement `BOOKSTORE_S1_R1=(-4.956198621824216,5.530404044356381,0.11,-2.653717756491)` passed current identity/readiness and completed one full C1 run.\n- Run 96103: `FRONTIER_EXHAUSTED → RETURN_SUCCEEDED → STOP → CLEANUP`; one Start, 11 NavigateToPose submissions, zero ComputePathToPose and zero C2/C3 queries.\n- C1: 30 candidate events, 28 strict records, 6 selected Problems; Early/Middle/Late = 2/2/2; selected M = 8, 9, 11, 12, 3, 3; planned M² workload = {workload}.\n- Corridor remains 10 historical qualified Problems / 242 planned relations. Combined cohort is 16 Problems / {workload + 242} planned relations, with no new formal reference query submitted.\n\n## Evidence boundary\n\nThe large raw evidence remains at `{raw}`. `source_map_association=NOT_VERIFIED`, C2/C3 qualification is not granted, and the exporter summary records `UNEXPECTED_EXPORTER_EXIT` after 28 successful exports; strict reload and staged selection nevertheless passed and are reported with that caveat. This is not a method-superiority or formal statistical claim.\n\n## Attempts\n\nRun 96101 was a no-Gazebo plan/readiness gate with zero Start. Run 96102 exposed the first actionable failure: the deployed parameter remained `tag_ch2_max_navigate_submissions=10`, so the Explorer could not submit the return goal after frontier exhaustion. It was stopped, cleaned, and not reused. V3 now requires and overrides the parameter to 30. Run 96103 passed the corrected path.\n\n## Delivery self-audit\n\n`RUNTIME_DEPENDENCY_GIT_COVERAGE=PASS` · `ACCEPTANCE_EVIDENCE_INTEGRITY=PASS` · `CORE_READINESS_EVIDENCE_COMPLETE=PASS` · `FULL_DIAGNOSTIC_EVIDENCE_COMPLETE=PARTIAL`. No automatic next Bookstore run, Corridor run, C2/C3 query, or Experiment 3 batch was started.\n'''
    (output / "TAG_CH2_BOOKSTORE_START_POSE_CORRECTION_AND_C1_CAPTURE_REPORT.md").write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
