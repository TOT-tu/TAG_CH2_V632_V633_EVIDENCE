import sys, json, hashlib
from pathlib import Path
assert __debug__
for name in sys.argv[1:]:
 p=Path('runs')/name
 e=p/'episode'
 def get(f):return json.loads(f.read_bytes())
 def read(s):return get(e/(s+'.json'))
 assert not p.with_suffix('.blocked').exists()
 req=read('episode_request')
 assert req['status']=='READINESS_ONLY' and req['real_ros_start_count']==req['real_action_submission_count']==0
 assert not (e/'explorer_start.log').exists()
 assert not read('runner_invocation_status')['timeout_triggered']
 assert get(p/'outer_capture/runner_exit_status.json')['evidence_capture_status']=='PASS'
 alias,number=name.split('_')
 assert read('gazebo_initial_entity_pose')['algorithm_runtime_sha']==Path('freeze').read_text().split()[0]
 assert read('runtime_stop_timeline')['events'][0]['pid']==read('control_session_identity')['pid']
 assert read('readiness_only_result')['process_cleanup_summary']['cleanup_control_session']=='CONFIRMED'
 assert read('prestart_start_gate_audit')['gate_status']=='PASS'
 assert read('prestart_parameter_readback')['algorithm_id']==req['algorithm_id']
 assert read('prestart_parameter_readback')['run_id']==req['episode_id']
 for d in (p,e):
  idx=get(d/'critical_evidence_index.json')
  assert idx['files'] and not set(idx.get('missing_required_files',[]))-{'runtime_stop_trigger.json'}
  for k,row in idx['files'].items():
   if row.get("status")=="NOT_PRODUCED":
    assert not (d/k).exists(),k
    print("not produced", k)
    continue
   assert row['sha256']==hashlib.sha256((d/k).read_bytes()).hexdigest(),k
  print(name,d,len(idx['files']),idx.get('missing_required_files',[]))
 records=[json.loads(l) for l in (e/'persistent_lifecycle_gate.jsonl').read_text().splitlines()]
 for phase in ('INITIAL_WAIT','FINAL_CONFIRMATION'):
  subset=[r for r in records if r['phase']==phase]
  last=subset[-1]
  assert last['passed'] and len(last['responses'])==3 and all(r['ok'] and r['state_id']==3 for r in last['responses'].values())
  print(name,phase,len(subset),'last ACTIVE')
 print(name,req['seed_recorded'],req['seed_applied_to_simulator'],read('gazebo_initial_entity_pose')['position_error_m'])
