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
 assert [x['event'] for x in events]==['EXPLORATION_STARTED','FRONTIER_EXHAUSTED','RETURN_SUCCEEDED']
 log=(e/'frontier_explorer.log').read_text()
 goals=re.findall(r'dispatch_id=(\d+) NavigateToPose goal accepted goal_uuid=(\w+)',log)
 ends=re.findall(r'dispatch_id=(\d+) NavigateToPose terminal_status=([456]) goal_uuid=(\w+)',log)
 assert goals and len(goals)==len(set(goals))==len(ends)==len({u for i,u in goals})
 assert set(goals)=={(i,u) for i,s,u in ends}
 ev=events[-1]
 assert ends[-1]==(str(ev['dispatch_id']),'4',ev['goal_uuid'])
 adm=get('metrics/episode_metric_admission')
 assert adm['episode_final_admission']=='PASS' and not adm['rejection_reasons']
 assert adm['collector_return_goal_uuid']==adm['analyzer_return_goal_uuid']==ev['goal_uuid']
 print(name,len(goals),collections.Counter(s for _,s,_ in ends),'retry',log.count('RETURN_RETRY attempt='))
 if req['algorithm_id'].startswith('FULL_PLANCOST_'):
  assert adm['cleanup_validation']['parsed']['oracle_recheck']=='OK'
  assert get('oracle_cleanup_status')['active_decision'] is False
  rows=get('decision_navigation_closure_summary')['decisions']
  assert rows and len(rows)==len({x['decision_id'] for x in rows})
  terms=collections.Counter()
  for row in rows:
   i=row['decision_id']
   raw=get(f'decision_{i}')
   assert raw['query_cleanup_confirmed'] is row['query_cleanup_confirmed'] is True
   assert all(raw[k]==row[k] for k in ('session_id','batch_id','decision_id'))
   tr=get(f'decision_{i}_traces')
   ds=tr['query_diagnostics']
   assert len(ds)==len({x['query_id'] for x in ds})==tr['submitted_q']==raw['submitted_queries']<=16
   assert all(x['action_terminal_confirmed'] for x in ds) and not raw['submission_uncertain_query_count']
   terms.update(x['raw_action_terminal'] for x in ds)
  assert len(rows)<=150 and 0<sum(terms.values())<=450
  print('decisions',len(rows),'queries',sum(terms.values()),terms)
