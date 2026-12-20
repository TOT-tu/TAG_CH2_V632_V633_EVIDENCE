"""Reconstruct the incident independently of the unchanged zero-timeout batch gate."""
from pathlib import Path
import json,re
assert __debug__
def j(f):return json.loads(f.read_bytes())
for p in sorted(Path('runs').glob('B1J_*')):
 if not p.is_dir():continue
 e=p/'episode'
 s=j(e/'persistent_lifecycle_gate_summary.json')
 assert s['status']=='PASS'
 a=j(e/'environment_readiness.json')
 b=j(e/'environment_readiness_stable.json')
 assert all(r['status']=='PASS' and all(x==3 for x in r['lifecycle_states'].values()) for r in [a,b])
 print(p.name,'stable gap',(b['checked_ns']-a['checked_ns'])/1e9)
 lines=(e/'benchmark.log').read_text().splitlines()
 logs=[(i,l) for i,l in enumerate(lines,1) if 'failed to send response' in l]
 if p.name=='B1J_87055':
  assert not logs
  continue
 (i,msg),=logs
 assert i==339 and '/planner_server/get_state (timeout)' in msg and 'rmw_response.cpp:153' in msg
 ts=float(re.search(r'\[(\d+\.\d+)\]',msg)[1])
 sig,=[json.loads(x) for x in (e/'process_cleanup_trace.jsonl').read_text().splitlines() if '"BRIDGE_SIGINT"' in x]
 estimate=sig['wall_ns']/1e9+(a['checked_ns']-sig['sent_ns'])/1e9
 assert s['ended_wall_time']<ts<estimate<sig['wall_ns']/1e9
 print('timeout at',ts,'after persistent end',ts-s['ended_wall_time'],'before readiness approx',estimate-ts,'before bridge',sig['wall_ns']/1e9-ts)
 print('FAIL',msg)
