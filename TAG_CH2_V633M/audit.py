"""Offline review of one V6.33 engineering run. Run from the evidence root."""
import collections, hashlib, json, math, re, sys
from pathlib import Path

if not __debug__:
    raise RuntimeError('Assertions required')
p = Path(sys.argv[1])
e = p/'episode'
d = Path(sys.argv[2])
def load(path):
    return json.loads(path.read_bytes())
def inner(key):
    return load(e/(key+'.json'))
def outer(key):
    return load(p.with_suffix('.'+key+'.json'))
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
identity = outer('identity_manifest')
req = inner('episode_request')
assert req['engineering_pilot'] and req['plan_key']==identity['plan_key']==outer('identity')['entry']['plan_key']
assert req['episode_id']==identity['episode_id']==inner('gazebo_initial_entity_pose')['episode_id']
assert req['start_alias']==p.name[:2] and req['scene_id']==identity['scene_id']
assert outer('runtime_environment_comparison')['pass']
manifest = load(d/'deploy/deployment_manifest.json')
pose = inner('gazebo_initial_entity_pose')
assert pose['status']=='PASS' and pose['algorithm_runtime_sha']==manifest['algorithm_source_sha']
for side in ('first','second'):
    assert sha(e/f'gazebo_initial_entity_pose.json.raw_{side}.jsonstream')==pose[f'raw_{side}_sha256']
for key in ('start_config_sha256','world_sha256','start_pose_sha256'):
    assert pose[key]==identity[key]
native = req['algorithm_id']=='ORIGINAL_MRTSP'
for item in manifest['critical_artifacts']:
    if native and item['process_role']=='tag_ch2':
        continue
    path = item['path']
    assert path in inner(item['process_role']+'_process_identity')['mapped_project_files']
    assert sha(d/'deploy'/path.removeprefix('/validation/'))==item['sha256']
gate = inner('persistent_lifecycle_gate_summary')
assert gate['mode']=='persistent' and gate['phase_results']=={'INITIAL_WAIT': True, 'FINAL_CONFIRMATION': True}
r,s = [inner('environment_readiness'+suffix) for suffix in ('','_stable')]
assert s['checked_ns']-r['checked_ns']>=10**10
for w in r,s:
    assert w['status']=='PASS' and w['clock_advancing'] and len(w['transforms'])==3 and all(w['transforms'].values())
    assert list(w['lifecycle_states'].values())==[3]*4
    assert len(w['samples'])==5 and all(t['valid'] and 0<=w['clock_last_ns']-t['stamp']<=3000000000 and 0<=w['checked_ns']-t['received']<=3000000000 for t in w['samples'].values())
a = inner('prestart_start_gate_audit')
v = inner('prestart_parameter_readback')
assert a['readback_result_sha256']==sha(e/'prestart_parameter_readback.json') and v['all_required_parameters_verified']
assert a['explorer_source_sha']==manifest['explorer_source_sha'] and a['run_id']==identity['episode_id']
assert a['readback_completed_monotonic_ns']<a['start_authorized_monotonic_ns']<a['start_attempted_monotonic_ns']
params = {node:{x['name']:x['actual_value'] for x in rows} for node,rows in v['parameter_results'].items()}
f = params['/frontier_explorer']
assert f['autostart'] is False
if native:
    assert f['tag_ch2_decision_mode']=='original_mrtsp' and not f['tag_ch2_candidate_export_enabled']
    assert set(params)=={'/frontier_explorer'} and not (e/'tag_ch2_process_identity.json').exists()
else:
    t = params['/tag_ch2_online_decision_node']
    assert f['tag_ch2_selection_strategy']==t['tag_ch2_selection_strategy']==req['algorithm_id']
    assert f['tag_ch2_legacy_decision_path_enabled'] is f['tag_ch2_baseline_fallback_enabled'] is False
    assert (t['max_candidates'],t['planning_horizon'],t['query_budget'],t['full_plancost_episode_query_budget'],t['full_plancost_max_decision_requests'])==(4,3,16,450,150)
print('identity readiness parameters OK',req['algorithm_id'])
for root in (p,e):
    files = load(root/'critical_evidence_index.json')['files']
    assert files
    for key,meta in files.items():
        if meta.get('sha256'):
            assert sha(root/key)==meta['sha256'],key
cleanup = (e/'process_cleanup_summary.txt').read_text()
assert 'UNCONFIRMED' not in cleanup
assert all(x in cleanup for x in ['application_stop=CONFIRMED','start_request_state=SENT_CONFIRMED','nav_stall_observer_flush=CONFIRMED','cleanup_benchmark_process=CONFIRMED','cleanup_explorer_process=CONFIRMED'])
assert load(e/'explorer_start.log')['response']['accepted']
stop = load(e/'cleanup_stop.log')
assert stop['ok'] and stop['idle']['confirmed'] and stop['idle']['state']['state']=='idle'
if not native:
    assert 'oracle_cleanup=CONFIRMED' in cleanup and inner('oracle_cleanup_status')['status']=='ORACLE_IDLE_CONFIRMED'
