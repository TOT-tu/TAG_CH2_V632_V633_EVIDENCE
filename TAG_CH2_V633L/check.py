from pathlib import Path
import sys, json, gzip, hashlib, subprocess, re
assert __debug__
p=Path('runs')/sys.argv[1]
e=p/'episode'
def j(f): return json.loads(f.read_bytes())
def get(name): return j(e/(name+'.json'))
r=j(p.with_suffix('.readiness_final.json'))
a=j(p.with_suffix('.identity.json'))['entry']
reg=j(Path('../TAG_CH2_RUN_ID_REGISTRY.json'))['reservations']
for k in ('run_id','plan_key','identity_sha256'):
 assert [x for x in reg if x.get(k)==a[k]]==[a]
assert a['output']==str(p.resolve())
assert get('episode_request')['episode_id']==a['episode_id']
assert get('episode_request')['seed_recorded']==a['run_id']-23800
assert r['e1_result_sha256']==hashlib.sha256((e/'readiness_only_result.json').read_bytes()).hexdigest()
s=r['process_cleanup_summary']
assert s==get('readiness_only_result')['process_cleanup_summary']
assert s['start_request_state']=='NOT_SENT' and s['application_stop']=='NOT_RUN'
assert not list(e.glob('decision*.json')) and not (e/'runtime_stop_trigger.json').exists()
if p.name.startswith('B1J'):
 assert s['oracle_before'] in ('MISSING','IDLE') and s['oracle_cleanup']=='CONFIRMED' and s['oracle_reason']=='OK'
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
assert [m['source_identity'][k+'_runtime_sha'] for k in ('algorithm','explorer')]==Path('freeze').read_text().split()
print('collector samples',c['samples'],'map bytes',len(data))
lines=(e/'benchmark.log').read_text().splitlines()
pid,=[int(re.search(r'pid \[(\d+)\]',l)[1]) for l in lines if 'rviz2-' in l and 'process started with pid' in l]
signal,=[i for i,l in enumerate(lines,1) if 'rviz2-' in l and 'signal_handler(' in l]
end,=[i for i,l in enumerate(lines,1) if 'rviz2-' in l and 'process has ' in l and f'pid {pid}' in l]
print('rviz',pid,signal,end,lines[end-1][:75])
assert signal<end
for i,l in enumerate(lines,1):
 if 'process has died' in l:
  print('death',i,l[:95])
  assert i==end and 'exit code -11,' in l
for t in ['rviz_imu_plugin/Imu\' failed','active samplers with a different type','Failed to meet update rate','failed to send response']:
 print(t,sum(t in l for l in lines))
trace=[json.loads(l) for l in (e/'process_cleanup_trace.jsonl').read_text().splitlines()]
b=[x for x in trace if x['identity_file']=='benchmark_process_identity.json']
assert b[0]['action']=='SIGINT' and any(x['pid']==pid and x['state']!='Z' for x in b[0]['members'])
assert b[-1]['event']=='EMPTY' and not b[-1]['members']
container=j(p.with_suffix('.container_state.json'))[0]
assert container['State']['ExitCode']==0 and container['Id'] in p.with_suffix('.after_remove.log').read_text()
assert container['Id'] not in subprocess.check_output(['docker','ps','-aq','--no-trunc'],text=True)
print('no active groups, container absent',container['Id'])
