"""Independent post-removal audit. Never override a failed launch."""
import re
import json
from contracts import read,require


def controlled_final_term(e,events,roles):
    """Only the owned launch leader may require TERM after a completed Stop."""
    if not events or events[-1].get('code')!=-15:
        return False
    if any(x['kind'] in ('CLEANUP_ERROR','EXCEPTION') or x.get('action')=='SIGKILL'
           for x in events):
        return False
    reaps=[x for x in events if x['kind']=='REAP']
    if (not roles or roles[0]!='benchmark' or len(set(roles))!=len(roles)
            or not {'collector','observer'}.issubset(roles)
            or [x['role'] for x in reaps]!=roles[::-1]
            or [x['role'] for x in events if x['kind']=='LAUNCH']!=roles
            or any(x['empty'] is not True for x in reaps)
            or any(x['code']!=0 for x in reaps[:-1])):
        return False
    milestones=['START_ATTEMPT','END','STOP_CONFIRMED','FINAL_RPC']
    stages=[x for x in events if x['kind'] in milestones]
    if [x['kind'] for x in stages]!=milestones:
        return False
    seq=[x for x in events if x.get('role')=='benchmark' and
         x['kind'] in ('BEFORE','AFTER','GRACE_EXPIRED','EMPTY','REAP')]
    if [(x['kind'],x.get('action')) for x in seq]!=[
            ('BEFORE','SIGINT'),('AFTER','SIGINT'),('GRACE_EXPIRED','SIGINT'),
            ('BEFORE','SIGTERM'),('AFTER','SIGTERM'),('EMPTY','SIGTERM'),('REAP',None)]:
        return False
    times=[x['monotonic_ns'] for x in stages+reaps[:-1]+seq]
    if any(a>=b for a,b in zip(times,times[1:])) or seq[1].get('result')!='SENT' or seq[4].get('result')!='SENT':
        return False
    ident=read(e/'benchmark.identity.json')
    live=[m for m in seq[3]['members'] if m['state']!='Z']
    return (len(live)==1 and ident['pid']==ident['pgid']==ident['sid']
            and all(live[0][k]==ident[k] for k in ('pid','pgid','sid','start_ticks'))
            and all(m['state']=='Z' for m in seq[5]['members']))


def term_warning(e,events,closed):
    return (closed['failed'] in ([],['benchmark']) and
            controlled_final_term(e,events,closed['roles']))


