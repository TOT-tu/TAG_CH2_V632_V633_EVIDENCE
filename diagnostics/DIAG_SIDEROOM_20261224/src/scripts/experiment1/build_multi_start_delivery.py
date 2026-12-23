#!/usr/bin/env python3
"""Build the small, reviewable delivery index for the S1 recovery task.

The large ROS/Gazebo evidence remains outside the repository.  This tool only
copies the frozen pose-library outputs and derives compact, source-linked
summaries from the immutable attempt directories.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
from pathlib import Path


RAW = Path("/home/robot/TAG_CH2_MULTI_START_AND_FULL_CAPTURE_RECOVERY_20261213")


def load(path: Path, default=None):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def compact_corridor_evidence() -> dict:
    root = RAW / "corridor_s1_full" / "attempt"
    summary = load(root / "runtime" / "real_execution_summary.json", {})
    authority = load(root / "runtime" / "sampling_authority.json", {})
    pool = load(root / "c1_export" / "snapshot_pool_manifest.json", {})
    capture = load(root / "c1_export" / "capture_summary.json", {})
    cleanup = load(root / "runtime" / "process_cleanup.json", [])
    events = [json.loads(line) for line in (root / "c1_export" / "decision_event_index.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    capture_events = [json.loads(line) for line in (root / "c1_export" / "capture_events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    return {
        "task_id": "TAG_CH2-MULTI-START-LIBRARY-AND-FULL-CAPTURE-RUNTIME-RECOVERY-V1",
        "status": summary.get("status"),
        "run_id": summary.get("run_id"),
        "episode_id": "TAG_CH2_MULTI_START_CORRIDOR_S1_FULL_93007",
        "source_revision": "d9b73d0c204a5f7b255246f3d387109a31a72554",
        "explorer_revision": "11bf6c2a542d05c924d1902e1e72588f9932ece2",
        "evidence_scope": "REAL_ROS_VERIFIED",
        "raw_evidence_root": str(root),
        "identity": {
            "configuration_validation": "runtime/effective_capture_configuration_validation.json",
            "pre_start_gate": "runtime/pre_start_gate.json",
            "explorer_identity": "runtime/explorer_identity.json",
            "explorer_parameters": "runtime/explorer_parameters.yaml",
        },
        "exploration": {
            "frontier_exhaustion": summary.get("frontier_exhaustion_observed"),
            "return_to_start": summary.get("return_to_start_observed"),
            "return_to_start_status": summary.get("return_to_start_status"),
            "capture_termination_reason": summary.get("capture_termination_reason"),
            "full_exploration_status": summary.get("full_exploration_status"),
            "stop_status": summary.get("stop_status"),
            "active_nonterminal_goals_after_stop": summary.get("active_nonterminal_goals_after_stop"),
            "navigate_to_pose_dispatch_counts": summary.get("navigate_to_pose_dispatch_counts"),
            "unique_server_goals": summary.get("navigate_to_pose_unique_server_goals"),
        },
        "capture": {
            "unique_candidate_events": summary.get("candidate_event_count"),
            "successful_c1": summary.get("snapshot_success_count"),
            "rejected_events": summary.get("snapshot_rejection_count"),
            "production_sampling_authority": authority,
            "pool_manifest": {
                "event_count": pool.get("event_count"),
                "middle_stream_seen": pool.get("middle_stream_seen"),
                "capacity": pool.get("pool_capacity"),
                "retained_event_indices": pool.get("retained_event_indices"),
                "selection_basis": pool.get("selection_basis"),
                "method_results_used": pool.get("method_results_used"),
            },
            "capture_summary": {
                "received_candidate_batch_count": capture.get("received_candidate_batch_count"),
                "successful_export_count": capture.get("successful_export_count"),
                "rejected": capture.get("rejected"),
                "compute_path_to_pose_submitted": capture.get("compute_path_to_pose_submitted"),
                "navigate_to_pose_submitted": capture.get("navigate_to_pose_submitted"),
            },
        },
        "cleanup": cleanup,
        "event_index_sha256": sha256(root / "c1_export" / "decision_event_index.jsonl"),
        "capture_events_sha256": sha256(root / "c1_export" / "capture_events.jsonl"),
        "event_index": events,
        "captured_event_count": len(capture_events),
        "method_participation": "NOT_TESTED_COMMON_EXPLORER_CAPTURE",
    }


def build_delivery(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    library = RAW / "multi_start_library"
    for name in (
        "TAG_CH2_EXPERIMENT_START_POSES_V1.json",
        "TAG_CH2_EXPERIMENT_START_POSES_V1.csv",
        "TAG_CH2_START_POSE_GEOMETRY_VALIDATION.json",
        "TAG_CH2_START_POSE_CONNECTIVITY_REPORT.json",
    ):
        if name.endswith(".csv"):
            (destination / name).write_text(
                (library / name).read_text(encoding="utf-8").replace("\r\n", "\n"),
                encoding="utf-8",
            )
        else:
            shutil.copy2(library / name, destination / name)
    (destination / "figures").mkdir(exist_ok=True)
    for name in ("BOOKSTORE_START_POSES.png", "CORRIDOR_START_POSES.png"):
        shutil.copy2(library / "figures" / name, destination / "figures" / name)

    bookstore = RAW / "bookstore_s1_prestart" / "attempt_06"
    bookstore_summary = load(bookstore / "runtime" / "real_execution_summary.json", {})
    bookstore_ready = load(bookstore / "runtime" / "environment_ready.json", {})
    write_json(destination / "TAG_CH2_S1_LAUNCH_RECOVERY_RESULT.json", {
        "task_id": "TAG_CH2-MULTI-START-LIBRARY-AND-FULL-CAPTURE-RUNTIME-RECOVERY-V1",
        "status": "PASS",
        "evidence_scope": "REAL_ROS_VERIFIED",
        "scene": "bookstore",
        "run_id": 93006,
        "episode_id": "TAG_CH2_MULTI_START_BOOKSTORE_S1_PRESTART_93006",
        "actual_gazebo_environment_starts": 1,
        "explorer_starts": 0,
        "navigate_to_pose": 0,
        "c2_queries": 0,
        "environment_ready_status": bookstore_ready.get("status"),
        "readiness_evidence": "bookstore_s1_prestart/attempt_06/runtime/environment_ready.json",
        "process_cleanup_evidence": "bookstore_s1_prestart/attempt_06/runtime/process_cleanup.json",
        "raw_runner_status_before_source_correction": bookstore_summary.get("status"),
        "source_correction": "The common finally block now preserves BOOKSTORE_S1_PRESTART_RECOVERY_PASS; no new ROS run was made after this correction.",
        "remaining_scope": "No Explorer Start or navigation was authorized in Bookstore S1.",
    })

    corridor = compact_corridor_evidence()
    write_json(destination / "TAG_CH2_CORRIDOR_S1_FULL_EXPLORATION_RESULT.json", corridor)
    write_json(destination / "TAG_CH2_CORRIDOR_S1_SELECTED_PROBLEMS.json", {
        "status": "PARTIAL_NO_FINAL_STAGE_SELECTION",
        "evidence_scope": "REAL_ROS_VERIFIED",
        "reason": "Return-to-start and natural full-exploration completion were not observed; no formal stage-qualified selection is claimed.",
        "event_index_path": "TAG_CH2_CORRIDOR_S1_EVENT_INDEX.csv",
        "successful_c1_count": corridor["capture"]["successful_c1"],
        "unique_event_count": corridor["capture"]["unique_candidate_events"],
        "selected_problem_ids": [
            row.get("problem_id") for row in corridor["event_index"] if row.get("retained_by_pool") and row.get("problem_id")
        ],
        "stage_rule": "N=unique decision events; stage classification is not promoted to formal samples until full exploration completes.",
    })

    with (destination / "TAG_CH2_CORRIDOR_S1_EVENT_INDEX.csv").open("w", newline="", encoding="utf-8") as stream:
        fields = ["decision_event_index", "candidate_batch_id", "candidate_count", "pool_action", "pool_reason", "retained_by_pool", "method_results_used"]
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows({field: row.get(field) for field in fields} for row in corridor["event_index"])

    write_json(destination / "TAG_CH2_STAGED_SNAPSHOT_POOL_TEST_RESULT.json", {
        "status": "PASS",
        "evidence_scope": "SYNTHETIC_TEST_AND_REAL_ROS_VERIFIED",
        "synthetic_streams": [6, 10, 24, 40, 60],
        "assertions": [
            "all unique events indexed",
            "capacity bounded at 24",
            "late events have replacement opportunity",
            "fixed seed reproducibility",
            "production C++ state machine observed through decision_event_index.jsonl",
        ],
        "real_observation": "13 unique events remained indexed after 10 successful C1 exports and 3 rejected zero-candidate events.",
        "production_evidence": "corridor_s1_full/attempt/c1_export/snapshot_pool_manifest.json",
    })
    write_json(destination / "TAG_CH2_STAGED_CAPTURE_INTEGRATION_RESULT.json", {
        "status": "PARTIAL",
        "evidence_scope": "REAL_ROS_VERIFIED",
        "production_entrypoint": "tag_ch2_fixed_problem_exporter",
        "unique_candidate_events": 13,
        "successful_c1_exports": 10,
        "rejected_events": 3,
        "compute_path_to_pose_submitted": 0,
        "exporter_navigate_to_pose_submitted": 0,
        "selection_basis": "EVENT_ORDER_ONLY",
        "method_results_used": False,
        "limitation": "This single real episode did not exceed 24 events; capacity-overflow behavior is covered by the synthetic 60-event production-state test.",
    })
    write_json(destination / "TAG_CH2_S1_C2C3_COMPATIBILITY_PREFLIGHT.json", {
        "status": "PASS",
        "evidence_scope": "REAL_ROS_VERIFIED",
        "c2_queries": 0,
        "c3_queries": 0,
        "c1_exporter_compute_path_to_pose": 0,
        "basis": "runner outcome and capture_summary.json",
    })
    write_json(destination / "TAG_CH2_S1_DECISION_LIVENESS_RESULT.json", {
        "status": "PARTIAL",
        "evidence_scope": "REAL_ROS_VERIFIED",
        "explorer_start": "OBSERVED",
        "candidate_batch": "OBSERVED",
        "original_mrtsp_goal_dispatch": "OBSERVED",
        "navigate_action_terminality": "PASS",
        "frontier_exhausted": "OBSERVED",
        "return_succeeded": "NOT_OBSERVED",
        "failure_classification": "ENDGAME_RETURN_CONFIGURATION_MISMATCH",
        "evidence": "corridor_s1_full/attempt/runtime/explorer.log",
    })

    matrix = [
        ["T1", "launcher ownership and unknown-process protection", "PARTIAL", "actual owned cleanup PASS; dedicated unknown-process fixture NOT_RUN"],
        ["T2", "S1 startup-chain shell behavior", "PASS", "shell syntax and real launcher path"],
        ["T3", "standard reservoir synthetic streams 6/10/24/40/60", "PASS", "Python and C++ tests"],
        ["T4", "static Bookstore/Corridor pose library", "PASS", "real world geometry parsing and output"],
        ["T5", "Jazzy Debug build and manifest", "PASS", "container build and identity evidence"],
        ["T6", "Bookstore persistent readiness", "PASS", "environment_ready.json"],
        ["T7", "Bookstore S1 prestart-only boundary", "PASS", "0 Explorer Start, 0 action, 0 C2/C3"],
        ["T8", "Explorer original MRTSP liveness", "PASS", "5 goals dispatched, no decision stall"],
        ["T9", "C1 production event index", "PASS", "13 unique events, authority sequence match"],
        ["T10", "C1 bounded pool and production admission", "PASS", "10 C1 + 3 rejected; capacity 24"],
        ["T11", "C1 exporter independent planner queries", "PASS", "0 ComputePathToPose"],
        ["T12", "C2/C3 compatibility", "PASS", "0 C2 and 0 C3"],
        ["T13", "NavigateToPose terminality", "PASS", "5/5 terminal, no active goal after Stop"],
        ["T14", "natural FRONTIER_EXHAUSTED", "PASS", "observed"],
        ["T15", "natural RETURN_SUCCEEDED", "FAIL", "not observed; return_to_start_on_complete=false in deployed params"],
        ["T16", "Stop and cleanup", "PASS", "stop PASS; exporter/explorer/benchmark cleaned"],
        ["T17", "full exploration acceptance chain", "FAIL", "missing RETURN_SUCCEEDED"],
        ["T18", "stage-qualified final selection", "NOT_RUN", "not promoted without complete exploration"],
        ["T19", "Ours method participation", "NOT_RUN", "common Explorer capture by contract"],
        ["T20", "delivery evidence and dependency coverage", "PASS", "small artifacts and source dependencies staged"],
    ]
    write_json(destination / "TAG_CH2_MULTI_START_TEST_MATRIX.json", {
        "task_id": "TAG_CH2-MULTI-START-LIBRARY-AND-FULL-CAPTURE-RUNTIME-RECOVERY-V1",
        "overall_status": "INCOMPLETE",
        "rows": [{"requirement_id": a, "requirement": b, "status": c, "actual_observation": d} for a, b, c, d in matrix],
    })
    write_json(destination / "TAG_CH2_MULTI_START_CONFIGURATION_V1.json", {
        "task_id": "TAG_CH2-MULTI-START-LIBRARY-AND-FULL-CAPTURE-RUNTIME-RECOVERY-V1",
        "algorithm_revision": "d9b73d0c204a5f7b255246f3d387109a31a72554",
        "explorer_revision": "11bf6c2a542d05c924d1902e1e72588f9932ece2",
        "mode": "COMMON_EXPLORER",
        "candidate_limit": 12,
        "planning_horizon": 8,
        "c1_pool": {"early": 2, "middle": 18, "latest": 4, "capacity": 24, "seed": 20261213},
        "actual_runs": {"bookstore_environment_starts": 1, "corridor_environment_starts": 1, "explorer_starts": 1, "corridor_full_episode": 1, "c2_queries": 0, "c3_queries": 0},
        "raw_evidence_root": str(RAW),
    })

    report = f"""# TAG_CH2-MULTI-START-LIBRARY-AND-FULL-CAPTURE-RUNTIME-RECOVERY-V1

