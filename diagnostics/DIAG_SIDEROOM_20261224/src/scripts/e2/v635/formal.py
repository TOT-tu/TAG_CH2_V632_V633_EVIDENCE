import sys
import json,re,hashlib
from pathlib import Path
if not __debug__:raise RuntimeError()
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from scripts.e2.formal_slot import row_for
r=row_for(sys.argv[1])
p=Path(r['evidence_path'])
e=p/'episode'
def get(k):return json.loads((e/(k+'.json')).read_bytes())
q=get('episode_request')
assert not q['engineering_pilot'] and q['formal_slot']==r['plan_index']
for k in ('plan_key','episode_id','algorithm_id','repetition','start_alias','scene_id'):assert q[k]==r[k],k
s=get('gazebo_seed_check')
g=get('gazebo_seed')
assert s['status']=='GAZEBO_CLI_CONFIRMED' and q['seed_recorded']==r['seed']==s['seed']
assert s['pid']==g['pid'] and g['episode_id']==q['episode_id'] and ('--seed '+str(r['seed'])) in ' '.join(g['cmd'])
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
cancel=re.findall(r'PREEMPTION_CANCEL_ACCEPTED dispatch_id=(\d+)',log)
assert len(set(cancel))==len(cancel)
assert len({i for i,u in goals})==len(goals)
from scripts.e2.v635.outcome import loss
events=[json.loads(line) for line in (e/'metrics/episode_boundary_events.jsonl').read_text().splitlines()]
failure=loss(e,events,terms,log,r['episode_id'])
allowed=goals if failure in ('TIME_LIMIT_REACHED','GLOBAL_BUDGET') else goals[:-1]
assert {i for i,s,u in terms if s=='5'} <= set(cancel) <= {i for i,u in allowed}
races=[]
for i,s,u in terms:
    if i not in cancel or s=='5':
        continue
    accepted=log.index('goal accepted goal_uuid='+u)
    request=log.index('PREEMPTION_CANCEL_ACCEPTED dispatch_id='+i+' ')
    terminal=log.index('terminal_status='+s+' goal_uuid='+u)
    assert accepted<request<terminal
    if s=='4':
        def when(pos):
            return re.search(r'\[(\d+\.\d+)\]',log[log.rfind('\n',0,pos)+1:pos])[1]
        stamps=re.findall(r'\[(\d+\.\d+)\] \[bt_navigator\]: Goal succeeded',(e/'benchmark.log').read_text())
        assert any(float(when(accepted))<=float(t)<=float(when(terminal)) for t in stamps)
        races.append(u)
assert all(s in ('4','5','6') for i,s,u in terms)
aborted=[u for i,s,u in terms if s=='6']
if not failure:
    assert terms[-1][1]=='4' and log.count('Return-to-start goal accepted')==1
    print('navigation',len(goals),'preempted',sum(s=='5' for i,s,u in terms),'return',terms[-1])

    assert [x['event'] for x in events]==['EXPLORATION_STARTED','FRONTIER_EXHAUSTED','RETURN_SUCCEEDED']
    assert all(x['episode_id']==r['episode_id'] for x in events)
    ret=events[-1]
    assert terms[-1]==(str(ret['dispatch_id']),'4',ret['goal_uuid'])
    assert goals[-1]==(str(ret['dispatch_id']),ret['goal_uuid'])
    for u in aborted:
        assert log.index('terminal_status=6 goal_uuid='+u)<log.index('goal accepted goal_uuid='+ret['goal_uuid'])
print(json.dumps(dict(failure=failure,cancel_then_success=races,nav_aborted_count=len(aborted),nav_aborted_uuids=aborted,nav_terminal_count=len(terms))))
