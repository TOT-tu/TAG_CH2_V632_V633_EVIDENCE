"""Audit a failed initial Persistent gate from archived production records."""
import json, hashlib, re
from pathlib import Path
from collections import Counter
if not __debug__:raise RuntimeError('enable assertions')
p=Path('runs/B1J_87040')
e=p/'episode'
def read(f):return json.loads(f.read_bytes())
def get(k):return read(e/(k+'.json'))
def rows(k):return [json.loads(x) for x in (e/(k+'.jsonl')).read_text().splitlines()]
ident=read(p.with_suffix('.identity.json'))['entry']
req=get('episode_request')
run=req['episode_id']
assert run==ident['episode_id'] and ident['run_id']==87040 and req['engineering_pilot']
assert req['algorithm_id']=='FULL_PLANCOST_DA_DIRECTION_V1' and req['formal_episode_admission']=='NOT_ADMITTED'
r=rows('persistent_lifecycle_gate')
s=get('persistent_lifecycle_gate_summary')
d=get('nav2_startup_failure')
assert s['status']=='FAIL' and s['mode']=='persistent' and s['rounds']==r and r
assert d['run_id']==run==s['run_id'] and d['rounds']==len(r)
assert len({x['verification_round_id'] for x in r})==len(r)
states=Counter()
for i,x in enumerate(r):
 assert x['run_id']==run and x['index']==i and x['phase']=='INITIAL_WAIT' and not x['passed']
 ids={k:v['state_id'] for k,v in x['responses'].items() if v['ok']}
 states[tuple(ids.get(k) for k in ['/controller_server','/planner_server','/bt_navigator'])]+=1
assert d['last_states']==ids and not states[3,3,3]
missing=sum(n for k,n in states.items() if None in k)
assert d['counts']==dict(incomplete=missing,all_active=0,complete_non_active=len(r)-missing)
log=(e/'benchmark.log').read_text().splitlines()
timeouts=[{'line':i,'service':'/velocity_smoother/change_state'} for i,l in enumerate(log,1) if 'failed to send response to /velocity_smoother/change_state (timeout)' in l]
assert timeouts and d['change_state_send_timeouts']==timeouts
transition=d['last_manager_transition']
assert 'Configuring velocity_smoother' in log[transition['line']-1] and transition['line']<timeouts[0]['line']
print('controller planner bt',len(r),states,'timeout',timeouts,'manager',transition['line'])
last=rows('runner_exit_diagnostics')[-1]
assert last['lifecycle_state_source']=='PERSISTENT_GET_STATE' and last['lifecycle_gate_result']=='FAIL'
assert not any((e/k).exists() for k in ('explorer_start.log','prestart_start_gate_audit.json','frontier_explorer.log','tag_ch2_online.log','oracle_cleanup_status.json'))
assert not list(e.glob('decision_*.json'))
assert not any(x['kind']=='START_RESPONSE' for x in get('runtime_stop_timeline')['events'])
assert 'start_request_state=NOT_SENT' in (e/'process_cleanup_summary.txt').read_text()
assert p.with_suffix('.blocked').exists()
for root in (p,e):
 idx=read(root/'critical_evidence_index.json')
 assert idx['files']
 for k,m in idx['files'].items():
  if m.get('sha256'):assert hashlib.sha256((root/k).read_bytes()).hexdigest()==m['sha256'],k
 print(root,len(idx['files']),'missing',idx.get('missing_required_files'))
c,=read(p.with_suffix('.container_state.json'))
assert c['Id']==p.with_suffix('.container_remove.log').read_text().strip() and c['State']['ExitCode']!=0
assert 'absent_verified=true' in p.with_suffix('.cleanup.txt').read_text()
print('HOLD no Start','exit',c['State']['ExitCode'],'deaths',[l[:74] for l in log if 'process has died' in l])
assert not read(p.with_suffix('.spawn_override_manifest.json'))['rviz_enabled']
assert not any('rviz2-' in l for l in log)
assert not any('process has died' in l for l in log[:next(i for i,l in enumerate(log) if 'signal_handler(' in l)])
idx=get('critical_evidence_index')
assert idx['stage_aborted']=='PRE_START_LIFECYCLE_FAIL'
assert idx['runtime_stop_trigger']=='NOT_APPLICABLE_PRE_START' and not idx['missing_required_files']
assert 'runtime_stop_trigger.json' not in idx['required_files']
assert not (e/'runtime_stop_trigger.json').exists()
for key in idx['required_files']:
 assert idx['files'][key]['size_bytes']>0
tr=rows('process_cleanup_trace')
b=[x for x in tr if x['identity_file']=='benchmark_process_identity.json']
print('benchmark cleanup',[(x['event'],x.get('action'),x.get('pids',[]) if x['event']=='PIDFD_SENT' else '') for x in b])
assert all(x['identity']==get('benchmark_process_identity') for x in b)
assert all(x['event'] not in ('MEMBERS_REMAIN','FAILED') for x in tr)
assert b[-1]['event'] in ('EMPTY','DRAINED') and not any(x['state']!='Z' for x in b[-1]['members'])
assert any(x.get('action')=='QUIT' and x.get('result')=='ACK' for x in tr)
summary=(e/'process_cleanup_summary.txt').read_text()
assert all(x in summary for x in ['cleanup_benchmark_process=CONFIRMED','cleanup_control_session=CONFIRMED','oracle_cleanup=NOT_APPLICABLE','stage_aborted=PRE_START_LIFECYCLE_FAIL'])
pinned,=[x for x in b if x['event']=='PINNED']
for row in b:
 if row['event']=='PIDFD_SENT':
  for target in row['pids']:
   saved,=[m for m in pinned['members'] if m['pid']==target]
   assert target in pinned['pids'] and saved['pgid']==saved['sid']==b[0]['identity']['pid']
   previous=next(m for x in reversed(b[:b.index(row)]) for m in x['members'] if m['pid']==target)
   assert saved['start_ticks']==previous['start_ticks']
   print('pinned residual',target,saved['start_ticks'],row['action'])
print('pre-start evidence and cleanup verified; lifecycle remains failed')
