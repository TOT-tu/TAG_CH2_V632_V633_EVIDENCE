"""Strict episode admission from actual artifacts, no acceptance from exit code alone."""
import json
import sys
import numpy as np
from contracts import DOC,read,require,limits,METHODS
sys.path.insert(0,str(DOC/'v648'))
from turns import detect


def rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def return_tail(stamps,a,b,c):
    gap=c-stamps[-1]
    require(len(stamps)>1 and stamps[0]<=a<b<=stamps[-1] and b<c
            and gap<=1_000_000_000 and min(np.diff(stamps))>=0,'TIME')
    return max(0,gap)


def trajectory(e,ep,end='FRONTIER_EXHAUSTED',warnings=None):
    events = rows(e/'metrics/episode_boundary_events.jsonl')
    require([v['event'] for v in events]==['EXPLORATION_STARTED',end,'RETURN_SUCCEEDED']
            and all(i['episode_id']==ep for i in events),'BOUNDARIES')
    a,b,c = [v['sim_time_ns'] for v in events]
    od = rows(e/'nav_diagnostic/odom_pose.jsonl')
    require(od and all(v['episode_id']==ep and v['record_validity']=='VALID' and v['frame_id']=='odom' for v in od),'ODOM')
    stamps = [v['header_stamp_ns'] for v in od]
    gap=return_tail(stamps,a,b,c)
    if gap:
        metrics=read(e/'metrics/episode_interval_metrics.json')
        links=metrics['associations']
        require(metrics['time_measurement_status']=='PASS' and len(links)==3 and
                all(x['event']==y['event'] and x['association_status']=='PASS'
                    and x['source_sim_time_ns']==y['sim_time_ns']
                    and x['left_odom_stamp_ns']<=y['sim_time_ns']<=x['right_odom_stamp_ns']
                    for x,y in zip(links,events)),'RETURN_TIME_BINDING')
        if warnings is not None:
            warnings.append(dict(reason='OBSERVER_RETURN_TAIL',gap_ns=gap))
    angles = detect(np.array([[v['payload']['position'][k] for k in 'xy'] for v in od
                            if a<=v['header_stamp_ns']<=b]))
    return tuple(map(int,angles))


def terminals(e,ep,cap=None):
    final = {}
    for s in rows(e/'nav_diagnostic/navigate_status.jsonl'):
        require(s['episode_id']==ep and s['goal_uuid'],'FOREIGN_ACTION')
        final[s['goal_uuid']] = s['event_type']
    require(len(final)>0 and (cap is None or len(final)<=cap) and set(final.values())<={'SUCCEEDED','CANCELED','ABORTED'},'UNKNOWN_TERMINAL')
    return {uid:{'SUCCEEDED':4,'CANCELED':5,'ABORTED':6}[value] for uid,value in final.items()}


def audit(e,r,warnings=None):
    ep = r['episode_id']
    require(read(e/'request.json')==r and read(e/'result.json')['episode_id']==ep,'IDENTITY')
    from shutdown import term_warning
    closed=read(e/'cleanup.json')
    require(not closed['failed'] or term_warning(e,rows(e/'timeline.jsonl'),closed),'CLEANUP')
    gates = [x['kind'] for x in rows(e/'timeline.jsonl') if x['kind'] in ('START_ATTEMPT','STOP_CONFIRMED')]
    require(gates==['START_ATTEMPT','STOP_CONFIRMED'],'START_STOP')
    obs = read(e/'nav_diagnostic/observer_status.json')
    require(obs['status']=='PASS' and obs['truncated'] is False and obs['costmap_truncated'] is False
            and obs['flush_complete'] and obs['dropped_count']==0,'OBSERVER')
    metrics = read(e/'metrics/episode_interval_metrics.json')
    require(metrics['measurement_status']=='PASS' and metrics['episode_id']==ep,'METRICS')
    require(read(e/'metrics/collector_status.json')['status']=='PASS','COLLECTOR')
    for stem in ('exploration_end','cleanup_final'):
        require((e/'metrics/full_map_artifacts'/(stem+'.int8.gz')).stat().st_size>0,'MAP')
    actions = terminals(e,ep,limits(r)["nav_limit"])
    require(len(actions)>1,"RETURN_COUNT")
    require(actions==read(e/'actions.json') and actions[metrics['return_goal_uuid']]==4,'RETURN')
    if "online" in METHODS[r["method"]]:
        require(read(e/'oracle_cleanup_status.json')['status']=='ORACLE_IDLE_CONFIRMED','ORACLE')
    reason = read(e/'result.json')['reason']
    end = 'FRONTIER_EXHAUSTED'
    if METHODS[r["method"]]["adapter"] in ("me","wfd"):
        require(reason=='EMPTY_VALID' or (r['method']=='ME' and reason=='ALL_BLACKLISTED'),'END_REASON')
        require([x['reason'] for x in rows(e/'timeline.jsonl') if x['kind']=='END']==[reason],'END_TRACE')
        if r['method']=='ME':
            import re
            require(set(re.findall(r'ME_END (\w+)',(e/'me.log').read_text()))=={reason},'ME_END')
        elif r.get('implementation')=='benchmark_nearest':
            choices = [x for x in rows(e/'timeline.jsonl') if x['kind']=='WFD_SELECTION']
            require(choices and choices[-1]['state']=='EMPTY_VALID' and
                    choices[-1]['centroids']==0 and choices[-1]['xy'] is None,'WFD_NOT_EMPTY')
        if reason=='ALL_BLACKLISTED':
            end = reason
        require(metrics['exploration_end_event']==end,'METRIC_END')
    large,rev = trajectory(e,ep,end,warnings)
    return dict(request=r,starts=gates.count('START_ATTEMPT'),actions=len(actions),
                reason=read(e/'result.json')['reason'],large90=large,reverse120=rev,
                **{k:metrics[k] for k in ('explore_distance_m','explore_time_s','total_time_s','return_time_s')})
