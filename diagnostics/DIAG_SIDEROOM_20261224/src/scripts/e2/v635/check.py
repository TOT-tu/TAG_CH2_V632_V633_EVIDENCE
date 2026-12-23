from pathlib import Path
import sys, json, gzip, hashlib, subprocess, re
assert __debug__
p=Path('runs')/sys.argv[1]
e=p/'episode'
def j(f): return json.loads(f.read_bytes())
def get(name): return j(e/(name+'.json'))
a=j(p.with_suffix('.identity.json'))['entry']
reg=j(Path('../TAG_CH2_RUN_ID_REGISTRY.json'))['reservations']
keys=[x for x in reg if x.get('plan_key')==a['plan_key']]
if 'recovery_of' in a:
 sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
 from scripts.e2.formal_slot import row_for
 row=row_for(a['run_id']-635000)
 assert row['recovery_of']==a['recovery_of']
 parent=j(Path(row_for(row['original_plan_index'])['evidence_path']+'.identity.json'))['entry']
 assert keys==[parent,a]
else:
 assert keys==[a]
for k in ('run_id','identity_sha256'):
 assert [x for x in reg if x.get(k)==a[k]]==[a]
assert a['output']==str(p.resolve())
assert get('episode_request')['episode_id']==a['episode_id']
s=dict(x.split('=',1) for x in (e/'process_cleanup_summary.txt').read_text().splitlines() if '=' in x)
assert s['start_request_state']=='SENT_CONFIRMED' and s['application_stop']=='CONFIRMED'
adm=get('metrics/episode_metric_admission')
cv=adm['cleanup_validation']
assert cv['process_cleanup_pass'] and cv['collector_closed']
failure=sys.argv[2] if len(sys.argv)>2 else None
if failure:
 from outcome import check_loss
 check_loss(e,failure,adm,s)
else:
 assert adm['episode_final_admission']=='PASS'
if get('episode_request')['algorithm_id']!='ORIGINAL_MRTSP':
 assert s['oracle_before']=='IDLE' and s['oracle_reason']=='OK' and s['oracle_cleanup']=='CONFIRMED'
 assert cv['parsed']['oracle_recheck']=='OK'
 rows=get('decision_navigation_closure_summary')['decisions']
 assert rows and len(rows)==len({x['decision_id'] for x in rows})
 assert {int(x.stem[9:]) for x in e.glob('decision_*.json') if x.stem[9:].isdigit()}=={x['decision_id'] for x in rows}
 for x in rows:
  raw=get('decision_'+str(x['decision_id']))
  assert all(x[k]==raw[k] for k in ['session_id','batch_id','decision_id'])
  assert x['query_cleanup_confirmed'] is raw['query_cleanup_confirmed'] is True
 print('decision cleanup confirmed',len(rows))
 o=get('oracle_cleanup_status')
 assert o['status']=='ORACLE_IDLE_CONFIRMED' and o['active_decision'] is False
 assert 'process has finished cleanly' in (e/'tag_ch2_online.log').read_text()
else:
 assert s['oracle_cleanup']=='NOT_APPLICABLE' and not (e/'oracle_cleanup_status.json').exists()
print('oracle',s.get('oracle_before'),s.get('oracle_reason'),s['oracle_cleanup'])
for k in ('cleanup_benchmark_process','cleanup_control_session','nav_stall_observer_flush'):
 assert s[k]=='CONFIRMED'
obs=get('nav_diagnostic/observer_shutdown')
assert obs['shutdown_observed'] and obs['flush_complete'] and not obs['truncated']
c=get('metrics/collector_status')
assert c['samples']>0 and c['shutdown_observed'] and c['status']=='PASS'
m=get('metrics/full_map_artifacts/cleanup_final')
data=gzip.decompress((e/'metrics/full_map_artifacts/cleanup_final.int8.gz').read_bytes())
assert len(data)==m['width']*m['height']>0 and hashlib.sha256(data).hexdigest()==m['data_sha256']
assert m['run_id']==a['episode_id']
freeze = '../TAG_CH2_V634A/freeze'
if 641001 <= a['run_id'] <= 641006:
 assert a['episode_id'].startswith('CH2_V641_PILOT_') and get('episode_request')['engineering_pilot']
 freeze = '../TAG_CH2_V641/freeze'
assert [m['source_identity'][k+'_runtime_sha'] for k in ('algorithm','explorer')]==Path(freeze).read_text().split()
print('collector samples',c['samples'],'map bytes',len(data))
lines=(e/'benchmark.log').read_text().splitlines()
spawn=j(p.with_suffix('.spawn_override_manifest.json'))
assert spawn['rviz_enabled'] is False and 'rviz' in spawn['modified_fields']
assert all('rviz2-' not in l for l in lines)
assert any('gazebo-' in l for l in lines) and any('Managed nodes are active' in l for l in lines)
procs=Path((p.name if 'recovery_of' in a else p.name.rsplit('_',1)[0])+'.processes').read_text().splitlines()
assert len(procs)>2 and not any(l.split()[-1]=='rviz2' for l in procs)
print('RViz disabled; Gazebo and Nav2 observed')
for t in ['rviz_imu_plugin/Imu\' failed','active samplers with a different type','Failed to meet update rate','failed to send response']:
 print(t,sum(t in l for l in lines))
trace=[json.loads(l) for l in (e/'process_cleanup_trace.jsonl').read_text().splitlines()]
b=[x for x in trace if x['identity_file']=='benchmark_process_identity.json']
assert b[0]['action']=='SIGINT' and any(x['state']!='Z' for x in b[0]['members'])
assert b[-1]['event'] in ('EMPTY','DRAINED') and all(m['state']=='Z' for m in b[-1]['members'])
container=j(p.with_suffix('.container_state.json'))[0]
assert container['State']['ExitCode']==(2 if failure else 0) and container['Id'] in p.with_suffix('.after_remove.log').read_text()
assert container['Id'] not in subprocess.check_output(['docker','ps','-aq','--no-trunc'],text=True)
print('no active groups, container absent',container['Id'])
