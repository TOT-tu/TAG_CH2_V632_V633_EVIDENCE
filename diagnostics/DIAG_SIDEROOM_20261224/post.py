from pathlib import Path
import csv,json,sys,re,collections
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P/'src/scripts/eval49'))
import batch
def read(f):return json.loads(f.read_text())
def lines(f):return list(map(json.loads,f.open()))
out=[]
for q in batch.plan():
 d=P/'runs'/q['run_id']; e=d/'episode'
 if not (d/'receipt.json').exists():continue
 r=read(d/'receipt.json')
 assert r['sha256']==batch.digest(d)
 check=batch.evaluate(d,q)
 assert all(r[k]==v for k,v in check.items())
 log=(e/'explorer.log').read_text()
 a=read(e/'actions.json')
 g=read(e/'gazebo_initial_entity_pose.json')
 pr=read(e/'prestart_parameter_readback.json')['parameter_results']
 assert all(t['status']=='PASS' for group in pr.values() for t in group)
 assert g['status']=='PASS' and g['expected_world_pose']==[-4.45,-4.85,0.1,1.5708]
 print(q['method'],g['position_error_m'],g['yaw_error_rad'],sum(map(len,pr.values())),collections.Counter(a.values()))
 fb=lines(e/'nav_diagnostic/navigate_feedback.jsonl')
 print('goal elapsed / recoveries',[(round(max(x['payload']['navigation_time_ns'] for x in fb if x['goal_uuid']==u)*1e-9,2),max(x['payload']['number_of_recoveries'] for x in fb if x['goal_uuid']==u)) for u in dict.fromkeys(x['goal_uuid'] for x in fb)])
 print('reap',[(x['role'],x['code'],x['empty']) for x in lines(e/'timeline.jsonl') if x['kind']=='REAP'])
 print('np',re.findall(r'NO_PROGRESS_MEMORY dispatch_id=(\d+) x=(\S+) y=(\S+)',log))
 queries=max([read(x)['episode_cumulative_query_count'] for x in e.glob('decision_*_traces.json')],default=None)
 print('queries',queries)
 out.append(dict(run_id=q['run_id'],method=q['method'],seed=q['seed'],reg20=r['registration']['status'],reg15=r['sensitivity'],no_progress=log.count('NO_PROGRESS_MEMORY'),failed_to_make_progress=(e/'benchmark.log').read_text().count('Failed to make progress'),matrix_queries=queries,**{k:r.get(k) for k in 'reason endpoint roi explore_distance_m explore_time_s return_time_s total_time_s actions return_attempts first_return large90 reverse120'.split()}))
if len(out)==2:
 with (P/'comparison.csv').open('w') as f:
  w=csv.DictWriter(f,fieldnames=out[0]);w.writeheader();w.writerows(out)
