"""Replay the two development blocks. This never authorizes a Start or a rerun."""
import json
import re
import sys
from pathlib import Path
from audit import rows, terminals
from historical import read, require, plan, remaining_trials, validate_request
from pilot_roi import coverage
from scripts.e2.v635_calibrate import grade


def summarize(folder, r):
    e = folder/'episode'
    require(read(e/'request.json')==r and read(folder/'removed.json')['id']==read(folder/'container.json')['id'],'ID')
    log = rows(e/'timeline.jsonl')
    seed = read(e/'gazebo_seed.json')
    cmd = ' '.join(seed['cmd']).split()
    require(seed['episode_id']==r['episode_id'] and cmd.count('--seed')==1 and
            cmd[cmd.index('--seed')+1]==str(r['seed']),'SEED')
    kinds = [x['kind'] for x in log]
    require(kinds.count('START_ATTEMPT')==kinds.count('STOP_CONFIRMED')==1 and
            kinds.index('START_ATTEMPT')<kinds.index('STOP_CONFIRMED'),'START_STOP')
    groups = [x for x in log if x['kind']=='REAP']
    require(groups and all(x['empty'] for x in groups),'PROCESS_GROUP')
    obs = read(e/'nav_diagnostic/observer_status.json')
    require(obs['status']=='PASS' and obs['flush_complete'] and not obs['truncated']
            and not obs['costmap_truncated'] and obs['dropped_count']==0,'OBSERVER')
    actions = terminals(e,r['episode_id'])
    if r['method']=='JDA':
        require(read(e/'oracle_cleanup_status.json')['status']=='ORACLE_IDLE_CONFIRMED','ORACLE')
    if r['method']=='WFD':
        source, = [x['sha256'] for x in log if x['kind']=='WFD_SOURCE']
        require(source=='74901e638fad6d10f028bd444ae6770246035a3272cdbcb04ce3c762f1f5290a','WFD')
    metrics = read(e/'metrics/episode_interval_metrics.json')
    end = [x['reason'] for x in log if x['kind']=='END']
    events = rows(e/'metrics/episode_boundary_events.jsonl')
    timeout = not end and (folder/'container.log').read_text().strip().endswith('ValueError: WALL_TIMEOUT')
    if timeout:
        require([x['event'] for x in events]==['EXPLORATION_STARTED']
                and r['method']=='WFD' and metrics['measurement_status']=='NOT_MEASURED','TIMEOUT')
        reason = 'WALL_TIMEOUT'
        attempts = 0
    else:
        reason, = end
        require(metrics['measurement_status']=='PASS' and actions==read(e/'actions.json') and
                actions[metrics['return_goal_uuid']]==4 and events[-1]['event']=='RETURN_SUCCEEDED','RETURN')
        if r['method']=='ME':
            text = (e/'me.log').read_text()
            require(re.findall(r'ME_END (\w+)',text)==end and 'ME_CANCEL_ACK 0' in text,'ME')
            accepted = re.findall(r'ME_ACCEPT ([a-f0-9-]+)',text)
            done = re.findall(r'ME_TERMINAL ([a-f0-9-]+) (\d+)',text)
            require(len(set(accepted))==len(accepted) and sorted(accepted)==sorted(u for u,_ in done)
                    and all(actions[u.replace('-','')]==int(s) for u,s in done),'ME_UUID')
            attempts = kinds.count('SUBMIT')
        elif r['method']=='WFD':
            choices = [x for x in log if x['kind']=='WFD_SELECTION']
            require(choices[-1]['state']=='EMPTY_VALID' and choices[-1]['centroids']==0,'EMPTY')
            attempts = kinds.count('SUBMIT')-sum(x['state']=='DISPATCH' for x in choices)
        else:
            attempts = (e/'explorer.log').read_text().count('Return-to-start goal accepted')
        require(attempts>0,'ATTEMPTS')
    roi = coverage(e,validate_request)
    frame = 'terminal_failure_last_valid' if timeout else 'exploration_end'
    v = roi['frames'][frame]
    reg = v['registration']
    return dict(request=r,actions=len(actions),reason=reason,return_attempts=attempts,
        wall_env_to_reap_s=(groups[-1]['monotonic_ns']-log[0]['monotonic_ns'])/1e9,
        metrics={k:metrics[k] for k in ('explore_distance_m','explore_time_s','return_time_s','total_time_s')},
        cleanup_failed=read(e/'cleanup.json')['failed'],boundary=[x['event'] for x in events],
        frame=frame,roi_percent=v['percent'],roi_cells=roi['roi_cells'],
        original=reg['status'],windows=reg['accepted'],supplementary=grade(reg),
        endpoint='FAIL' if timeout else ('NOT_VERIFIED' if reg['status']!='PASS' else
                  ('PASS' if v['percent']>=99 else 'FAIL')))


if __name__=='__main__':
    root = Path(sys.argv[1])
    print(json.dumps([summarize(root/str(r['run_id']),r) for r in plan()[:2]+remaining_trials()],indent=2))
