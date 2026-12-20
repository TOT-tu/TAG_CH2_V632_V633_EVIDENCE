import json,sys,re
from pathlib import Path
name=sys.argv[1]
p=Path('runs')/('B1J_'+name[3:])
rows=[json.loads(l) for l in Path(name+'.live.err').read_text().splitlines()]
procs={k:v for r in rows for k,v in r['rmw'].items()}
print('samples',len(rows),'RMW',procs)
assert len(rows)>1 and procs and all(x[1] for r in rows for x in r['rmw'].values())
assert not any(r['shm'] for r in rows)
assert any('lifecycle_manag' in x[0] for x in procs.values())
assert any('frontier_explor' in x[0] for x in procs.values())
bad=[]
for log in list((p/'episode').glob('*.log'))+[p.with_suffix('.container.log')]:
 for i,l in enumerate(log.read_text(errors='replace').splitlines(),1):
  if log.name=="benchmark.log" and "failed to send response" in l:continue
  if log.name=="benchmark.log" and "parameter_bridge-" in l and "process has died" in l and "exit code -6," in l:continue
  if re.search('failed to send response|client will not receive response|rmw_response.cpp|process has died|XMLPARSER Error|incompatible QoS|failed to change state',l,re.I):
   bad.append((log.name,i,l[:140]))
print('errors',bad[:15])
assert not bad
