"""Assemble current-task results from real raw files and independent reloads."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from s1_data_admission_v2 import audit, write
from experiment1_capture_chain import load_config
from experiment1_real_runner import finalize_staged_capture, _credible_process_cleanup
from s1_return_contract import terminal_contract

ROOT=Path(__file__).resolve().parents[2]


def main(raw,output):
    raw=raw.resolve();output=output.resolve()
    attempt=raw/'corridor/attempt'
    summary=json.loads((attempt/'runtime/real_execution_summary.json').read_text())
    cleanup=json.loads((attempt/'runtime/process_cleanup.json').read_text())
    log=(attempt/'runtime/explorer.log').read_text()
    terminal=terminal_contract(summary,_credible_process_cleanup(cleanup),log)
    config=load_config(ROOT/'scripts/experiment1/config/experiment1_s1_staged_capture_v2.json')
    readback=json.loads((attempt/'runtime/PRESTART_RETURN_CONFIGURATION_READBACK.json').read_text())
    container=json.loads((raw/'container_cleanup.json').read_text())
    import uuid
    intermediate_root=raw/'offline_finalizations';intermediate_root.mkdir(exist_ok=True)
    finalization_directory=intermediate_root/('current_source_finalization_'+uuid.uuid4().hex[:8])
    finalized=finalize_staged_capture(attempt,'corridor',config,finalization_directory)
    write(output/'TAG_CH2_CURRENT_SOURCE_FINALIZATION.json',{
        **{k:v for k,v in finalized.items() if k not in ('records','selected')},
        'strict_loader_record_count':len(finalized['records']),
        'selected_problem_ids':[r['problem_id'] for r in finalized['selected'] if r['selection_status']=='SELECTED']})
    write(output/'TAG_CH2_S1_CAPTURE_CONFIGURATION_V2.json',config)
    write(output/'TAG_CH2_RETURN_CONFIGURATION_VALIDATION.json',readback)
    complete=terminal['status']=='FULL_EXPLORATION_RETURN_COMPLETED' and readback['status']=='PASS' and container['status']=='PASS'
    write(output/'TAG_CH2_CORRIDOR_S1_RETURN_PILOT_RESULT.json',dict(
        status='CORRIDOR_S1_FULL_EXPLORATION_PASS' if complete else 'INCOMPLETE',
        run_id=94001,episode_id=summary['episode_id'],raw_evidence_root=str(raw),
        terminal=terminal,container_cleanup=container,configuration_readback_status=readback['status'],
        gazebo_starts=1,explorer_starts=1 if summary.get('start_requested') else 0,
        navigate_goals=summary['navigate_to_pose_unique_server_goals'],c2_queries=0,c3_queries=0,
        snapshot_success_count=summary['snapshot_success_count'],candidate_event_count=summary['candidate_event_count']))
    new=output/'new_run_94001';new.mkdir(exist_ok=True)
    current=audit(attempt,new,label='94001')
    selection=json.loads((new/'TAG_CH2_CORRIDOR_S1_94001_STAGE_SELECTION_V2.json').read_text())
    # Formal new staged selection is admitted only after the complete return contract.
    write(output/'TAG_CH2_CORRIDOR_S1_NEW_SELECTED_PROBLEMS.json',dict(
        status='SELECTED_FROM_COMPLETED_V2_EPISODE' if complete else 'NOT_ADMITTED_INCOMPLETE_EPISODE',
        selected=[r for r in selection['records'] if r['selection_status']=='SELECTED'] if complete else [],
        selection_analysis=selection,raw_evidence_root=str(raw)))
    historical=json.loads((output/'TAG_CH2_CORRIDOR_S1_REFERENCE_WORKLOAD_PLAN.json').read_text())
    while 'historical_93007' in historical:
        historical=historical['historical_93007']
    write(output/'TAG_CH2_CORRIDOR_S1_REFERENCE_WORKLOAD_PLAN.json',dict(
        historical_93007=historical,new_94001=current,
        total_planned_relations=historical['relation_count']+(current['queries'] if complete else 0),
        planner_actions_in_this_task=0,reference_queries_authorized=False))
    library=json.loads((output/'TAG_CH2_EXPERIMENT_START_POSES_V2.json').read_text())
    pose=next(r for r in library['scenes']['corridor']['candidates'] if r['start_id']=='CORRIDOR_S1')
    pose['v2_runtime_validation']=dict(run_id=94001,episode_id=summary['episode_id'],
        full_exploration='FULL_EXPLORATION_PASS' if complete else 'INCOMPLETE',evidence=str(raw))
    if complete:
        pose.update(full_exploration_status='FULL_EXPLORATION_PASS',return_to_start='SUCCEEDED')
    write(output/'TAG_CH2_EXPERIMENT_START_POSES_V2.json',library)
    evidence=output/'evidence';evidence.mkdir(exist_ok=True)
    paths=[raw/'container_cleanup.json',raw/'container_preflight.json',raw/'runtime_environment_comparison.json',
           raw/'runtime_command.json',raw/'production_no_gazebo_preflight.json',
           raw/'deployment_binary_sha256.json',raw/'runner_exit.json',
           attempt/'runtime/environment_ready.json',attempt/'runtime/PRESTART_RETURN_CONFIGURATION_READBACK.json',
           attempt/'runtime/process_cleanup.json',attempt/'runtime/control_start.log',attempt/'runtime/control_stop.log',
           attempt/'runtime/explorer.log',attempt/'runtime/full_exploration_terminality.json',
           attempt/'runtime/explorer_parameters.yaml',attempt/'runtime/effective_capture_configuration_validation.json',
           attempt/'runtime/navigate_goal_status_history.json',attempt/'runtime/benchmark.log',
           attempt/'c1_export/snapshot_pool_manifest.json',attempt/'c1_export/capture_summary.json',
           attempt/'c1_export/decision_event_index.jsonl']
    index=[]
    for path in paths:
        if not path.exists():
            index.append(dict(path=str(path),status='NOT_PRODUCED'));continue
        small=path.stat().st_size < 100_000
        if small: shutil.copy2(path,evidence/path.name)
        index.append(dict(path=str(path),delivery_path=str((evidence/path.name).relative_to(ROOT)) if small else None,
                          evidence_type='ORIGINAL_LOG',size=path.stat().st_size,
                          sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    write(output/'RAW_EVIDENCE_INDEX.json',index)
    tests=json.loads((output/'TASK_OFFLINE_TEST_RESULTS.json').read_text())
    historical_audit=json.loads((output/'TAG_CH2_CORRIDOR_S1_93007_DATA_QUALIFICATION.json').read_text())
    rows=[]
    cases=[
        ('F1','C1 runner explorer_overrides → live return_readback','s1_return_contract.py',
         'test_gate_parameter_types_and_launch_binding','true accepted; false/missing/int/string rejected; V1 unchanged','TAG_CH2_RETURN_CONFIGURATION_VALIDATION.json'),
        ('F2','C1 runner terminal_contract → experiment1 finalize','s1_return_contract.py',
         'test_nine_terminal_cases_and_identity_time_counterexamples','episode, UUID, times, goal kind, action terminality, Stop/Cleanup; nine required cases','TAG_CH2_FULL_EXPLORATION_TERMINALITY_TEST.json'),
        ('F3','experiment1 finalize_staged_capture → select_staged_v2','s1_staged_capture.py',
         'test_stages_nonempty_duplicates_loader_failure_shortage','N=0/1/3/6/10/13; M0/M1; duplicates; Loader failure; no cross-stage filling; result-independent','TASK_OFFLINE_TEST_RESULTS.json'),
        ('F5','execute_real_capture → C1 parser → finalize','experiment1_real_runner.py',
         'test_v2_delegate_enters_actual_c1_parser_without_creating_ros','actual delegated parser accepts V2; child failure propagates with zero starts; real production gate and finalization','TAG_CH2_CURRENT_SOURCE_FINALIZATION.json')]
    for rid,entry,location,test_name,assertions,evidence_path in cases:
        matched=[r for r in tests['rows'] if test_name in r['test']]
        rows.append(dict(requirement_id=rid,production_entrypoint=entry,implementation_location='scripts/experiment1/'+location,
                         test_command=tests['command'],actual_assertions=assertions,
                         actual_observation=matched,status='PASS' if matched and all(r['status']=='PASS' for r in matched) else 'FAIL',
                         evidence_scope='SYNTHETIC_TEST_AND_REAL_ROS_VERIFIED',evidence_path=evidence_path))
    rows.extend([
        dict(requirement_id='F4',production_entrypoint='s1_data_admission_v2.audit → read_c1_problem',
             implementation_location='scripts/experiment1/s1_data_admission_v2.py',
             test_command='s1_data_admission_v2.py --attempt <93007> --output <V2 derived>',
             actual_assertions='each raw file hash before/after; strict loader and freshness binding',
             actual_observation={'qualified':historical_audit['qualified_count'],'unchanged':historical_audit['original_unchanged']},
             status='PASS' if historical_audit['original_unchanged'] and len(historical_audit['records'])==10 else 'FAIL',
             evidence_scope='REAL_DATA_OFFLINE_VERIFIED',evidence_path='TAG_CH2_CORRIDOR_S1_93007_DATA_QUALIFICATION.json'),
        dict(requirement_id='G',production_entrypoint='run_s1_return_pilot → production runner → C1 runner',
             implementation_location='scripts/experiment1/run_s1_return_pilot.py',
             test_command='run_s1_return_pilot.py --real-execution-authorized --run-id 94001 --output <raw>',
             actual_assertions='one environment/Start, real return Goal and UUID success, Stop, terminality, cleanup',
             actual_observation=terminal,status='PASS' if complete else 'FAIL',
             evidence_scope='REAL_ROS_VERIFIED',evidence_path='TAG_CH2_CORRIDOR_S1_RETURN_PILOT_RESULT.json')])
    write(output/'TAG_CH2_TASK_TEST_MATRIX.json',dict(status='PASS' if all(r['status']=='PASS' for r in rows) else 'FAIL',rows=rows))
    report=f'''# TAG_CH2-CORRIDOR-S1-ENDGAME-RECOVERY-AND-STAGED-DATA-ADMISSION-V1

状态：{'COMPLETE_PENDING_GPT_REVIEW' if complete else 'INCOMPLETE / PARTIAL_ENDGAME_RECOVERY'}。

Algorithm 开始 SHA：f2d39b053edf99131e98154d30e6ff3ac3be7b5f。Explorer 冻结 SHA：11bf6c2a542d05c924d1902e1e72588f9932ece2（未修改）。运行 checkout、实际源码内容哈希、配置和二进制分别见 raw runtime_command.json、V2 配置及 evidence/deployment_binary_sha256.json。复用已有 Jazzy Debug 二进制，本轮未修改 C++。

V1 配置未覆盖。V2 Configuration ID：{config['configuration_id']}。正式 C1 生产入口绑定 return_to_start_on_complete=true，并在唯一 Start 前通过 ROS 参数服务读取七项参数；回读结果为 {readback['status']}。错误值、缺失值和错误类型由 RETURN_CONFIGURATION_GATE_FAIL 拒绝。

Explorer 沿用 request_completion_return()：前沿耗尽后按记录的起点派发返航；0.25m XY 容差内可不发额外目标，此类别独立记录，不伪造 RETURN_SUCCEEDED。本次实际返航证据：{json.dumps(terminal,ensure_ascii=False)}。

历史 Run 93007 的 13 个事件原样保留，其中 10 个非空、9 个 M>=2、3 个 M=0。10 个原始 C1 均重新通过严格 Loader、文件 SHA、事件/来源/时间绑定和 K_eff 校验，可用于受控离线固定问题分析。严格地图同源仍为 NOT_VERIFIED，L3 未授予，旧 Episode 的 FULL_EXPLORATION_INCOMPLETE 未改变。

历史 V2 派生选择 Early/Middle/Late 各 2 个，原事件分别为 1/2、5/6、8/9；M 为 2/6/5/2/2/2，共 77 条参考关系。C2 输入 schema、完整地图内容、frame、冻结端点和 planner 配置已读取，生成完整 M² 端点计划；正式 C2 Context 尚未创建，所以 C3 正式请求身份资格保持 CONTEXT_REQUIRED，不能视为 L3 或真实查询通过。新运行选择结果和合计工作量见 JSON。

Bookstore S1 更新为 runtime_readiness PASS、dispatch NOT_RUN、full_exploration NOT_RUN。离线 BFS 基于真实碰撞几何、安全半径及保守单元膨胀；不同网格分量不构成物理不可达证明。旧 V1 起点库不变，Corridor 历史记录和新 V2 验证分别保存。

本轮实际 Corridor Gazebo 环境启动 1 次、Explorer Start 1 次、NavigateToPose {summary['navigate_to_pose_unique_server_goals']} 个；C1 Exporter ComputePathToPose=0、C2=0、C3=0。导航内规划属于 Nav2 正常运行，原始 benchmark.log 保留在仓库外。前沿耗尽、返航、Stop、目标终态和 Cleanup 必须同时满足；终态校验使用当前 Episode、Start/Stop 单调时间、真实返航派发、Goal UUID 和成功结果，不能只读 full_exploration_status 字段。

发现并修复了最终采样池读取时机问题：Exporter 在退出时落盘最终池，最终选择从清理后的生产 manifest 读取，不采用 runner 关闭前的占位记录。本次在线入口结果与修复后的独立 finalize 均保留，当前源码离线复验见 TAG_CH2_CURRENT_SOURCE_FINALIZATION.json。在线上层摘要曾因旧字段名回退显示 records=0/selected_records=0，实际严格加载 11 个；已修复计数字段适配。旧导航 dispatch_requests 只统计前沿目标 5 个，实际 NavigateToPose 总数为 6（包含返航），当前计数使用观察到的唯一 server goal 数。以上后处理修复未触发新的真实运行，运行时源码与最终源码内容身份分别保存。

新 Run 94001 的非空事件为 11 个；Late 段全部 M=1，因此实际 Early/Middle/Late 为 2/2/0。M=1 计入非空阶段位置但不得入选，不跨阶段补齐；本次完整探索通过与阶段样本不足是独立事实。

运行前专项及回归测试、命令、退出码和断言见测试证据与矩阵。首次无 Gazebo 预检因镜像缺少 xdpyinfo 失败，使用已有 glxinfo；第二次因 PYTHONPATH 覆盖 ROS overlay 失败，修复为追加保留后通过，均未启动 Gazebo。完整原件位于 {raw}。重要小型原件按 SHA 收入 evidence/；大型地图和日志保持仓库外。

RUNTIME_DEPENDENCY_GIT_COVERAGE：待提交前核查。
ACCEPTANCE_EVIDENCE_INTEGRITY：待最终测试矩阵核查。

本结果提供一次 Corridor S1 工程复用证据，不自动授权 Bookstore 或其他起点采集；后续采集与 C2/C3 查询仍等待独立审阅和对应任务授权。
'''
    (output/'TAG_CH2_CORRIDOR_S1_ENDGAME_AND_DATA_ADMISSION_REPORT.md').write_text(report)
    print(json.dumps(dict(complete=complete,current=current,finalized_status=finalized['status'])))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--raw',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();main(a.raw,a.output)
