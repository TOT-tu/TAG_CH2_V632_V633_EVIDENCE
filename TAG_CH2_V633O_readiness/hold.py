"""Replay identity, event boundaries, per-goal terminals, index hashes and Oracle records."""
import sys,re,json,hashlib,collections
from pathlib import Path
if not __debug__: raise RuntimeError("assertions required")
def j(f):return json.loads(f.read_bytes())
for name in sys.argv[1:]:
 p=Path('runs')/name
 e=p/'episode'
 def get(key):return j(e/(key+'.json'))
 req=get('episode_request')
 assert req['engineering_pilot'] and req['formal_episode_admission']=='NOT_ADMITTED'
 assert req['episode_id']==j(p.with_suffix('.identity.json'))['entry']['episode_id']
 assert req['episode_id']==get('prestart_start_gate_audit')['run_id']
 assert j(e/'explorer_start.log')['response']['accepted']
 assert j(e/'cleanup_stop.log')['idle']['confirmed']
 for root in (p,e):
  idx=j(root/'critical_evidence_index.json')
  assert idx['files'] and not idx.get('missing_required_files')
  for k,v in idx['files'].items():
   if v.get('sha256'):assert hashlib.sha256((root/k).read_bytes()).hexdigest()==v['sha256'],k
 events=[json.loads(l) for l in (e/'metrics/episode_boundary_events.jsonl').read_text().splitlines()]
 assert [x['event'] for x in events]==['EXPLORATION_STARTED']
 assert get('runtime_stop_trigger')['explorer_stop_reason']=='EXPLORATION_RECOVERY_EXHAUSTED:NO_VERIFIED_ENDPOINT'
 assert get('runner_invocation_status')['runner_exit_code']==2 and not get('runner_invocation_status')['timeout_triggered']
 assert get('metrics/episode_metric_admission')['episode_final_admission']=='NOT_GRANTED'
 assert p.with_suffix('.blocked').exists()
 assert int(Path('B2O.rc').read_text())==2
 log=(e/'frontier_explorer.log').read_text()
 goals=re.findall(r'dispatch_id=(\d+) NavigateToPose goal accepted goal_uuid=(\w+)',log)
 ends=re.findall(r'dispatch_id=(\d+) NavigateToPose terminal_status=([456]) goal_uuid=(\w+)',log)
 assert len(goals)==len({u for i,u in goals})==len(ends)==12
 assert set(goals)=={(i,u) for i,s,u in ends} and all(s=='5' for _,s,_ in ends)
 print(name,'accepted and canceled',len(goals),'Start/Stop/idle confirmed, no return, admission NOT_GRANTED')
 wait=re.findall(r'\[([\d.]+)\].*?ENDPOINT_WAIT reason=NO_VERIFIED_ENDPOINT rounds=(\d+).*?map=(\d+) global=(\d+)',log)
 end,=re.findall(r'\[([\d.]+)\].*?ENDPOINT_WAIT_EXHAUSTED rounds=35 reason=NO_VERIFIED_ENDPOINT',log)
 print('logged wait samples',wait,'elapsed wall seconds',float(end)-float(wait[0][0]))
 assert float(end)-float(wait[0][0])>=20
 print([l for l in log.splitlines() if 'MRTSP_ENDPOINTS' in l][-1])
 summary=(e/'process_cleanup_summary.txt').read_text()
 assert 'application_stop=CONFIRMED' in summary and 'oracle_cleanup=NOT_APPLICABLE' in summary
 assert j(p.with_suffix('.container_state.json'))[0]['Id'] in p.with_suffix('.after_remove.log').read_text()
 assert get('prestart_parameter_readback')['parameter_spec_count']==44
 import gzip
 m=e/'metrics/full_map_artifacts'
 grid=j(m/'terminal_failure_last_valid.json')
 data=gzip.decompress((m/'terminal_failure_last_valid.int8.gz').read_bytes())
 assert hashlib.sha256(data).hexdigest()==grid['data_sha256']
 x,y=(a+(n+.5)*grid['resolution_m'] for a,n in zip(grid['origin_position_xyz'],[48,49]))
 v=int.from_bytes(data[49*grid['width']+48:49*grid['width']+49],'little',signed=True)
 print('terminal snapshot at reported cell',x,y,v)
