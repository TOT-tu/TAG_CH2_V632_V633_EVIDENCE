#!/usr/bin/env python3
"""Read immutable runtime evidence; never infer coverage from map bounds."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'e1'))
from analyze_e1_runtime import analyze


def load(path, default=None):
    return json.loads(path.read_text()) if path.is_file() else default


def write_csv(path, rows):
    keys=list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=keys,lineterminator="\n")
        writer.writeheader()
        writer.writerows({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v for k,v in r.items()} for r in rows)


def bind_evaluation_maps(episode, evaluations):
    records=[]
    for e in evaluations:
        name=e.get('frozen_map_file','')
        ok=bool(name and Path(name).name==name)
        snapshot=load(episode/name) if ok else None
        ok=bool(snapshot and snapshot['stamp_ns']==e['map_stamp_ns'] and
            snapshot['width']==e['map_width'] and snapshot['height']==e['map_height'] and
            len(snapshot['data'])==snapshot['width']*snapshot['height'] and
            abs(snapshot['resolution']-e['resolution_m'])<1e-8 and snapshot['frame_id']==e['global_frame'] and
            abs(snapshot['origin_x']-e['map_origin_x'])<1e-6 and abs(snapshot['origin_y']-e['map_origin_y'])<1e-6)
        records.append(dict(map_generation=e['map_generation'],file=name,status='PASS' if ok else 'FAIL'))
    return records


def summarize(root, out, deployment_manifest=None):
    out.mkdir(parents=True,exist_ok=True)
    episode=root/'episode'; request=load(episode/'episode_request.json',{})
    episode_id=request.get('episode_id')
    summary=analyze(episode,expected_run_id=episode_id)
    log=(episode/'frontier_explorer.log').read_text()
    evaluations=[json.loads(line) for line in (episode/'ours_endgame_evaluations.jsonl').read_text().splitlines() if line.strip()] if (episode/'ours_endgame_evaluations.jsonl').exists() else []
    queries=[]; priorities=[]; matrices=[]
    for p in sorted(episode.glob('decision_*_traces.json'),key=lambda p:int(p.name.split('_')[1])):
        trace=load(p); decision=trace['decision_id']
        for q in trace.get('query_trace',[]):
            q=dict(q)
            q['elapsed_ns']=q['completed_at_offset_ns']-q['submitted_at_offset_ns'] if q.get('submitted') and q.get('completed_at_offset_ns') is not None else None
            queries.append(q)
        for selection in trace.get('selection_trace',[]):
            for candidate in selection.get('phase2_candidates',[]):
                priorities.append(dict(decision_id=decision,phase=selection['phase'],
                    matrix_revision_before=selection.get('matrix_revision_before'),basis=selection.get('basis'),**candidate))
        matrices.append(dict(decision_id=decision,final_matrix=trace.get('final_adopted_dp_matrix_kind'),
            revision=trace.get('final_adopted_dp_matrix_revision'),digest=trace.get('final_adopted_dp_matrix_digest'),
            lightweight_noncertified_output=trace.get('lightweight_noncertified_output'),
            refreezes=len(trace.get('refreeze_trace',[])),updates=len(trace.get('cost_update_trace',[]))))
    nav={}; timeline=[]
    for line in log.splitlines():
        stamp=re.search(r'\[(\d{10}\.\d+)\]',line)
        wall=float(stamp[1]) if stamp else None
        if 'Published episode boundary event: ' in line:
            event=json.loads(line.split('Published episode boundary event: ',1)[1])
            timeline.append(dict(wall_epoch_s=wall,kind='BOUNDARY',event=event))
        m=re.search(r'dispatch_id=(\d+) NavigateToPose (goal accepted|terminal_status=(\d+)) goal_uuid=(\w+)',line)
        if m:
            dispatch=int(m[1]); entry=nav.setdefault(dispatch,dict(dispatch_id=dispatch,goal_uuid=m[4]))
            if m[2]=='goal accepted': entry['accepted_wall_s']=wall
            else: entry.update(terminal_wall_s=wall,terminal_status=int(m[3]))
            timeline.append(dict(wall_epoch_s=wall,kind='NAVIGATION',dispatch_id=dispatch,event=m[2],goal_uuid=m[4]))
        if 'OURS_ENDGAME_EVALUATION ' in line:
            timeline.append(dict(wall_epoch_s=wall,kind='ENDGAME',event=json.loads(line.split('OURS_ENDGAME_EVALUATION ',1)[1])))
    previous=None
    for dispatch,n in sorted(nav.items()):
        n['active_wall_s']=n.get('terminal_wall_s',0)-n['accepted_wall_s'] if n.get('terminal_wall_s') is not None and n.get('accepted_wall_s') is not None else None
        n['previous_terminal_to_accept_gap_s']=n['accepted_wall_s']-previous if previous is not None and n.get('accepted_wall_s') is not None else None
        previous=n.get('terminal_wall_s')
    complete=summary['episode_completion']; triggered=complete.get('satisficing_stop',False)
    stop_eval=next((e for e in reversed(evaluations) if e.get('eligible') and e.get('mode')=='active'),None) if triggered else None
    metrics=load(episode/'metrics/episode_interval_metrics.json',{})
    cleanup=(episode/'process_cleanup_summary.txt').read_text() if (episode/'process_cleanup_summary.txt').exists() else ''
    outside_cleanup=Path(str(root)+'.cleanup.txt').read_text() if Path(str(root)+'.cleanup.txt').exists() else ''
    cleanup_ok='application_stop=CONFIRMED' in cleanup and 'remove_exit=0 absent_exit=1' in outside_cleanup
    bindings=bind_evaluation_maps(episode,evaluations)
    good=complete.get('episode_complete') is True and cleanup_ok
    if triggered: good=good and bool(stop_eval) and all(stop_eval[k] for k in 'ABCDE') and bool(bindings) and all(b['status']=='PASS' for b in bindings)
    state='OURS_SATISFICING_STOP_PILOT_SUCCESS' if good and triggered else 'OURS_ENDGAME_POLICY_NOT_TRIGGERED' if good else 'OURS_ENDGAME_SAFETY_BLOCKED'
    map_state=load(episode/'ours_endgame_last_occupancy.json')
    map_stats=None
    if map_state:
        cells=Counter(map_state['data']); area=map_state['resolution']**2
        map_stats=dict(width=map_state['width'],height=map_state['height'],resolution_m=map_state['resolution'],
            known_cells=sum(v for k,v in cells.items() if k>=0),unknown_cells=cells[-1],
            known_area_m2=sum(v for k,v in cells.items() if k>=0)*area,unknown_within_current_map_m2=cells[-1]*area,
            stamp_ns=map_state['stamp_ns'],frame_id=map_state['frame_id'],coverage_status='COVERAGE_NOT_VERIFIED',
            reference_explorable_region='NOT_AVAILABLE',unreachable_or_occluded_area='NOT_VERIFIED')
    phase2=[p for p in priorities if p['phase']=='PHASE2' and p.get('selected')]
    participation=any(p.get('risk_valid') and p.get('sensitivity_evaluated') and p.get('priority_score') is not None for p in phase2)
    result=dict(task='TAG_CH2-E2-OURS-ENDGAME-TERMINATION-POLICY-AND-BOOKSTORE-PILOT',status=state,
        evidence_root=str(root),episode_id=episode_id,episode_completion=complete,metrics=metrics,
        frozen_map_bindings=bindings,endgame_evaluation_count=len(evaluations),endgame_reasons=dict(Counter(e['reason'] for e in evaluations)),
        conditions_true_counts={k:sum(e[k] for e in evaluations) for k in 'ABCDE'},triggered=triggered,trigger_evaluation=stop_eval,
        abandoned_candidates=stop_eval['candidates'] if stop_eval else [],
        avoided_geometric_proxy_m=min(c['euclidean_distance_m'] for c in stop_eval['candidates']) if stop_eval else None,
        actual_distance_saved_m='NOT_VERIFIED',coverage_status='COVERAGE_NOT_VERIFIED',map_state=map_stats,
        decision_count=len(summary['decisions']),statistics=summary['statistics'],planner_query_count=sum(bool(q.get('submitted')) for q in queries),
        query_phases=dict(Counter(q['phase'] for q in queries if q.get('submitted'))),
        admissions=dict(Counter(q['admission_kind'] for q in queries)),phase2_risk_sensitivity_selected_edges=len(phase2),
        ours_method_participation='OBSERVED' if participation else 'INSUFFICIENT_EVIDENCE',
        lightweight_outputs=sum(m['lightweight_noncertified_output'] is True for m in matrices),
        navigation_terminal_counts=dict(Counter(str(n.get('terminal_status')) for n in nav.values())),
        navigation_all_terminal=bool(nav) and all(n.get('terminal_status') in (4,5,6) for n in nav.values()),
        application_cleanup=cleanup_ok,container_cleanup_raw=outside_cleanup,
        source_manifest=load(deployment_manifest) if deployment_manifest else load(episode/'deployment_manifest.json'),
        evidence_index={str(p.relative_to(root)):dict(bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in root.rglob('*') if p.is_file()})
    write_csv(out/'TAG_CH2_OURS_ENDGAME_DECISIONS.csv',summary['decisions'])
    write_csv(out/'TAG_CH2_OURS_ENDGAME_PLANNER.csv',queries)
    write_csv(out/'TAG_CH2_OURS_ENDGAME_PRIORITIES.csv',priorities)
    write_csv(out/'TAG_CH2_OURS_ENDGAME_MATRICES.csv',matrices)
    write_csv(out/'TAG_CH2_OURS_ENDGAME_NAVIGATION.csv',list(nav.values()))
    write_csv(out/'TAG_CH2_OURS_ENDGAME_EVALUATIONS.csv',evaluations)
    write_csv(out/'TAG_CH2_OURS_ENDGAME_EVENT_TIMELINE.csv',timeline)
    (out/'TAG_CH2_OURS_ENDGAME_BOOKSTORE_PILOT_RESULT.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--output-dir',type=Path,required=True)
    p.add_argument('--deployment-manifest',type=Path)
    a=p.parse_args();print(json.dumps({k:v for k,v in summarize(a.root,a.output_dir,a.deployment_manifest).items() if k not in ('evidence_index','metrics','source_manifest')},ensure_ascii=False,indent=2))