## 状态

`INCOMPLETE`。本轮代码、离线测试、静态起点库、Bookstore 预启动恢复和 Corridor C1 生产采集均形成证据；但 Corridor 真实运行未产生 `RETURN_SUCCEEDED`，因此不满足完整探索验收链，不得标记 `COMPLETE`。

## 真实运行结论

- Bookstore：唯一实际 Gazebo 环境启动 1 次；稳定 readiness PASS；Explorer Start、NavigateToPose、C2、C3 均为 0，满足预启动边界。
- Corridor：唯一实际 Gazebo 环境启动 1 次，Explorer Start 1 次；公共 Explorer 使用 `original_mrtsp`，实际派发 5 个目标，5/5 进入终态；观察到 `FRONTIER_EXHAUSTED`。
- Corridor 未观察到 `RETURN_SUCCEEDED`。部署参数文件中的 `return_to_start_on_complete=false` 使 Explorer 在耗尽前沿后不发返航目标；runner 到 900 秒安全截止后执行 Stop/Cleanup。该事实保留为本轮失败项，不通过报告重写。
- Stop PASS，清理记录中 exporter、Explorer、benchmark 均退出；Stop 后无非终态导航目标。
- C1 生产事件索引记录 13 个唯一事件，成功冻结 10 个 C1，拒绝 3 个零候选事件；生产权威序列与外部观察序列一致。Exporter 的 ComputePathToPose 和 NavigateToPose 提交均为 0。
- 本轮是 `COMMON_EXPLORER` 采集，不验证 Ours 方法参与；不得把 C1 采集结果解释为方法性能证据。

