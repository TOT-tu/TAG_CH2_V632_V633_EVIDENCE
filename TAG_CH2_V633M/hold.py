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
log = (e/'frontier_explorer.log').read_text()
events = [json.loads(line) for line in (e/'metrics/episode_boundary_events.jsonl').read_text().splitlines()]
assert sum(event['event']=='EXPLORATION_STARTED' for event in events)==1
assert all(event['episode_id']==identity['episode_id'] for event in events)
goals = re.findall(r'dispatch_id=(\d+) NavigateToPose goal accepted goal_uuid=(\w+)',log)
ends = re.findall(r'NavigateToPose terminal_status=(\d+) goal_uuid=(\w+)',log)
assert goals and len(set(u for i,u in goals))==len(goals)==len(ends) and {u for i,u in goals}=={u for i,u in ends}
assert all(i in ('4','5','6') for i,u in ends)
assert p.name=='B2O_87037' and native
assert 'HOLD' in p.with_suffix('.blocked').read_text() and outer('attach')['client_exit']==2
assert state['State']['ExitCode']==2 and 'oracle_cleanup=NOT_APPLICABLE' in cleanup
assert inner('runtime_stop_trigger')['explorer_stop_reason']=='EXPLORATION_RECOVERY_EXHAUSTED:NO_VERIFIED_ENDPOINT'
assert 'ENDPOINT_WAIT_EXHAUSTED rounds=31 reason=NO_VERIFIED_ENDPOINT' in log
assert [x['event'] for x in events]==['EXPLORATION_STARTED','FRONTIER_EXHAUSTED']
assert len(goals)==13 and goals[-1][0]=='13'
assert dict((u,i) for i,u in ends)=={u:'6' if i=='13' else '5' for i,u in goals}
assert 'return_to_start finished with status 6' in log
assert 'Timed out while waiting for action server to acknowledge goal request for compute_path_to_pose' in (e/'benchmark.log').read_text()
assert inner('metric_finalization_status')['metric_finalization_status']=='NOT_ADMITTED'
print('HOLD',len(goals),'UUID terminals',collections.Counter(i for i,u in ends),'return',goals[-1])
print('index',len(load(p/'critical_evidence_index.json')['files']),len(load(e/'critical_evidence_index.json')['files']))
