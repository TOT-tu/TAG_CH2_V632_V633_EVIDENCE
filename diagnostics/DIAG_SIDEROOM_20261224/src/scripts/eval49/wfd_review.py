"""Read-only check of interrupted pilot. Does not issue admission receipts."""
import json
import sys
from pathlib import Path
from audit import terminals,rows
from historical import check_gate
from historical import read,require,wfd_trial
from shutdown import exits


def review(root):
    probe = root/'649010/episode'
    exits(probe,probe=True)
    check_gate(probe)
    e = root/'649023/episode'
    trial = wfd_trial()
    require(read(e/'request.json')==trial,'BINDING')
    log = rows(e/'timeline.jsonl')
    def subset(kind):
        return [v for v in log if v['kind']==kind]
    begin, = subset('START_ATTEMPT')
    end, = subset('STOP_CONFIRMED')
    require([v['event'] for v in rows(e/'metrics/episode_boundary_events.jsonl')]==['EXPLORATION_STARTED']
            and (e.parent/'container.log').read_text().strip().endswith('ValueError: WALL_TIMEOUT'),'TIMEOUT')
    obs = e/'nav_diagnostic'
    quality = read(obs/'observer_status.json')
    require(quality['flush_complete'] and not quality['truncated'] and quality['dropped_count']==0,'OBSERVER')
    status = rows(obs/'navigate_status.jsonl')
    actions = terminals(e,trial['episode_id'])
    require(list(actions.values())==[4,4,4,5] and len(subset('SUBMIT'))==4,'TERMINALS')
    feedback = rows(obs/'navigate_feedback.jsonl')
    table = []
    for (uid,code),submit in zip(actions.items(),subset('SUBMIT')):
        samples = [v for v in feedback if v['goal_uuid']==uid]
        terminal = next(v for v in status if v['goal_uuid']==uid and v['event_type'] in ('SUCCEEDED','CANCELED'))
        require(submit['monotonic_ns']<=samples[0]['receive_monotonic_ns']<=terminal['receive_monotonic_ns']
                <=end['monotonic_ns'],'ORDER')
        table.append(dict(uuid=uid,status=code,
            elapsed_wall_s=round((terminal['receive_monotonic_ns']-submit['monotonic_ns'])/1e9,3),
            peak_recoveries=max(x['payload']['number_of_recoveries'] for x in samples),
            last_remaining_m=round(samples[-1]['payload']['distance_remaining'],3)))
    after, = [v for v in subset('AFTER') if v['role']=='benchmark']
    require(after['action']=='SIGINT' and after['result']=='SENT' and
            any(m['pid']==268 and m['state']!='Z' for m in after['members']),'SHUTDOWN')
    require(all(v['empty'] and v['code']==0 for v in subset('REAP')) and
            read(e.parent/'removed.json')['id']==read(e.parent/'container.json')['id'],'CLEANUP')
    benchmark = (e/'benchmark.log').read_text()
    return dict(status='HOLD',goals=table,wall_start_stop_s=(end['monotonic_ns']-begin['monotonic_ns'])/1e9,
        selection_wall_s=sum(v['elapsed_ns'] for v in subset('WFD_SELECTION'))/1e9,
        max_sample_map_age_s=max(v['map_receive_age_s'] for v in subset('POSE_SAMPLE')),
        max_abs_tf_s=max(abs(v['age_ns']) for v in subset('POSE_SAMPLE'))/1e9,
        progress_errors=benchmark.count('Failed to make progress'),
        partial_collector_distance_m=read(e/'metrics/collector_status.json')['distance_m'],
        child_deaths=[line.split(', cmd')[0] for line in benchmark.splitlines() if 'process has died' in line])


if __name__=='__main__':
    print(json.dumps(review(Path(sys.argv[1])),indent=2))