o = inner('nav_diagnostic/observer_shutdown')
assert o['flush_complete'] and not o['truncated'] and o['shutdown_observed']
outer_cleanup = p.with_suffix('.cleanup.txt').read_text()
assert 'remove_exit=0 absent_exit=1' in outer_cleanup and 'absent_verified=true' in outer_cleanup
state, = outer('container_state')
assert state['Id']==outer('attach')['container_id'] and state['State']['Status']=='exited'
assert state['Id']==p.with_suffix('.container_remove.log').read_text().strip()
assert outer('attach')['reason']=='RETURNED'
timeout = 'exploration_termination=TIME_LIMIT_REACHED' in cleanup
if timeout:
    assert 'exploration_complete=false' in cleanup
    assert inner('runtime_stop_trigger')['reason']=='TIME_LIMIT_REACHED'
    assert native and 'oracle_cleanup=NOT_APPLICABLE' in cleanup
    assert outer('attach')['client_exit']!=0 and 'HOLD' in p.with_suffix('.blocked').read_text()
else:
    assert not p.with_suffix('.blocked').exists() and outer('attach')['client_exit']==0
log = (e/'frontier_explorer.log').read_text()
events = [json.loads(line) for line in (e/'metrics/episode_boundary_events.jsonl').read_text().splitlines()]
assert sum(event['event']=='EXPLORATION_STARTED' for event in events)==1
assert all(event['episode_id']==identity['episode_id'] for event in events)
goals = re.findall(r'dispatch_id=(\d+) NavigateToPose goal accepted goal_uuid=(\w+)',log)
ends = re.findall(r'NavigateToPose terminal_status=(\d+) goal_uuid=(\w+)',log)
assert goals and len(set(u for i,u in goals))==len(goals)==len(ends) and {u for i,u in goals}=={u for i,u in ends}
assert all(i in ('4','5','6') for i,u in ends)
terms = collections.Counter()
ds = sorted(int(x.stem[9:]) for x in e.glob('decision_*.json') if x.stem[9:].isdigit())
assert bool(ds)!=native
for i in ds:
    decision = inner(f'decision_{i}')
    trace = inner(f'decision_{i}_traces')
    di = trace['query_diagnostics']
    assert i==decision['decision_id']==trace['decision_id']
    assert decision['submitted_queries']==trace['submitted_q']==len(di)==len({x['query_id'] for x in di})<=16
    assert all(x['action_terminal_confirmed'] for x in di) and not decision['submission_uncertain_query_count']
    terms.update(x['raw_action_terminal'] for x in di)
assert len(ds)<=150 and sum(terms.values())<=450
print('closure OK',len(goals),collections.Counter(i for i,u in ends),len(ds),terms)
admission = inner('metrics/episode_metric_admission')
interval = inner('metrics/episode_interval_metrics')
print(admission['episode_final_admission'],interval['measurement_status'],[x for x in cleanup.splitlines() if x.startswith('exploration_')])
metrics = {k:(x if x=="NOT_MEASURED" else round(x,4)) for k,x in interval.items() if k.endswith(('_time_s','_distance_m')) and x is not None}
print(metrics)
if timeout:
    assert admission['episode_final_admission']=='NOT_GRANTED'
    assert inner('runner_invocation_status')['runner_exit_code']==0
    assert inner('metric_finalization_status')['metric_finalization_status']=='NOT_ADMITTED'
    assert len(goals)==2 and len(ends)==2
    assert set(metrics.values())=={"NOT_MEASURED"} and len(metrics)==6
    assert all(status=="5" for status,_ in ends)
    print('HOLD',admission['rejection_reasons'])
    raise SystemExit(2)
coverage = outer('coverage_evaluation')
assert coverage['episode_id']==identity['episode_id'] and coverage['roi_sha256']==identity['roi_definition_sha256']
assert coverage['mask_sha256']==outer('geometry')['mask_sha256']
assert coverage['fixed_roi_metric_status']=='PASS' and coverage['formal_coverage_qualification']=='NOT_VERIFIED'
rates = {}
for x in coverage['snapshots']:
    if x['name'] in ('exploration_end','return_succeeded'):
        known = x['roi_known_free_cells']+x['roi_known_occupied_cells']
        assert x['roi_cells']==outer('geometry')['cells']
        rate = 100*known/x['roi_cells']
        assert abs(rate-x['indoor_map_coverage_percent'])<1e-8
        rates[x['name']] = round(rate,4)
print(rates)
assert 'exploration_termination=FRONTIER_EXHAUSTED' in cleanup
assert admission['analyzer_return_success'] and admission['collector_return_goal_uuid']==admission['analyzer_return_goal_uuid']==goals[-1][1]
assert interval['return_terminal_status']==4 and interval['measurement_status']=='PASS'
assert len(rates)==2 and admission['episode_final_admission']=='PASS'
print(json.dumps(dict(name=p.name,goals=len(goals),decisions=len(ds),planner=sum(terms.values()) if not native else None,**metrics,**rates)))
