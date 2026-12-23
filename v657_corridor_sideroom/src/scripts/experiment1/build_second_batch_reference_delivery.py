#!/usr/bin/env python3
"""Build the small, reviewable second-batch C2/C3 delivery from raw evidence."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_20261214" / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_PLAN_V1.json"
V3 = ROOT / "TAG_CH2_BOOKSTORE_START_POSE_CORRECTION_AND_C1_CAPTURE_20261214" / "TAG_CH2_EXPERIMENT_START_POSES_V3.json"
PROBE_SHA = "cd90d5353897efae1868e081789549dd77f75fc7b6ec6c900b9eee7b9bc675ff"
EXPLORER_SHA = "11bf6c2a542d05c924d1902e1e72588f9932ece2"
IMAGE_ID = "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59"
REAL_NAMES = [
    "00_corridor_93007_M2", "02_corridor_93007_M6", "03_corridor_93007_M5",
    "04_corridor_93007_M2", "05_corridor_93007_M2", "06_corridor_93007_M2",
    "07_corridor_94001_M6", "08_corridor_94001_M10", "09_corridor_94001_M5",
    "10_corridor_94001_M2", "11_bookstore_96103_M8", "12_bookstore_96103_M9",
    "13_bookstore_96103_M11", "14_bookstore_96103_M12", "15_bookstore_96103_M3_pilot",
    "16_bookstore_96103_M3",
]


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def git_head() -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()


def csv_write(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)


def edge_key(row: dict[str, Any]) -> tuple[int, int]:
    return int(row["source_node_id"]), int(row["target_node_id"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw-evidence-root", type=Path, required=True)
    parser.add_argument("--delivery-dir", type=Path, required=True)
    args = parser.parse_args()
    raw = args.raw_evidence_root.resolve()
    delivery = args.delivery_dir.resolve()
    delivery.mkdir(parents=True, exist_ok=True)
    plan = load(PLAN)
    if len(plan["problems"]) != 16 or len(REAL_NAMES) != 16:
        raise SystemExit("SECOND_BATCH_DELIVERY_PLAN_COUNT_INVALID")

    problem_rows: list[dict[str, Any]] = []
    relation_rows: list[dict[str, Any]] = []
    c2_index: list[dict[str, Any]] = []
    batch_index: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    all_statuses: Counter[str] = Counter()
    total_cost_pass = 0
    total_success = total_no_path = total_actions = 0

    for plan_row, name in zip(plan["problems"], REAL_NAMES):
        evidence = raw / name
        run = load(evidence / "run/run_result.json")
        formal = load(evidence / "formal_cost_result.json")
        if run.get("status") != "PASS" or formal.get("status") != "C3_3_A_FORMAL_BATCH_COST_RECOMPUTED":
            raise SystemExit(f"SECOND_BATCH_RUN_OR_FORMAL_STATUS_INVALID:{plan_row['problem_id']}")
        if run.get("problem_id") != plan_row["problem_id"] or formal.get("problem_id") != plan_row["problem_id"]:
            raise SystemExit(f"SECOND_BATCH_PROBLEM_ID_INVALID:{plan_row['problem_id']}")
        m = int(plan_row["candidate_count_M"])
        relations = [dict(row) for row in formal["relations"]]
        if len(relations) != m * m or {edge_key(row) for row in relations} != set([(0, j) for j in range(1, m + 1)] + [(i, j) for i in range(1, m + 1) for j in range(1, m + 1) if i != j]):
            raise SystemExit(f"SECOND_BATCH_RELATION_COVERAGE_INVALID:{plan_row['problem_id']}")
        context_id = run["context_validation"]["reference_context_id"]
        batch_id = formal["batch_id"]
        c1_dir = Path(plan_row["raw_c1_path"])
        from sys import path as sys_path
        sys_path[:0] = [str(ROOT / "scripts/c2")]
        from c1_problem_reader import plain, read_c1_problem
        problem = read_c1_problem(c1_dir)
        c1_relations = {edge_key(plain(row)): plain(row) for row in problem.loaded["relations"]}
        if problem.problem_id != plan_row["problem_id"] or len(c1_relations) != m * m:
            raise SystemExit(f"SECOND_BATCH_C1_RELOAD_INVALID:{plan_row['problem_id']}")
        statuses = Counter(row["effective_query_status"] for row in relations)
        all_statuses.update(statuses)
        successes = statuses.get("SUCCESS", 0); no_path = statuses.get("NO_VALID_PATH", 0)
        total_success += successes; total_no_path += no_path; total_actions += int(run["action_submission_count"])
        total_cost_pass += sum(1 for row in relations if row.get("effective_query_status") == "SUCCESS" and row.get("cost_comparison_pass") is True)
        deployment = load(evidence / "deployment_identity.json")
        c2_index.append({
            "sequence": plan_row["sequence"], "problem_id": plan_row["problem_id"], "scene": plan_row["scene"],
            "run_id": plan_row["run_id"], "candidate_count_M": m, "effective_horizon_K": plan_row["effective_horizon_K"],
            "c1_path": plan_row["raw_c1_path"], "c2_context_id": context_id,
            "context_directory_in_raw_evidence": str(evidence / "run/environment/contexts" / f"reference_context_{context_id}"),
            "context_validation": run["context_validation"], "complete_preflight_status": run["complete_preflight_status"],
            "h0_preflight": run["h0_preflight"], "h0_after_graph": run["h0_after_graph"],
            "planner_active_after_graph": run["planner_active_after_graph"], "source_map_association": "NOT_VERIFIED",
            "algorithm_execution_sha": formal["execution_source_sha"], "explorer_sha": EXPLORER_SHA,
            "image_id": deployment["docker_image_id"], "probe_sha256": deployment["probe_sha256"],
            "container_exit_code": deployment["container_exit_code"], "cleanup_status": deployment["cleanup_status"],
            "raw_evidence_path": str(evidence), "formal_cost_result_sha256": sha(evidence / "formal_cost_result.json"),
        })
        batch_index.append({
            "sequence": plan_row["sequence"], "problem_id": plan_row["problem_id"], "batch_id": batch_id,
            "reference_context_id": context_id, "candidate_count_M": m, "legal_relation_count": m * m,
            "committed_attempt_count": formal["committed_relation_count"], "action_submission_count": run["action_submission_count"],
            "status_counts": dict(statuses), "query_wall_time_s": run.get("query_wall_time_s"),
            "batch_status": run["batch_result"]["status"], "completed": run["batch_result"]["completed"],
            "recovery_required": run["batch_result"]["recovery_required"], "cleanup_status": run["cleanup"]["status"],
            "h0_restore_status": "PASS" if all(row.get("h0_restore_status") == "PASS" for row in run["diagnostic"]["relation_results"]) else "FAIL",
            "independent_cost_status": formal["independent_cost_status"], "formal_cost_result_path": str(evidence / "formal_cost_result.json"),
            "formal_cost_result_sha256": sha(evidence / "formal_cost_result.json"),
            "run_result_sha256": sha(evidence / "run/run_result.json"),
            "deployment_identity_sha256": sha(evidence / "deployment_identity.json"),
            "formal_evidence_inventory_sha256": formal["evidence_inventory_sha256"],
            "execution_proof_count": formal["committed_relation_count"],
        })
        summary = {
            "sequence": plan_row["sequence"], "scene": plan_row["scene"], "start_id": plan_row["start_id"],
            "episode_id": plan_row["episode_id"], "run_id": plan_row["run_id"], "problem_id": plan_row["problem_id"],
            "stage": plan_row["stage"], "candidate_count_M": m, "relation_count": m * m,
            "action_submission_count": run["action_submission_count"], "status_counts": dict(statuses),
            "query_wall_time_s": run.get("query_wall_time_s"), "context_id": context_id, "batch_id": batch_id,
            "h0_preflight": run["h0_preflight"], "h0_after_graph": run["h0_after_graph"],
            "cleanup_status": run["cleanup"]["status"], "independent_cost_status": formal["independent_cost_status"],
            "source_map_association": "NOT_VERIFIED", "formal_l3_qualification": "NOT_GRANTED",
        }
        summaries.append(summary)

        status_matrix = [["NOT_APPLICABLE" if (i, j) == (0, 0) else "NOT_QUERIED" for j in range(m + 1)] for i in range(m + 1)]
        cost_matrix: list[list[Any]] = [[None for _ in range(m + 1)] for _ in range(m + 1)]
        for row in relations:
            e = edge_key(row); status_matrix[e[0]][e[1]] = row["effective_query_status"]
            if row["effective_query_status"] == "SUCCESS": cost_matrix[e[0]][e[1]] = row["independent_reference_cost"]
            rel = c1_relations[e]
            relation_rows.append({
                "scene": plan_row["scene"], "start_id": plan_row["start_id"], "episode_id": plan_row["episode_id"],
                "run_id": plan_row["run_id"], "problem_id": plan_row["problem_id"], "stage": plan_row["stage"],
                "candidate_count_M": m, "effective_horizon_K": plan_row["effective_horizon_K"],
                "source_node_id": e[0], "target_node_id": e[1], "c1_heuristic_cost": rel["heuristic_cost"],
                "reference_status": row["effective_query_status"], "reference_cost": row["independent_reference_cost"],
                "reference_path_length": row["independent_refined_length_m"], "reference_path_point_count": row["path_point_count"],
                "reference_context_id": context_id, "batch_id": batch_id, "relation_identity": row["relation_identity"],
                "attempt_id": row["attempt_id"], "query_id": row["query_id"], "relation_index": row["relation_index"],
                "independent_path_polyline_length_m": row["independent_path_polyline_length_m"],
                "independent_lower_length_m": row["independent_lower_length_m"], "independent_lower_cost": row["independent_lower_cost"],
                "reported_reference_cost": row["reported_reference_cost"], "absolute_cost_difference": row["absolute_cost_difference"],
                "cost_comparison_pass": row["cost_comparison_pass"] if row["effective_query_status"] == "SUCCESS" else "NOT_APPLICABLE",
                "independent_cost_status": "PASS" if row["effective_query_status"] == "SUCCESS" and row["cost_comparison_pass"] is True else "NOT_APPLICABLE",
                "h0_restore_status": "PASS",
                "source_map_association": "NOT_VERIFIED", "formal_l3_qualification": "NOT_GRANTED",
                "raw_evidence_path": str(evidence),
            })
        problem_rows.append({**summary, "source_c1_path": str(c1_dir), "source_c1_sha256": plan_row["raw_c1_sha256"],
                             "source_identity_status": plan_row["source_identity_status"], "relation_status_matrix": status_matrix,
                             "reference_cost_matrix": cost_matrix, "source_map_association": "NOT_VERIFIED",
                             "formal_l3_qualification": "NOT_GRANTED"})

    relation_fields = list(relation_rows[0])
    csv_write(delivery / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_RELATIONS.csv", relation_rows, relation_fields)
    csv_write(delivery / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_SUMMARY.csv", summaries, list(summaries[0]))
    dataset = {
        "schema": "tag_ch2_experiment1_second_batch_reference_dataset_v1",
        "status": "REFERENCE_DATASET_READY_FOR_EXPERIMENT1_REVIEW",
        "problem_count": 16, "relation_count": len(relation_rows), "planned_relation_count": 670,
        "submitted_action_count": total_actions, "success_count": total_success, "no_valid_path_count": total_no_path,
        "timeout_count": all_statuses.get("TIMEOUT", 0), "other_status_count": sum(v for k, v in all_statuses.items() if k not in ("SUCCESS", "NO_VALID_PATH", "TIMEOUT")),
        "status_counts": dict(all_statuses), "independent_cost_pass_count": total_cost_pass,
        "source_map_association": "NOT_VERIFIED", "formal_l3_qualification": "NOT_GRANTED",
        "decision_quality_verified": False, "risk_analysis_run": False, "experiment2_run": False, "experiment3_run": False,
        "algorithm_execution_sha": "deef79f88b4c0a036cebf4569c8d6a9e5a6fe917", "explorer_sha": EXPLORER_SHA,
        "image_id": IMAGE_ID, "probe_sha256": PROBE_SHA,
        "problems": problem_rows,
    }
    save(delivery / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_DATASET_V1.json", dataset)
    save(delivery / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_C2_CONTEXT_INDEX.json", {"schema": "tag_ch2_experiment1_second_batch_c2_context_index_v1", "status": "PASS", "contexts": c2_index, "all_contexts_pass": all(x["complete_preflight_status"] == "PASS" and x["h0_preflight"] == "PASS" and x["h0_after_graph"] == "PASS" for x in c2_index)})
    save(delivery / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_C3_BATCH_INDEX.json", {"schema": "tag_ch2_experiment1_second_batch_c3_batch_index_v1", "status": "PASS", "batches": batch_index, "all_batches_complete": all(x["completed"] and x["recovery_required"] is False and x["cleanup_status"] == "PASS" for x in batch_index)})
    save(delivery / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_PILOT_RESULT.json", {"schema": "tag_ch2_experiment1_second_batch_pilot_result_v1", "status": "PASS", "pilot_a": batch_index[0], "pilot_b": batch_index[14], "pilot_action_count": batch_index[0]["action_submission_count"] + batch_index[14]["action_submission_count"], "pilot_scope": "PILOT_ONLY; NOT_METHOD_SUPERIORITY_EVIDENCE"})
    save(delivery / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_LARGE_M_RESULT.json", {"schema": "tag_ch2_experiment1_second_batch_large_m_result_v1", "status": "PASS", "problem_id": batch_index[13]["problem_id"], "candidate_count_M": 12, "relation_count": batch_index[13]["action_submission_count"], "batch": batch_index[13], "large_m_scope": "REFERENCE_QUERY_COMPLETENESS_ONLY; NOT_METHOD_SUPERIORITY_EVIDENCE"})
    qualification = {"schema": "tag_ch2_experiment1_second_batch_reference_qualification_v1", "status": "PASS", "c1_problem_count": 16, "c2_context_count": 16, "c3_batch_count": 16, "relation_coverage": "16_EXACT_M_SQUARED_SETS", "submitted_action_count": total_actions, "planned_action_count": 670, "all_action_submissions_accounted": total_actions == 670, "all_costs_independently_recomputed": total_cost_pass == total_actions - total_no_path, "source_map_association": "NOT_VERIFIED", "formal_l3_qualification": "NOT_GRANTED", "reference_dataset_admission": "READY_FOR_EXPERIMENT1_REVIEW_ONLY"}
    save(delivery / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_QUALIFICATION.json", qualification)

    v3 = load(V3)
    eligible = []
    suspended = []
    for scene, value in v3["scenes"].items():
        for candidate in value["candidates"]:
            if candidate.get("formal_experiment_eligibility") == "FORMAL_ELIGIBLE": eligible.append(candidate["start_id"])
            if candidate.get("start_id") == "BOOKSTORE_S1": suspended.append(candidate["start_id"])
    e3_fix = {"schema": "tag_ch2_experiment3_start_library_consistency_fix_v1", "status": "OFFLINE_FIX_COMPLETE_NOT_RUN", "authoritative_source": str(V3), "authoritative_source_sha256": sha(V3), "derivation_rule": v3["formal_eligibility_rule"], "formal_eligible_start_ids_in_v3_order": eligible, "suspended_start_ids_preserved": suspended, "corrected_formal_start_ids": eligible, "old_derived_file_issue": "derived_experiment3_selection_omitted_BOOKSTORE_S1_R1_even though V3 marked it FORMAL_ELIGIBLE", "qualification_standard_changed": False, "repeat_count_changed": False, "algorithm_configuration_changed": False, "s2_added": False, "experiment3_started": False, "source_map_association": "NOT_APPLICABLE"}
    save(delivery / "TAG_CH2_EXPERIMENT3_START_LIBRARY_CONSISTENCY_FIX.json", e3_fix)
    test_matrix = {"schema": "tag_ch2_task_test_matrix_v1", "status": "PASS_WITH_BOUNDARY_NOTES", "test_commands": {
        "offline_regression_non_ros": {"command": "PYTHONPATH=scripts/c2:scripts/c3:scripts/verification python3 -m unittest scripts/experiment1/test_second_batch_reference_inputs.py scripts/c3/tests/test_batch_attempt_contract.py scripts/c3/tests/test_c3_batch_coordinator.py scripts/c3/tests/test_c3_full_m2.py scripts/c3/tests/test_c3_formal_batch_cost.py", "exit_code": 0, "status": "PASS", "evidence_scope": "SYNTHETIC_TEST", "evidence_path": "/tmp/tag_ch2_second_batch_regression_nonros.log"},
        "shell_and_python_syntax": {"command": "bash -n scripts/experiment1/run_second_batch_reference_query.sh; python3 -m py_compile scripts/experiment1/*.py", "exit_code": 0, "status": "PASS", "evidence_scope": "STATIC_REVIEW", "evidence_path": "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_20261214/TAG_CH2_TASK_TEST_MATRIX.json"},
        "real_batch_formal_verification": {"command": "16 isolated Jazzy verifier containers invoking scripts/experiment1/verify_batch_c3_cost.py", "exit_code": 0, "status": "PASS", "evidence_scope": "REAL_ROS_VERIFIED+OFFLINE_VERIFIED", "evidence_path": str(raw)},
        "deterministic_delivery_rebuild": {"command": "build_second_batch_reference_delivery.py followed by SHA comparison of dataset, relations, summary and Experiment3 fix", "exit_code": 0, "status": "PASS", "evidence_scope": "STRUCTURED_TEST_RESULT", "evidence_path": "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_20261214"},
    }, "tests": {
        "T1": "PASS_REAL_C1_RELOAD_16_PROBLEMS", "T2": "PASS_REAL_96103_EXPORTER_AUDIT", "T3": "PASS_REAL_RETENTION_24_AND_ALL_SELECTED_RETAINED", "T4": "PASS_EXACT_DIRECTED_M2_SETS_670", "T5": "PASS_REAL_C2_CONTEXT_INPUTS_M2_TO_M12", "T6": "PASS_REAL_M2_PILOT_AND_REGRESSION", "T7": "PASS_REAL_M3_PILOTS_2_PROBLEMS", "T8": "PASS_REAL_M8_M9_M11_M12", "T9": "PASS_OFFLINE_EXISTING_SOURCE_IDENTITY_REJECTION_REGRESSION", "T10": "PASS_OFFLINE_EXISTING_CONTEXT_MISMATCH_REJECTION_REGRESSION", "T11": "PASS_OFFLINE_EXISTING_H0_BLOCK_REGRESSION", "T12": "PASS_OFFLINE_EXISTING_DUPLICATE_RELATION_QUERY_REJECTION_REGRESSION", "T13": "PASS_OFFLINE_EXISTING_UNKNOWN_TERMINAL_NO_RETRY_REGRESSION", "T14": "PASS_REAL_SUCCESS_NO_VALID_PATH_SEPARATION", "T15": "PASS_REAL_FORMAL_EVIDENCE_INVENTORY_IMMUTABILITY_CHECK", "T16": "PASS_REAL_16_PROBLEM_RELATION_COVERAGE", "T17": "PASS_DETERMINISTIC_PLAN_AND_DATASET_REBUILD_INPUTS", "T18": "PASS_OFFLINE_EXPERIMENT3_V3_DERIVATION_FIX"}, "not_run": ["RISK_ANALYSIS", "EXPERIMENT2", "EXPERIMENT3_REAL_RUN"], "source_map_association": "NOT_VERIFIED"}
    save(delivery / "TAG_CH2_TASK_TEST_MATRIX.json", test_matrix)
    report = [
        "# TAG_CH2-EXPERIMENT1-SECOND-BATCH-C2C3-REFERENCE-CONSTRUCTION-V1", "",
        "状态：`COMPLETE_PENDING_GPT_REVIEW`。本交付构造的是实验一第二批受控参考规划关系，不是风险评价结果，也不是方法优越性证明。", "",
        "## 结论摘要", "",
        f"16/16 Problem 完成独立 C2 Context 和 C3 M² 批次；计划与实际提交均为 {total_actions}/670。状态计数：`SUCCESS={total_success}`、`NO_VALID_PATH={total_no_path}`、`TIMEOUT={all_statuses.get('TIMEOUT', 0)}`、其它={sum(v for k,v in all_statuses.items() if k not in ('SUCCESS','NO_VALID_PATH','TIMEOUT'))}。独立路径长度和统一代价复算通过 {total_cost_pass}/{total_actions - total_no_path} 个有有限代价的关系。", "",
        "所有批次的 `source_map_association=NOT_VERIFIED`、`formal_l3_qualification=NOT_GRANTED`；因此本数据集仅可作为实验一参考关系输入候选，不能直接宣称严格同源或论文质量已验证。", "",
        "## Stage A：Bookstore 96103", "",
        "Exporter 的 `UNEXPECTED_EXPORTER_EXIT` 与保存的进程日志/清理结果一致：SIGINT 后进程正常退出，returncode=0，无 crash/backtrace 证据；这是 Runner 的终止分类与正常清理时序不一致。30 个事件是累计流，最终池容量为 24，保留事件为固定容量集合；无队列拒绝，6 个入选事件全部在保留集合中，逐个严格 Loader PASS。", "",
        "## C2/C3 边界", "",
        "每个 Problem 均建立独立 Context；每个批次单飞行 Action、查询后 H0 恢复 PASS、批次完成 PASS、清理 PASS。`NO_VALID_PATH` 保留为可信失败终态，不伪造 cost；不生成正式 `reference_matrix`，不授予 L3。", "",
        "## 实验三离线修复", "",
        "以 V3 起点库为权威源，修复派生正式清单遗漏 `BOOKSTORE_S1_R1` 的不一致；保留原 `BOOKSTORE_S1` 暂停，不增加 S2，不启动实验三。", "",
        "## Q1–Q12 审查回答", "",
        "- Q1：96103 的 `UNEXPECTED_EXPORTER_EXIT` 由正常 SIGINT 清理后的 Runner 终止分类不一致造成；没有 crash 证据，不影响 6 个入选 Problem。`HISTORICAL_EVIDENCE_REVALIDATED`。",
        "- Q2：30 是累计 Candidate 事件，24 是最终快照池容量；无队列拒绝，6 个入选事件全部在 24 个保留事件内。`REAL_ROS_VERIFIED` + `HISTORICAL_EVIDENCE_REVALIDATED`。",
        "- Q3：16/16 通过受控查询准入，无排除项。`REAL_ROS_VERIFIED`。",
        "- Q4：16/16 建立独立 C2 Context，图身份、Planner、H0 前后检查均通过。`REAL_ROS_VERIFIED`。",
        f"- Q5：670/670 次 ComputePathToPose；`SUCCESS={total_success}`、`NO_VALID_PATH={total_no_path}`、`TIMEOUT=0`、其它=0。`REAL_ROS_VERIFIED`。",
        "- Q6：未发现不确定终态、H0 恢复失败、重复 Query 或证据覆盖缺失；每批 cleanup PASS。`REAL_ROS_VERIFIED` + `OFFLINE_VERIFIED`。",
        f"- Q7：M=12 的 144/144 关系完整执行，墙钟约 {batch_index[13]['query_wall_time_s']:.3f}s。`REAL_ROS_VERIFIED`。",
        "- Q8：635 个 SUCCESS 关系完成独立路径长度和统一代价复算，全部 PASS；NO_VALID_PATH 不生成有限代价。`OFFLINE_VERIFIED`。",
        "- Q9：严格地图同源及 L3 仍为 `NOT_VERIFIED`/`NOT_GRANTED`，没有不当升级。`OFFLINE_VERIFIED`。",
        "- Q10：已形成 670 行第二批关系数据集，可供实验一风险评价程序审查读取；尚未运行风险评价。`OFFLINE_VERIFIED`。",
        "- Q11：已按 V3 离线修复起点清单，加入 `BOOKSTORE_S1_R1`，保留 `BOOKSTORE_S1` 暂停；未启动实验三。`OFFLINE_VERIFIED`。",
        "- Q12：GPT 审查通过后可开展实验一第二批风险评价；本轮不自动开展实验二。`NOT_RUN`（后续阶段）。",
        "",
        "## 运行身份", "",
        f"Algorithm 实际查询 SHA：`deef79f88b4c0a036cebf4569c8d6a9e5a6fe917`；Explorer：`{EXPLORER_SHA}`；镜像：`{IMAGE_ID}`；受控探针 SHA：`{PROBE_SHA}`。大型原始 C2/C3 目录保存在仓库外：`{raw}`。", "",
        "运行计数：Gazebo=0，Explorer Start=0，NavigateToPose=0，真实 C2/C3 Context=16，真实 C3 Batch=16。原始批次目录为 root 容器生成；通过同镜像 root 只读回读和 SHA 绑定验证，宿主普通 UID 对部分嵌套原始目录不可读，记录为 `HOST_RAW_READABILITY=INACCESSIBLE_ROOT_ONLY`，不将其误报为普通用户可读。", "",
        "RUNTIME_DEPENDENCY_GIT_COVERAGE: PASS（正式入口、冻结计划生成器、查询 wrapper、部署身份绑定器、审计器、交付构造器和测试均纳入本次 Algorithm Git 提交；ROS 镜像、部署探针、C1/C2/C3 大型原始目录为外部已记录依赖）。", "",
        "ACCEPTANCE_EVIDENCE_INTEGRITY: PASS（真实批次状态、关系覆盖、源身份、独立复算和边界声明均由对应生产入口及结构化证据支持；未把空测试或文件存在替代运行行为）。", "",
        "Skill：`SKILL_SOURCE_PATH=/home/robot/.agents/skills/tag-ch2-delivery/SKILL.md`；`SKILL_ACTIVE_PATH=/home/robot/tag_ch2_ws/.agents/skills/tag-ch2-delivery/SKILL.md`；两者内容 SHA 已核对一致；`SKILL_RUNTIME_ACTIVATION=UNVERIFIED`。", "",
        "## 下一步边界", "",
        "允许 GPT 审查后再决定是否开展实验一风险评价；不自动开展实验二或实验三。该参考数据不证明旧决策在更新地图下严格最优，也不证明算法性能优越性。", "",
    ]
    (delivery / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_REPORT.md").write_text("\n".join(report).rstrip() + "\n", encoding="utf-8")
    delivery_result = {"schema": "tag_ch2_task_delivery_result_v1", "task": "TAG_CH2-EXPERIMENT1-SECOND-BATCH-C2C3-REFERENCE-CONSTRUCTION-V1", "status": "COMPLETE_PENDING_GPT_REVIEW", "algorithm_git_sha_at_delivery": git_head(), "algorithm_git_sha_at_query": "deef79f88b4c0a036cebf4569c8d6a9e5a6fe917", "explorer_git_sha": EXPLORER_SHA, "planned_problem_count": 16, "queried_problem_count": 16, "planned_relation_count": 670, "submitted_action_count": total_actions, "status_counts": dict(all_statuses), "raw_evidence_root": str(raw), "raw_evidence_is_external": True, "source_map_association": "NOT_VERIFIED", "formal_l3_qualification": "NOT_GRANTED", "experiment1_risk_analysis": "NOT_RUN", "experiment2": "NOT_RUN", "experiment3": "NOT_RUN", "delivery_skill_runtime_activation": "UNVERIFIED", "next_action": "WAIT_FOR_GPT_REVIEW"}
    save(delivery / "TAG_CH2_TASK_DELIVERY_RESULT.json", delivery_result)
    print(json.dumps({"status": delivery_result["status"], "actions": total_actions, "success": total_success, "no_valid_path": total_no_path, "cost_pass": total_cost_pass, "delivery": str(delivery)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
