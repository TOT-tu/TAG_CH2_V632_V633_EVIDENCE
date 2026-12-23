"""Read-only C1 audit and V2 derived selection. Never creates ROS clients."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'scripts/c2'), str(ROOT/'scripts/c3'), str(ROOT/'scripts/verification')]
from c1_problem_reader import read_c1_problem, plain
from reference_context import content_payload, policy
from s1_staged_capture import select_staged_v2
from s1_return_contract import terminal_contract
from experiment1_real_runner import _credible_process_cleanup


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')


def _completion_evidence(attempt):
    """Compute exploration qualification from the episode evidence itself."""
    summary_path = attempt / 'runtime/real_execution_summary.json'
    cleanup_path = attempt / 'runtime/process_cleanup.json'
    log_path = attempt / 'runtime/explorer.log'
    if not summary_path.is_file() or not cleanup_path.is_file():
        return dict(status='FULL_EXPLORATION_INCOMPLETE', evidence_status='NOT_VERIFIED',
                    reason='TERMINAL_EVIDENCE_MISSING')
    try:
        summary = json.loads(summary_path.read_text())
        cleanup = json.loads(cleanup_path.read_text())
        log = log_path.read_text(errors='replace') if log_path.is_file() else ''
        verdict = terminal_contract(summary, _credible_process_cleanup(cleanup), log)
        return dict(verdict, evidence_status='PASS',
                    status=verdict['status'])
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
        return dict(status='FULL_EXPLORATION_INCOMPLETE', evidence_status='FAIL',
                    reason=f'TERMINAL_EVIDENCE_INVALID:{error}')


def audit(attempt, output, label='93007', scene='corridor', cohort_prefix=None):
    attempt = Path(attempt)
    output = Path(output)
    cohort_prefix = cohort_prefix or f'TAG_CH2_{scene.upper()}_S1'
    events=[json.loads(x) for x in (attempt/'c1_export/decision_event_index.jsonl').read_text().splitlines() if x.strip()]
    exports=[json.loads(x) for x in (attempt/'c1_export/capture_events.jsonl').read_text().splitlines() if x.strip()]
    runtime=json.loads((attempt/'runtime/capture_configuration.json').read_text())
    pool_path = attempt/'c1_export/snapshot_pool_manifest.json'
    pool=json.loads(pool_path.read_text())
    completion = _completion_evidence(attempt)
    original={str(p.relative_to(attempt)):hashlib.sha256(p.read_bytes()).hexdigest()
              for p in attempt.rglob('*') if p.is_file()}
    records=[];seen=set(); preflight=[]
    for export in exports:
        path=attempt/'c1_export'/Path(export['directory']).name
        row=dict(problem_id=export['problem_id'], raw_evidence_path=str(path),
                 episode_id=runtime['episode_id'], run_id=runtime['run_id'], start_id=runtime['start_id'],
                 decision_event_index=export['decision_event_index'],original_event_index=export['decision_event_index'],
                 candidate_batch_id=export['batch_id'],candidate_session_id=export['session_id'],
                 candidate_count=export['candidate_count'],effective_horizon=export['effective_horizon'],
                 strict_loader_status='NOT_RUN', source_identity_status='NOT_VERIFIED',
                 exploration_completion_qualification=completion['status'],
                 fixed_problem_data_qualification='EVIDENCE_NOT_VERIFIED')
        try:
            p=read_c1_problem(path); manifest=plain(p.manifest); loaded=plain(p.loaded)
            row['strict_loader_status']='PASS'
            identity=manifest['source_identity']
            matched=[e for e in events if str(e['candidate_batch_id'])==identity['candidate_batch_id'] and e['candidate_session_id']==identity['candidate_session_id']]
            assert len(matched)==1 and matched[0]['decision_event_index']==row['decision_event_index'], 'EVENT_BINDING'
            assert identity['run_id']==str(runtime['run_id']) and identity['source_revision']==runtime['required_source_revision'], 'RUNTIME_SOURCE_BINDING'
            assert export['source_revision']==identity['source_revision'] and export['problem_id']==p.problem_id, 'EXPORT_BINDING'
            assert p.problem_id not in seen, 'DUPLICATE_PROBLEM'
            seen.add(p.problem_id)
            maps=loaded['maps']; now=int(maps['snapshot_simulation_time_ns'])
            assert int(maps['maximum_candidate_map_time_delta_ns']) <= 2_000_000_000, 'CANDIDATE_MAP_TIME_DELTA'
            assert abs(int(maps['timestamp_delta_ns'])) <= 2_000_000_000, 'MAP_TIME_DELTA'
            ages={s:now-int(maps[s]['header_stamp_ns']) for s in ('occupancy','cost')}
            assert all(-250_000_000 <= v <= 5_000_000_000 for v in ages.values()), 'MAP_FRESHNESS'
            assert manifest['effective_horizon']==min(8,manifest['candidate_count']), 'K_EFF'
            assert row['decision_event_index'] in pool['retained_event_indices'], 'POOL_NOT_RETAINED'
            row.update(source_identity_status='PASS',fixed_problem_data_qualification='ELIGIBLE_FOR_CONTROLLED_OFFLINE_ANALYSIS',
                       evidence_sha256={n:hashlib.sha256((path/n).read_bytes()).hexdigest() for n in p.fence},
                       freshness_age_ns=ages, source_map_association_status=manifest['source_map_association_status'],
                       qualification_boundary='Frozen local maps/endpoints for controlled analysis; strict source-map association and L3 remain NOT_VERIFIED')
            occupancy=content_payload(maps['occupancy'],p.occupancy,'occupancy')
            cost=content_payload(maps['cost'],p.raw_costmap)
            construction=policy(p)
            relations=loaded['relations']
            plan=[dict(relation_index=i,source_node_id=r['source_node_id'],target_node_id=r['target_node_id'],
                       start={k:r['requested_start_'+k] for k in ('x','y','yaw')},
                       goal={k:r['requested_goal_'+k] for k in ('x','y','yaw')},
                       frame_id=r['frame_id'],planner_id=r['planner_id'],use_start=r['planner_use_start']=='true') for i,r in enumerate(relations)]
            assert len(plan)==manifest['candidate_count']**2, 'M2_RELATIONS'
            assert all(r['frame_id']==construction['map_frame'] for r in plan), 'FRAME'
            preflight.append(dict(problem_id=p.problem_id,M=manifest['candidate_count'],relation_count=len(plan),
                                  c2_input_schema='PASS',occupancy_payload=occupancy,costmap_payload=cost,
                                  construction=construction,planner=plain(p.planner),request_plan=plan,
                                  c3_request_construction_status='FROZEN_ENDPOINT_PLAN_READY_CONTEXT_REQUIRED',
                                  formal_c2_context_qualification='NOT_RUN',formal_c3_request_qualification='NOT_RUN'))
            p.assert_source_unchanged()
        except Exception as e:
            row['reason']=str(e)
            row['fixed_problem_data_qualification']='NOT_ELIGIBLE' if row['strict_loader_status']=='NOT_RUN' else 'EVIDENCE_NOT_VERIFIED'
        records.append(row)
    selection=select_staged_v2(records, events, pool['retained_event_indices'])
    selection['classification']='RETROSPECTIVE_STAGE_RECLASSIFICATION_V2' if label=='93007' else 'V2_CAPTURE_SELECTION'
    selected=[r for r in selection['records'] if r['selection_status']=='SELECTED']
    selected_ids={r['problem_id'] for r in selected}
    preflight=[r for r in preflight if r['problem_id'] in selected_ids]
    after={str(p.relative_to(attempt)):hashlib.sha256(p.read_bytes()).hexdigest()
           for p in attempt.rglob('*') if p.is_file()}
    assert original==after, 'HISTORICAL_EVIDENCE_CHANGED'
    write(output/f'{cohort_prefix}_{label}_STAGE_SELECTION_V2.json',selection)
    write(output/f'{cohort_prefix}_{label}_DATA_QUALIFICATION.json',dict(records=records,raw_file_sha256=original,
        raw_manifest_sha256=hashlib.sha256(pool_path.read_bytes()).hexdigest(),
        original_unchanged=True,qualified_count=sum(r['fixed_problem_data_qualification']=='ELIGIBLE_FOR_CONTROLLED_OFFLINE_ANALYSIS' for r in records),
        exploration_completion_qualification=completion['status'], terminal_contract=completion,
        total_candidate_event_count=len(events), nonempty_candidate_event_count=selection['nonempty_event_count'],
        eligible_candidate_event_count=sum(1 for e in events if e.get('candidate_count', e.get('candidate_count_M', 0)) >= 2),
        successful_c1_snapshot_count=len(records), strict_loader_pass_count=sum(r['strict_loader_status']=='PASS' for r in records)))
    write(output/f'{cohort_prefix}_C2C3_PREFLIGHT.json',dict(status='INPUT_PREFLIGHT_COMPLETE_CONTEXT_NOT_CREATED',
        problems=preflight,problem_count=len(preflight),expected_relations=sum(r['relation_count'] for r in preflight),
        compute_path_to_pose=0,c2_formal_queries=0,c3_formal_queries=0))
    write(output/f'{cohort_prefix}_REFERENCE_WORKLOAD_PLAN.json',dict(problem_count=len(selected),
        relation_count=sum(r['candidate_count']**2 for r in selected),problem_sizes=[r['candidate_count'] for r in selected],
        formal_queries_authorized=False))
    with (output/f'{cohort_prefix}_{label}_C1_AUDIT.csv').open('w',newline='') as stream:
        fields=['problem_id','original_event_index','candidate_count','strict_loader_status','source_identity_status','fixed_problem_data_qualification','raw_evidence_path']
        writer=csv.DictWriter(stream,fieldnames=fields,lineterminator='\n');writer.writeheader()
        writer.writerows({k:r.get(k) for k in fields} for r in records)
    return dict(qualified=sum(r['fixed_problem_data_qualification']=='ELIGIBLE_FOR_CONTROLLED_OFFLINE_ANALYSIS' for r in records),
                selected_by_stage=selection['selected_by_stage'],queries=sum(r['candidate_count']**2 for r in selected),
                exploration_completion_qualification=completion['status'],
                terminal_contract=completion)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--attempt',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--label',default='93007');parser.add_argument('--scene',default='corridor',choices=('corridor','bookstore'))
    parser.add_argument('--cohort-prefix')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    print(json.dumps(audit(args.attempt,args.output,args.label,args.scene,args.cohort_prefix)))
