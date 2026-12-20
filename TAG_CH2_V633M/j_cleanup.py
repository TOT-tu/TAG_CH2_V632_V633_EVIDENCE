from pathlib import Path
import json,subprocess
assert __debug__
p=Path('runs/B1J_87038')
e=p/'episode'
live=[json.loads(x) for x in Path('B1J.live').read_text().splitlines()]
assert live[0]['actual']=='rmw_fastrtps_cpp'
assert {x['file'] for x in live[1:]}=={'control_session_identity.json','benchmark_process_identity.json'}
for x in live[1:]:
 saved=json.loads((e/x['file']).read_text())
 assert all(saved[k]==v for k,v in x.items() if k!='file')
 assert x['pid']==x['pgid']==x['sid']
assert len(set(x['ppid'] for x in live[1:]))==1
state,=json.loads(p.with_suffix('.container_state.json').read_text())
assert state['Id'] not in subprocess.check_output(['docker','ps','-aq','--no-trunc'],text=True)
print(live[0],'two live identities matched, container absent')
