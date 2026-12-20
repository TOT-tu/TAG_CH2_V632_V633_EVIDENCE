"""Offline replay against the original run directories, without ROS or Docker."""
from pathlib import Path
from collections import Counter
import sys, json, re, hashlib
if not __debug__: raise RuntimeError('enable assertions')
def read(p): return json.loads(p.read_bytes())
for name in sys.argv[1:]:
 p=Path('runs')/name
 e=p/'episode'
 def get(k): return read(e/(k+'.json'))
 req=get('episode_request')
 assert req['engineering_pilot'] and req['formal_episode_admission']=='NOT_ADMITTED'
 assert req['episode_id']==get('prestart_start_gate_audit')['run_id']
 assert read(e/'explorer_start.log')['response']['accepted']
 assert read(e/'cleanup_stop.log')['idle']['confirmed']
 for root in (p,e):
  idx=read(root/'critical_evidence_index.json')
  assert idx['files'] and not idx.get('missing_required_files')
  for k,v in idx['files'].items():
   if v.get('sha256'):assert hashlib.sha256((root/k).read_bytes()).hexdigest()==v['sha256'],k
 log=(e/'frontier_explorer.log').read_text()
 goals=re.findall(r'dispatch_id=(\d+) NavigateToPose goal accepted goal_uuid=(\w+)',log)
 ends=re.findall(r'dispatch_id=(\d+) NavigateToPose terminal_status=([456]) goal_uuid=(\w+)',log)
 assert goals and len(goals)==len(set(goals))==len(ends)==len({u for i,u in goals})
 assert set(goals)=={(i,u) for i,s,u in ends}
 bench=(e/'benchmark.log').read_text()
 print(name,'goals',len(goals),'terminals',Counter(s for i,s,u in ends))
 status=get('metrics/episode_metric_admission')
 print('admission',status['episode_final_admission'],'stop',get('runtime_stop_trigger')['reason'])
 if name=='B2O_87037':
  assert p.with_suffix('.blocked').exists() and status['episode_final_admission']=='NOT_GRANTED'
  ack,=[float(t) for t in re.findall(r'\[([\d.]+)\].*Timed out while waiting for action server to acknowledge goal request for compute_path_to_pose',bench)]
  def times(pattern):return [float(t) for t in re.findall(r'\[([\d.]+)\].*'+pattern,log)]
  abort,=times('dispatch_id=13 NavigateToPose terminal_status=6')
  wait=times('ENDPOINT_WAIT reason=NO_VERIFIED_ENDPOINT rounds=1 ')[-1]
  exhausted,=times('ENDPOINT_WAIT_EXHAUSTED rounds=31')
  assert ack<abort<wait<exhausted and exhausted-wait>=20
  print('ack timeout to abort ms',round((abort-ack)*1000,3),'endpoint wait s',round(exhausted-wait,3))
