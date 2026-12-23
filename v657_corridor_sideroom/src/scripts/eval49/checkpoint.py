"""Reconcile a shutdown HOLD without reclassifying it."""
from pathlib import Path
from collections import Counter
import json
import re
import sys
from audit import rows,terminals,trajectory
from historical import read,require,validate_request
from response import lifecycle


def inspect(root):
    e = root/'episode'
    r = read(e/'request.json')
    validate_request(r)
    ep = r['episode_id']
    timeline = rows(e/'timeline.jsonl')
    control = read(e/'control.json')['events']
    for k in ['START_RESPONSE','STOP_RESPONSE']:
        require([x['accepted'] for x in control if x['kind']==k]==[True],k)
    require(control[-1]['kind']=='IDLE_CONFIRMED' and control[-1]['confirmed'],'IDLE')
    metrics = read(e/'metrics/episode_interval_metrics.json')
    audit = read(e/'prestart_start_gate_audit.json')
    require(audit['readback_completed_monotonic_ns']<audit['start_attempted_monotonic_ns'],'GATE_TIME')
    params = read(e/'prestart_parameter_readback.json')
    checks = [row for items in params['parameter_results'].values() for row in items]
    require(checks and all(i['status']=='PASS' for i in checks),'PARAMETERS')
    actions = terminals(e,ep)
    require(actions==read(e/'actions.json') and actions[metrics['return_goal_uuid']]==4,'RETURN')
    source = (e/'explorer.log').read_text()
    benchmark = (e/'benchmark.log').read_text()
    def stamps(text,label):
        return [(float(t),v) for t,v in re.findall(r'\[(\d+\.\d+)\].*?'+label,text)]
    cancel = {i:t for t,i in stamps(source,r'PREEMPTION_CANCEL_ACCEPTED dispatch_id=(\d+)')}
    finish = {i:t for t,i in stamps(source,r'dispatch_id=(\d+) NavigateToPose terminal_status=5')}
    matches = []
    for t,_ in stamps(benchmark,r'(Failed to get result for follow_path in node halt!)'):
        ids = [i for i in cancel if i in finish and cancel[i]<=t<=finish[i]]
        require(len(ids)==1,'UNMATCHED_HALT')
        matches.append(ids[0])
    reaps = {x['role']:[x['code'],x['empty']] for x in timeline if x['kind']=='REAP'}
    after, = [x for x in timeline if x['kind']=='AFTER' and x['role']=='benchmark' and x['result']=='SENT']
    live = {m['pid'] for m in after['members'] if m['state']!='Z'}
    errors = re.findall(r'\[ERROR\] \[([\w.-]+)\]: process has died \[pid (\d+), exit code (-?\d+)',benchmark)
    obs = read(e/'nav_diagnostic/observer_status.json')
    require(obs['flush_complete'] and not obs['truncated'] and obs['dropped_count']==0,'OBSERVER')
    require(read(root/'removed.json')['id']==read(root/'container.json')['id'],'REMOVE')
    require(read(e/'cleanup.json')['failed']==['benchmark'] and reaps['benchmark']==[1,True],'HOLD')
    return dict(episode=ep,status='HOLD',parameters=len(checks),warnings=lifecycle(e,stability_s=3),
                goals=Counter(actions.values()),turns=trajectory(e,ep),halt_dispatches=matches,
                reap_code_empty=reaps,shutdown=[(name,code,int(pid) in live) for name,pid,code in errors],
                maps=read(e/'metrics/full_map_artifacts/artifact_manifest.json')['status'],
                elapsed_to_reap_s=(timeline[-1]['monotonic_ns']-timeline[0]['monotonic_ns'])/1e9,
                metrics={k:metrics[k] for k in ['explore_distance_m','explore_time_s','return_time_s','total_time_s']})


if __name__=='__main__':
    print(json.dumps(inspect(Path(sys.argv[1])),indent=2))