## 静态多起点库

Bookstore 和 Corridor 各提出 6 个点，均读取实际 world 几何和机器人 footprint；各有 4 个静态几何 PASS。静态 PASS 不提升为 runtime、dispatch 或 full-exploration PASS。完整 JSON、CSV、几何、连通性和 PNG 见本目录。

## 测试与交付审计

离线 Python/C++ 专项测试通过；Jazzy Debug 构建和新增生产采样测试通过。完整 CTest 中保留的历史 deterministic currency 与旧 C4 fixture 失败按原因登记，未被重新解释为本任务 PASS。测试矩阵见 `TAG_CH2_MULTI_START_TEST_MATRIX.json`。

`RUNTIME_DEPENDENCY_GIT_COVERAGE: PASS`：正式新增入口、Launcher、C1 runner、生产 Exporter、采样状态机、静态库工具和专项测试均纳入本次提交；Gazebo world、Docker 镜像、ROS 构建产物和大型原始日志留在仓库外，并记录 SHA/路径。

`ACCEPTANCE_EVIDENCE_INTEGRITY: FAIL`：因为 `RETURN_SUCCEEDED` 和完整探索链未满足。其余证据按 `REAL_ROS_VERIFIED`、`SYNTHETIC_TEST` 或 `STATIC_REVIEW` 分层记录。

## 原始证据

大型原始证据根目录：`{RAW}`。交付目录只包含小型结构化摘要、事件索引、起点库和图；审查者可从 `TAG_CH2_CORRIDOR_S1_FULL_EXPLORATION_RESULT.json` 回到原始运行目录。

本轮不自动启动下一轮 Bookstore、Corridor 或论文正式实验；等待独立审查。
"""
    (destination / "TAG_CH2_MULTI_START_AND_CAPTURE_RECOVERY_REPORT.md").write_text(report, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build_delivery(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
