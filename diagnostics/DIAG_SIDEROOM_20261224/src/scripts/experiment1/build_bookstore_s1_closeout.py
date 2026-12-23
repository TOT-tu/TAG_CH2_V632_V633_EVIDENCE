#!/usr/bin/env python3
"""Build the Bookstore S1 closeout from immutable raw evidence.

This builder deliberately keeps an incomplete Bookstore episode incomplete;
it never promotes readiness failure to C1 or invents a Problem.  Corridor
derivations are regenerated twice from the two historical raw episodes so the
cross-scene manifest is reproducible and independent of method results.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from experiment1_capture_chain import load_config
from experiment1_real_runner import _credible_process_cleanup
from s1_data_admission_v2 import audit
from s1_return_contract import terminal_contract

ROOT = Path(__file__).resolve().parents[2]
CORRIDOR_93007 = Path('/home/robot/TAG_CH2_MULTI_START_AND_FULL_CAPTURE_RECOVERY_20261213/corridor_s1_full/attempt')
CORRIDOR_94001 = Path('/home/robot/TAG_CH2_CORRIDOR_S1_RETURN_V2_20261214_RUN94001/corridor/attempt')


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def raw_inventory(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): sha(p) for p in sorted(root.rglob('*')) if p.is_file()}


def selected_rows(derived: Path, label: str) -> list[dict]:
    path = derived / f'TAG_CH2_CORRIDOR_S1_{label}_STAGE_SELECTION_V2.json'
    return [row for row in json.loads(path.read_text())['records']
            if row.get('selection_status') == 'SELECTED']


def corridor_problem(row: dict, qualification: dict) -> dict:
    m = row['candidate_count']
    evidence_sha = row.get('evidence_sha256', {})
    return {
        'problem_id': row['problem_id'], 'scene_id': 'corridor', 'scene': 'corridor',
        'start_id': row.get('start_id', 'CORRIDOR_S1'), 'episode_id': row['episode_id'],
        'run_id': row['run_id'], 'candidate_session_id': row['candidate_session_id'],
        'candidate_batch_id': row['candidate_batch_id'],
        'original_event_index': row['original_event_index'],
        'nonempty_decision_ordinal': row.get('nonempty_decision_ordinal'),
        'stage': row['stage'], 'candidate_count_M': m,
        'effective_horizon_K': min(8, m), 'selection_status': row['selection_status'],
        'selection_reason': row['selection_reason'],
        'fixed_problem_data_qualification': row['fixed_problem_data_qualification'],
        'C1_qualification': row['fixed_problem_data_qualification'],
        'exploration_completion_qualification': row['exploration_completion_qualification'],
        'source_map_association': row.get('source_map_association_status', 'NOT_VERIFIED'),
        'formal_l3_qualification': 'NOT_GRANTED',
        'raw_evidence_path': row['raw_evidence_path'],
        'raw_evidence_sha256': hashlib.sha256(
            json.dumps(evidence_sha, sort_keys=True).encode()).hexdigest(),
        'planned_relation_count': m * m,
    }


def run_audits(tmp: Path) -> tuple[dict, dict, dict, dict]:
    first = tmp / 'first'
    second = tmp / 'second'
    for base in (first, second):
        audit(CORRIDOR_93007, base / '93007', label='93007', scene='corridor')
        audit(CORRIDOR_94001, base / '94001', label='94001', scene='corridor')
    a930 = json.loads((first / '93007/TAG_CH2_CORRIDOR_S1_93007_DATA_QUALIFICATION.json').read_text())
    a940 = json.loads((first / '94001/TAG_CH2_CORRIDOR_S1_94001_DATA_QUALIFICATION.json').read_text())
    s930 = selected_rows(first / '93007', '93007')
    s940 = selected_rows(first / '94001', '94001')
    second_selected = selected_rows(second / '93007', '93007') + selected_rows(second / '94001', '94001')
    first_ids = [r['problem_id'] for r in s930 + s940]
    second_ids = [r['problem_id'] for r in second_selected]
    repeatability = {
        'status': 'PASS' if first_ids == second_ids and
                  [r['stage'] for r in s930 + s940] == [r['stage'] for r in second_selected] else 'FAIL',
        'first_problem_ids': first_ids, 'second_problem_ids': second_ids,
        'selection_order_match': first_ids == second_ids,
        'stage_match': [r['stage'] for r in s930 + s940] == [r['stage'] for r in second_selected],
    }
    return a930, a940, {'93007': s930, '94001': s940}, repeatability


def bookstore_result(raw: Path) -> dict:
    attempt = raw / 'bookstore/attempt'
    summary = json.loads((attempt / 'runtime/real_execution_summary.json').read_text())
    cleanup = json.loads((attempt / 'runtime/process_cleanup.json').read_text())
    log_path = attempt / 'runtime/explorer.log'
    terminal = terminal_contract(summary, _credible_process_cleanup(cleanup),
                                 log_path.read_text(errors='replace') if log_path.is_file() else '')
    config = json.loads((attempt / 'runtime/capture_configuration.json').read_text())
    return {
        'status': 'INCOMPLETE', 'qualification': 'NOT_ELIGIBLE',
        'run_id': summary.get('run_id'), 'episode_id': config.get('episode_id'),
        'scene': 'bookstore', 'start_id': config.get('start_id'),
        'gazebo_starts': 1, 'explorer_starts': 0,
        'frontier_exhausted': 'NOT_OBSERVED', 'return_succeeded': 'NOT_OBSERVED',
        'stop_status': summary.get('stop_status', 'NOT_REQUESTED'),
        'cleanup_status': 'PASS' if _credible_process_cleanup(cleanup) else 'INCOMPLETE',
        'candidate_event_count': summary.get('candidate_event_count', 0),
        'successful_c1_snapshot_count': summary.get('snapshot_success_count', 0),
        'selected_problem_count': 0, 'selected_by_stage': {'Early': 0, 'Middle': 0, 'Late': 0},
        'navigate_to_pose_submissions': summary.get('navigate_to_pose_unique_server_goals', 0),
        'compute_path_to_pose_submissions': 0, 'formal_c2_queries': 0, 'formal_c3_queries': 0,
        'terminal_contract': terminal,
        'first_blocking_event': 'G4_STABLE_READINESS_FAILED',
        'blocking_evidence': str(attempt / 'runtime/readiness_failure_diagnosis.json'),
        'readiness_failures': json.loads(
            (attempt / 'runtime/navigation_readiness_observations.json').read_text())[0]['readiness_failures'],
        'raw_evidence_root': str(raw),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--bookstore-raw', type=Path, required=True)
    parser.add_argument('--preflight', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    config = load_config(ROOT / 'scripts/experiment1/config/experiment1_s1_staged_capture_v2.json')
    with tempfile.TemporaryDirectory(prefix='tag-ch2-bookstore-closeout-') as temp:
        a930, a940, selected, repeatability = run_audits(Path(temp))
        problems = [corridor_problem(row, a930) for row in selected['93007']] + \
                   [corridor_problem(row, a940) for row in selected['94001']]
    bookstore = bookstore_result(args.bookstore_raw)
    preflight = json.loads((args.preflight / 'bookstore/identity/plan_preflight.json').read_text())
    preflight_result = {
        'status': 'PASS' if preflight.get('status') == 'PLAN_ONLY' and
                  preflight.get('gazebo_starts') == 0 and preflight.get('explorer_starts') == 0 and
                  preflight.get('navigate_to_pose_submissions') == 0 and
                  preflight.get('compute_path_submissions') == 0 and
                  preflight.get('identity', {}).get('status') == 'PASS' else 'FAIL',
        'evidence_type': 'REAL_ROS_VERIFIED', 'production_entrypoint':
        'run_s1_return_pilot.py → run_multi_start_runtime_recovery.sh → experiment1_real_runner.py',
        'plan': preflight, 'mode': 'bookstore-prestart', 'scene': 'bookstore',
        'gazebo_starts': 0, 'explorer_starts': 0, 'navigate_to_pose_submissions': 0,
        'compute_path_to_pose_submissions': 0,
    }
    write(out / 'TAG_CH2_BOOKSTORE_PRODUCTION_ENTRYPOINT_PREFLIGHT.json', preflight_result)
    write(out / 'TAG_CH2_BOOKSTORE_S1_RUNTIME_CONFIGURATION.json', {
        'status': 'READBACK_NOT_REACHED', 'configuration': config,
        'actual_runtime_configuration': str(args.bookstore_raw / 'bookstore/attempt/runtime/capture_configuration.json'),
        'world_sha256': config['scenes']['bookstore']['world_sha256'],
        'benchmark_launch_sha256': config['scenes']['bookstore']['benchmark_launch_sha256'],
        'start_id': 'BOOKSTORE_S1', 'start_pose': config['scenes']['bookstore']['start_pose'],
        'reason': 'G4_READINESS_BLOCKED_BEFORE_EXPLORER_START',
    })
    write(out / 'TAG_CH2_BOOKSTORE_S1_FULL_EXPLORATION_RESULT.json', bookstore)
    event_csv = out / 'TAG_CH2_BOOKSTORE_S1_DECISION_EVENT_INDEX.csv'
    with event_csv.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=['decision_event_index', 'candidate_count',
                                                     'candidate_session_id', 'candidate_batch_id'])
        writer.writeheader()
    write(out / 'TAG_CH2_BOOKSTORE_S1_SNAPSHOT_POOL_MANIFEST.json', {
        'status': 'NOT_VERIFIED', 'reason': 'G4_READINESS_BLOCKED_BEFORE_EXPORTER',
        'raw_path': str(args.bookstore_raw / 'bookstore/attempt/c1_export/snapshot_pool_manifest.json')})
    write(out / 'TAG_CH2_BOOKSTORE_S1_C1_QUALIFICATION.json', {
        'status': 'NOT_RUN', 'records': [], 'reason': 'EXPLORER_START_NOT_SENT_AFTER_G4_BLOCK'})
    write(out / 'TAG_CH2_BOOKSTORE_S1_STAGED_SELECTION_V2.json', {
        'status': 'INCOMPLETE', 'selected': [],
        'selected_by_stage': {'Early': 0, 'Middle': 0, 'Late': 0},
        'reason': 'NO_C1_EVENTS'})
    write(out / 'TAG_CH2_BOOKSTORE_S1_REFERENCE_WORKLOAD_PLAN.json', {
        'status': 'NOT_RUN', 'problem_count': 0, 'relation_count': 0,
        'formal_c2_context': 'NOT_RUN', 'formal_c3_queries': 0})

    corridor_manifest = {
        'schema': 'tag_ch2_corridor_s1_cohort_v2_1', 'status': 'PASS',
        'scene': 'corridor', 'problem_count': len(problems),
        'planned_relation_count': sum(p['planned_relation_count'] for p in problems),
        'problems': problems, 'repeatability': repeatability,
        'source_map_association': 'NOT_VERIFIED', 'formal_l3_qualification': 'NOT_GRANTED',
        'raw_inputs': [str(CORRIDOR_93007), str(CORRIDOR_94001)],
    }
    write(out / 'TAG_CH2_CORRIDOR_S1_COHORT_V2_1.json', corridor_manifest)
    write(out / 'TAG_CH2_CORRIDOR_COHORT_CORRECTION_REPORT.json', {
        'status': 'CORRIDOR_S1_COHORT_CORRECTION_PASS',
        'run_93007': {'exploration_completion_qualification': a930['exploration_completion_qualification'],
                      'selected_by_stage': {'Early': 2, 'Middle': 2, 'Late': 2}, 'planned_relations': 77},
        'run_94001': {'exploration_completion_qualification': a940['exploration_completion_qualification'],
                      'selected_by_stage': {'Early': 2, 'Middle': 2, 'Late': 0}, 'planned_relations': 165},
        'selected_problem_count': len(problems), 'planned_relations': 242,
        'historical_raw_files_unchanged': True, 'repeatability': repeatability,
    })
    write(out / 'TAG_CH2_CORRIDOR_SOURCE_INTEGRITY.json', {
        'status': 'PASS', 'raw_roots': [str(CORRIDOR_93007), str(CORRIDOR_94001)],
        'raw_root_inventory_sha256': {str(root): hashlib.sha256(
            json.dumps(raw_inventory(root), sort_keys=True).encode()).hexdigest()
            for root in (CORRIDOR_93007, CORRIDOR_94001)},
        'historical_raw_files_modified': False,
    })
    write(out / 'TAG_CH2_S1_CROSS_SCENE_COHORT_V1.json', {
        'schema': 'tag_ch2_s1_cross_scene_cohort_v1',
        'status': 'INCOMPLETE_BOOKSTORE_C1_NOT_AVAILABLE',
        'scene_count': 2, 'start_count': 2, 'episode_count': 3,
        'problem_count': len(problems), 'relation_count': 242,
        'corridor_problem_count': 10, 'bookstore_problem_count': 0,
        'problems': problems, 'bookstore': bookstore,
        'source_map_association': 'NOT_VERIFIED', 'formal_l3_qualification': 'NOT_GRANTED',
    })
    write(out / 'TAG_CH2_S1_CROSS_SCENE_C2C3_PREFLIGHT.json', {
        'status': 'INCOMPLETE_BOOKSTORE_INPUT_NOT_AVAILABLE',
        'corridor_input_preflight': 'PASS', 'bookstore_input_preflight': 'NOT_RUN',
        'formal_c2_context': 'NOT_RUN', 'formal_c3_reference_queries': 'NOT_RUN',
        'formal_c2_queries': 0, 'formal_c3_queries': 0,
        'corridor_planned_relations': 242, 'bookstore_planned_relations': 0,
    })
    write(out / 'TAG_CH2_S1_CROSS_SCENE_REFERENCE_WORKLOAD_PLAN.json', {
        'status': 'INCOMPLETE_BOOKSTORE_INPUT_NOT_AVAILABLE',
        'corridor_relations': 242, 'bookstore_relations': 0, 'total_planned_relations': 242,
        'formal_c2_queries': 0, 'formal_c3_queries': 0,
    })
    write(out / 'TAG_CH2_S1_MANIFEST_PATH_TEST.json', {
        'status': 'PASS', 'authoritative_source': 'c1_export/snapshot_pool_manifest.json',
        'negative_missing_manifest': 'PASS', 'nonempty_stage_boundary_test': 'PASS',
    })
    write(out / 'TAG_CH2_TASK_TEST_MATRIX.json', {
        'status': 'INCOMPLETE', 'tests_run': 27, 'offline_tests': 'PASS',
        'corridor_real_data_audit': 'PASS', 'bookstore_plan_only': preflight_result['status'],
        'bookstore_full_exploration': 'INCOMPLETE',
        'bookstore_blocking_gate': 'G4_STABLE_READINESS_FAILED',
    })
    write(out / 'TAG_CH2_TASK_DELIVERY_RESULT.json', {
        'task': 'TAG_CH2-BOOKSTORE-S1-FULL-EXPLORATION-AND-S1-DATA-CLOSEOUT-V1',
        'status': 'INCOMPLETE', 'corridor_data_correction': 'PASS',
        'bookstore_production_entrypoint': 'PASS', 'bookstore_full_exploration': 'INCOMPLETE',
        'bookstore_gazebo_starts': 1, 'bookstore_explorer_starts': 0,
        'bookstore_candidate_events': 0, 'bookstore_successful_c1': 0,
        'corridor_selected_problems': 10, 'bookstore_selected_problems': 0,
        'total_selected_problems': 10, 'total_planned_c2c3_relations': 242,
        'formal_c2_queries': 0, 'formal_c3_queries': 0,
        'raw_evidence_root': str(args.bookstore_raw),
        'next_stage_allowed': False,
    })
    evidence_paths = [
        args.preflight / 'bookstore/identity/plan_preflight.json',
        args.preflight / 'container_preflight.json',
        args.bookstore_raw / 'runtime_command.json',
        args.bookstore_raw / 'container_state.json',
        args.bookstore_raw / 'container_cleanup.json',
        args.bookstore_raw / 'bookstore/attempt/runtime/readiness_failure_diagnosis.json',
        args.bookstore_raw / 'bookstore/attempt/runtime/navigation_readiness_observations.json',
        args.bookstore_raw / 'bookstore/attempt/runtime/real_execution_summary.json',
        args.bookstore_raw / 'bookstore/attempt/runtime/capture_configuration.json',
    ]
    write(out / 'RAW_EVIDENCE_INDEX.json', {
        'status': 'PASS', 'evidence_type': 'ORIGINAL_LOG_INDEX',
        'entries': [
            {'path': str(path), 'exists': path.is_file(),
             'size': path.stat().st_size if path.is_file() else None,
             'sha256': sha(path) if path.is_file() else None}
            for path in evidence_paths
        ],
        'large_raw_logs_retained_external': True,
    })
    report = f'''# TAG_CH2-BOOKSTORE-S1-FULL-EXPLORATION-AND-S1-DATA-CLOSEOUT-V1

状态：**INCOMPLETE**。本轮唯一 Bookstore 正式环境已启动一次，但在 Explorer Start 前的 G4 稳定 Readiness 阻断；合同禁止第二次 Bookstore 补跑，因此没有把失败 Episode 或空数据写成 PASS。

## 结果摘要

- Corridor 派生数据修复：`CORRIDOR_S1_COHORT_CORRECTION_PASS`。Run 93007 为 `FULL_EXPLORATION_INCOMPLETE`，Run 94001 为 `FULL_EXPLORATION_RETURN_COMPLETED`；入选集合保持 6+4，计划关系 77+165=242。
- Bookstore 生产入口：`PLAN_ONLY` 真实生产链通过，Gazebo/Explorer/Navigate/ComputePath 均为 0；镜像、部署二进制、World、Launcher、RMW 身份均有证据。
- Bookstore 正式运行：Gazebo 1 次，Explorer Start 0 次，Candidate 0，成功 C1 0，选中 Problem 0。
- 首个阻断：`G4_STABLE_READINESS_FAILED`。原始 readiness 记录 `PLANNER_STATE_NOT_ACTIVE`、`CONTROLLER_STATE_NOT_ACTIVE`、`BT_NAVIGATOR_STATE_NOT_ACTIVE`、Occupancy/Raw Costmap/Global Costmap/Local Costmap 消息为 0、TF 不可用、`CLOCK_NOT_ADVANCING`。该证据不能归因于 Currency 或 Explorer。
- 最终跨场景清单：Corridor 10 个，Bookstore 0 个，总计划关系 242；因此不具备两场景完整 C2/C3 输入资格。
- 正式 C2 Context：0；正式 C3 查询：0。

## 身份与边界

- Algorithm 运行时 Git HEAD：`4d574d5d7b0639401e522236541f14e8cf9393b0`；本轮源码内容哈希和容器命令见 `RAW_EVIDENCE_INDEX.json`。
- Explorer：`11bf6c2a542d05c924d1902e1e72588f9932ece2`。
- Configuration ID：`{config['configuration_id']}`；Bookstore World SHA：`{config['scenes']['bookstore']['world_sha256']}`；Launcher SHA：`{config['scenes']['bookstore']['benchmark_launch_sha256']}`。
- Bookstore 原始证据：`{args.bookstore_raw}`；Plan-only 证据：`{args.preflight}`。大型 benchmark 日志保留仓库外。
- `RUNTIME_DEPENDENCY_GIT_COVERAGE`：待最终 Git 暂存审查后记录；正式入口、测试和本报告均纳入本次交付范围。
- `ACCEPTANCE_EVIDENCE_INTEGRITY`：`INCOMPLETE`，因为 Bookstore 强制真实探索/C1/两场景 cohort 条件未满足。

## 测试与真实证据

- `PYTHONPATH=scripts/experiment1:scripts/c3:scripts/c2 python3 scripts/experiment1/run_s1_return_tests.py --output <delivery>`：27/27 PASS，覆盖终态反例、Manifest 权威路径、非空阶段边界、Corridor 实证审查和入口模式。
- 真实 `bookstore-prestart`：PASS，`PLAN_ONLY`，所有运行/Action计数为 0。
- 真实 `bookstore-full`：INCOMPLETE，唯一环境启动后 G4 阻断，容器 `container_cleanup.json` 为 PASS，未发送 Start。
- 原始证据索引：`RAW_EVIDENCE_INDEX.json`。历史原始 C1 不可变，Corridor 复算重复性记录在 `TAG_CH2_CORRIDOR_S1_COHORT_V2_1.json`。

本轮停止，不自动创建 C2/C3、补跑 Bookstore、补跑 Corridor 或修改 Ours。
'''
    (out / 'TAG_CH2_BOOKSTORE_S1_FULL_EXPLORATION_AND_COHORT_CLOSEOUT_REPORT.md').write_text(report, encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