def exits(e,probe=False,timeout=False,incomplete=False,observer_only=False):
    events = [json.loads(s) for s in (e/'timeline.jsonl').read_text().splitlines()]
    term = not probe and term_warning(e,events,read(e/"cleanup.json"))
    def single(kind):
        matches = [v for v in events if v['kind']==kind and v.get('role')=='benchmark'
                   and not (term and kind=='AFTER' and v.get('action')=='SIGTERM')]
        require(len(matches)==1,kind)
        return matches[0]
    groups = [x for x in events if x['kind']=='REAP']
    require(len(groups)==len(read(e/'cleanup.json')['roles']) and all(x['empty'] for x in groups)
            and (term or not read(e/'cleanup.json')['failed']),'RESIDUAL')
    require((term or single('REAP')['code']==0) and not (e/'early_gazebo_exit').exists(),'LAUNCH')
    require(read(e.parent/'removed.json')['id']==read(e.parent/'container.json')['id'],'REMOVE')
    log = (e/'benchmark.log').read_text(errors='replace')
    require('Caught exception in launch' not in log and 'Cannot shutdown a ROS adapter' not in log,'LAUNCH')
    bridge = single('BRIDGE_SIGINT')
    single('BRIDGE_EXITED')
    after = single('AFTER')
    require(after['action']=='SIGINT' and after['result']=='SENT','SIGNAL')
    alive = {m['pid']:m['start_ticks'] for m in after['members'] if m['state']!='Z'}
    pgid=read(e/'benchmark.identity.json')['pgid']
    prior={m['pid']:m['start_ticks'] for m in bridge['members'] if m['state']!='Z'}
    require(bridge['sent_ns']<after['monotonic_ns'],'SIGNAL')
    warnings = []
    if term:
        warnings.append(dict(node='benchmark',pid=read(e/'benchmark.identity.json')['pid'],
                             code=-15,reason='CONTROLLED_FINAL_SIGTERM'))
    for line in log.splitlines():
        if 'process has died' not in line:
            continue
        m = re.search(r'\[([\w.]+)-\d+\]: process has died \[pid (\d+), exit code (-?\d+),',line)
        require(m,'UNPARSED_EXIT')
        node,pid,code = m[1],int(m[2]),int(m[3])
        require(pid in alive and prior.get(pid)==alive[pid],'RUNTIME_DEATH')
        require(pid!=pgid and all(any(v['pid']==pid and v['pgid']==pgid
                                        for v in snapshot['members'])
                                  for snapshot in (bridge,after)),'FOREIGN_PID')
        # Never infer safety from a particular node name or exit code.
        # The existing no-Start probe treats the requested group INT as normal.
        if code==0 or (probe and code==-2):
            continue
        warnings.append(dict(node=node,pid=pid,code=code))
    if probe:
        require(not warnings,'PROBE_CHILD_EXIT')
        expected = {'benchmark','collector','observer'}
        if read(e/'request.json')['method']=='O12':
            expected.add('explorer')
        require({x['role'] for x in groups}==expected and [x['kind'] for x in events if x['kind'] in
                ('START_ATTEMPT','NOT_SENT')]==['NOT_SENT'],'PROBE_START')
        obs = read(e/'nav_diagnostic/observer_status.json')
        nav = e/'nav_diagnostic/navigate_status.jsonl'
        require(obs['flush_complete'] and not obs['truncated'] and
                obs['record_counts'].get('odom_pose.jsonl',0)>0 and
                not obs['record_counts'].get(nav.name,0) and
                not (e/'metrics/episode_boundary_events.jsonl').read_bytes().strip() and
                (not nav.exists() or not nav.read_bytes().strip()),'PROBE_ACTION')
    elif warnings or timeout or incomplete:
        require(any(x['kind']=='STOP_CONFIRMED' and x['monotonic_ns']<bridge['sent_ns'] for x in events),'STOP')
        files = ['actions.json','metrics/episode_boundary_events.jsonl','metrics/episode_interval_metrics.json',
                 'metrics/collector_status.json','metrics/episode_timeseries.csv',
                 'nav_diagnostic/observer_shutdown.json','nav_diagnostic/observer_status.json',
                 'nav_diagnostic/odom_pose.jsonl','nav_diagnostic/navigate_status.jsonl']
        base = 'metrics/full_map_artifacts/'
        files.append(base+'artifact_manifest.json')
        frames = ('first_after_start','exploration_end','return_succeeded','cleanup_final')
        if incomplete:
            frame = "exploration_end" if (e/base/"exploration_end.json").exists() else "terminal_failure_last_valid"
            frames = ("first_after_start",frame,"cleanup_final")
        if observer_only:
            require(incomplete and read(e/'request.json')['run_id']==650026
                    and not (e/'actions.json').exists(),'OBSERVER_ONLY')
            files[0]='me.log'
        if timeout:
            require(read(e/'request.json')['method']=='WFD' and
                    (e.parent/'container.log').read_text().strip().endswith('ValueError: WALL_TIMEOUT')
                    and read(e/'metrics/episode_interval_metrics.json')['measurement_status']=='NOT_MEASURED',
                    'NOT_TIMEOUT')
            files.remove('actions.json')
            frames = ('first_after_start','terminal_failure_last_valid','cleanup_final')
        for name in frames:
            files.extend([base+name+suffix for suffix in ('.json','.int8.gz')])
        require(all(p.stat().st_mtime_ns<bridge['wall_ns']
                    for d in ('metrics','nav_diagnostic') for p in (e/d).rglob('*')
                    if p.is_file()),'LATE_FILE')
        require(all((e/f).stat().st_size>0 and (e/f).stat().st_mtime_ns<bridge['wall_ns']
                    for f in files),'LATE_FILE')
    return warnings
