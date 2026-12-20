"""Recompute per-attempt evidence from archived files, including failures."""
from pathlib import Path
import json,re,hashlib
assert __debug__
def read(f):return json.loads(f.read_bytes())
def rows(f):return [json.loads(x) for x in f.read_text().splitlines()]
paths=sorted(p for p in Path('runs').glob('B1J_*') if p.is_dir() and 87042<=int(p.name[4:])<=87051)
assert paths
for p in paths:
 e=p/'episode'
 name=p.name.replace('_','')
 entry=read(p.with_suffix('.identity.json'))['entry']
 assert entry['run_id']==int(name[3:])
 state,=read(p.with_suffix('.container_state.json'))
 assert state['Id'] in p.with_suffix('.after_remove.log').read_text()
 assert 'FASTRTPS_DEFAULT_PROFILES_FILE=/workspace/tag_ch2_ws/scripts/e2/config/fastdds_udp.xml' in state['Config']['Env']
 assert not state['State']['OOMKilled']
 s=read(e/'persistent_lifecycle_gate_summary.json')
 r=rows(e/'persistent_lifecycle_gate.jsonl')
 assert s['rounds']==r and r and s['mode']=='persistent' and s['run_id']==entry['episode_id']
 for x in r:
  assert x['run_id']==s['run_id']
  assert x['passed']==all(x['responses'].get(n,{}).get('ok') and x['responses'][n]['state_id']==3 for n in s['nodes'])
 print(name,s['status'],len(r),'rounds, ACTIVE',sum(x['passed'] for x in r))
 if s['status']=='PASS':
  a,b=[read(e/('environment_readiness'+k+'.json')) for k in ('','_stable')]
  gap=(b['checked_ns']-a['checked_ns'])/1e9
  print('ACTIVE from first sample',round(s['first_all_active_wall_epoch_s']-r[0]['recorded_wall_time'],3),'stable gap',gap)
  assert gap>=10 and a['status']==b['status']=='PASS'
  assert not read(e/'prestart_start_gate_audit.json')['start_authorized']
 assert 'start_request_state=NOT_SENT' in (e/'process_cleanup_summary.txt').read_text()
 assert not (e/'explorer_start.log').exists()
 for d in (p,e):
  index=read(d/'critical_evidence_index.json')
  for k,row in index['files'].items():
   if row.get('sha256'):assert hashlib.sha256((d/k).read_bytes()).hexdigest()==row['sha256'],k
  print('index',len(index['files']),index.get('missing_required_files'))
 trace=rows(e/'process_cleanup_trace.jsonl')
 for k in sorted(set(x['identity_file'] for x in trace)):
  end=[x for x in trace if x['identity_file']==k][-1]
  print(k,end['event'])
  assert end['event'] in ('EMPTY','DRAINED') and not any(x['state']!='Z' for x in end['members'])
 stats=rows(Path(name+'.live.err'))
 assert stats and not any(x['shm'] for x in stats)
 procs=[v for x in stats for v in x['rmw'].values()]
 assert procs and all(x[1] for x in procs)
 print('UDP profile, no FastDDS SHM',len(stats),sorted(set(v[0] for v in procs)))
 for i,l in enumerate((e/'benchmark.log').read_text(errors='replace').splitlines(),1):
  if re.search('process has died|failed to send response|client will not receive response|XMLPARSER Error|incompatible QoS',l,re.I):print(i,l[:154])
 assert all(x.get('phase') in ('INITIAL_WAIT','FINAL_CONFIRMATION') for x in r)
 assert not any('failed to send response' in log.read_text(errors='replace').lower() for log in e.glob('*.log'))
 assert read(e/'oracle_cleanup_status.json')['status']=='ORACLE_IDLE_CONFIRMED'
 assert read(e/'readiness_only_result.json')['process_cleanup_summary']['oracle_cleanup']=='CONFIRMED'
 assert read(e/'episode_request.json')['real_action_submission_count']==0
 lines=(e/'benchmark.log').read_text().splitlines()
 if name=='B1J87046':
  assert all(needle in lines[num-1] for num,needle in [(6,'parameter_bridge-3]: process started with pid [263]'),(341,'signal_handler(SIGINT/SIGTERM)'),(386,'std::system_error'),(387,'Invalid argument'),(420,'parameter_bridge-3]: process has died [pid 263, exit code -6'),(428,'collision_monitor-10]: process has finished cleanly'),(451,'gazebo-1]: process has finished cleanly')])
  b=[x for x in trace if x['identity_file']=='benchmark_process_identity.json']
  assert b[0]['action']=='SIGINT' and b[-1]['event']=='EMPTY'
  print('bridge at SIGINT',[m for m in b[0]['members'] if m['pid']==263])
  assert any(m['pid']==263 and m['state']!='Z' for m in b[0]['members'])
 else:assert not any('process has died' in l for l in lines)
