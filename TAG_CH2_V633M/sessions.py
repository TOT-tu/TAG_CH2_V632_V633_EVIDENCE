from pathlib import Path as P
import json,sys
assert __debug__
p=P(sys.argv[1])
e=p/'episode'
original=p.name.startswith('B2O')
def j(f):return json.loads(f.read_bytes())
def get(key):return j(e/(key+'.json'))
live=[json.loads(line) for line in P(p.name[:3]+'.live').read_text().splitlines()]
assert live[0]['actual']=='rmw_fastrtps_cpp'
groups={row['file']:row for row in live[1:]}
expected={'control_session','benchmark_process','metrics_collector','explorer_launch','nav_stall_observer'}
if not original:expected.add('tag_ch2_launch')
assert set(groups)=={name+'_identity.json' for name in expected}
for file,g in groups.items():
 saved=j(e/file)
 assert g['pid']==g['sid']==g['pgid']>1 and g['exe']!='/usr/bin/setsid'
 assert all(saved[k]==g[k] for k in g if k!='file')
assert len({g['ppid'] for g in groups.values()})==1
assert not j(p.with_suffix('.container_state.json'))[0]['State']['OOMKilled']
print(live[0],len(groups),'groups verified')
events=get('runtime_stop_timeline')['events']
kinds=[event['kind'] for event in events]
assert kinds.count('START_RESPONSE')==kinds.count('STOP_RESPONSE')==1
assert kinds.index('START_RESPONSE')<kinds.index('STOP_RESPONSE')<kinds.index('IDLE_CONFIRMED')
assert events[0]['pid']==get('control_session_identity')['pid']
summary=(e/'process_cleanup_summary.txt').read_text().splitlines()
for role in expected|{'explorer_process'}| (set() if original else {'tag_ch2_process'}):
 assert 'cleanup_'+role+'=CONFIRMED' in summary,role
assert not get('critical_evidence_index')['missing_required_files']
assert get('runner_invocation_status')['runner_exit_code']==0
assert not get('runner_invocation_status')['timeout_triggered']
r=get('prestart_parameter_readback')
assert all(x['status']=='PASS' for rows in r['parameter_results'].values() for x in rows)
assert r['parameter_spec_count']==sum(map(len,r['parameter_results'].values()))
assert not get('gazebo_initial_entity_pose')['position_error_m']>.1
print('parameters',r['parameter_spec_count'],'session',kinds,'pose error',get('gazebo_initial_entity_pose')['position_error_m'])
for phase in ('INITIAL_WAIT','FINAL_CONFIRMATION'):
 rows=[x for x in map(json.loads,(e/'persistent_lifecycle_gate.jsonl').read_text().splitlines()) if x['phase']==phase]
 assert rows[-1]['passed'] and len(rows[-1]['responses'])==3 and all(t['ok'] and t['state_id']==3 for t in rows[-1]['responses'].values())
 print(phase,len(rows),'last ACTIVE')
