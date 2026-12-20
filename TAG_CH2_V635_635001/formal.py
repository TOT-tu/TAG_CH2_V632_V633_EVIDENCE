import json,re,hashlib
from pathlib import Path
if not __debug__:raise RuntimeError()
r=json.loads(Path('../TAG_CH2_V634A/source/docs/chapter2/v634/plan.jsonl').read_text().splitlines()[0])
p=Path(r['evidence_path'])
e=p/'episode'
def get(k):return json.loads((e/(k+'.json')).read_bytes())
q=get('episode_request')
assert not q['engineering_pilot'] and q['formal_slot']==1
for k in ('plan_key','episode_id','algorithm_id','repetition','start_alias','scene_id'):assert q[k]==r[k],k
s=get('gazebo_seed_check')
g=get('gazebo_seed')
assert s['status']=='GAZEBO_CLI_CONFIRMED' and q['seed_recorded']==r['seed']==s['seed']==20263401
assert s['pid']==g['pid'] and g['episode_id']==q['episode_id'] and '--seed 20263401' in ' '.join(g['cmd'])
assert any('gazebo-' in l and 'process started with pid [%d]'%s['pid'] in l for l in (e/'benchmark.log').read_text().splitlines())
print('slot',q['formal_slot'],s)
a=get('prestart_start_gate_audit')
assert a['start_authorized'] and not a['validation_errors'] and a['readback_result_sha256']==hashlib.sha256((e/'prestart_parameter_readback.json').read_bytes()).hexdigest()
d=get('prestart_parameter_readback')['parameter_results']
assert {k:len(v) for k,v in d.items()}==r['parameters']
for v in d.values():
 assert len(set(x['name'] for x in v))==len(v)
 for x in v:assert x['reason']=='MATCH' and x['status']=='PASS' and x['actual_value']==x['expected_value'] and x['actual_type']==x['expected_type']
print('parameters',r['parameters'])
log=(e/'frontier_explorer.log').read_text()
goals=re.findall(r'dispatch_id=(\d+) NavigateToPose goal accepted goal_uuid=(\w+)',log)
terms=re.findall(r'dispatch_id=(\d+) NavigateToPose terminal_status=(\d+) goal_uuid=(\w+)',log)
assert goals and len(set(u for i,u in goals))==len(goals)
assert sorted(goals)==sorted((i,u) for i,s,u in terms)
assert all(s in ('4','5') for i,s,u in terms)
assert sorted(i for i,s,u in terms if s=='5')==sorted(re.findall(r'PREEMPTION_CANCEL_ACCEPTED dispatch_id=(\d+)',log))
assert terms[-1][1]=='4' and log.count('Return-to-start goal accepted')==1
print('navigation',len(goals),'preempted',sum(s=='5' for i,s,u in terms),'return',terms[-1])
