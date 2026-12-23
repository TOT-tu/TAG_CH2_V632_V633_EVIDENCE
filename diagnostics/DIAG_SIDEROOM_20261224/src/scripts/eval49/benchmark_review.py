"""Replay pilot diagnostics from local runs or the independently retrieved archive."""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from audit import rows, terminals
from contracts import read, require


def review(folder):
    e = folder/'episode'
    req = read(e/'request.json')
    log = rows(e/'timeline.jsonl')
    by = defaultdict(list)
    for x in log:
        by[x['kind']].append(x)
    require(str(req['run_id']) == folder.name and len(by['START_ATTEMPT']) == 1, 'IDENTITY')
    diag = e/'nav_diagnostic'
    final = terminals(e, req['episode_id'])
    fb = defaultdict(list)
    for x in rows(diag/'navigate_feedback.jsonl'):
        require(x['goal_uuid'] in final and x['episode_id'] == req['episode_id'], 'FEEDBACK')
        fb[x['goal_uuid']].append(x['payload'])
    actions = []
    for uid, status in final.items():
        samples = fb[uid]
        item = dict(uuid=uid, status=status, feedback=len(samples))
        if samples:
            item.update(nav_s=max(x['navigation_time_ns'] for x in samples)/1e9,
                        recoveries=max(x['number_of_recoveries'] for x in samples),
                        last_remaining_m=samples[-1]['distance_remaining'])
        actions.append(item)
    events = rows(e/'metrics/episode_boundary_events.jsonl')
    report = dict(request=req, terminal_counts=Counter(final.values()), actions=actions,
                  end=[x['reason'] for x in by['END']], boundaries=[x['event'] for x in events],
                  stop=len(by['STOP_CONFIRMED']), reaped=by['REAP'],
                  env_to_reap_s=(by['REAP'][-1]['monotonic_ns']-by['ENV'][0]['monotonic_ns'])/1e9,
                  removed=read(folder/'removed.json')['status'])
    if req['method'] == 'ME':
        text = (e/'me.log').read_text()
        accepted = re.findall(r'ME_ACCEPT ([a-f0-9-]+)',text)
        results = re.findall(r'ME_TERMINAL ([a-f0-9-]+) (\d+)',text)
        done = {u.replace('-',''):int(s) for u,s in results}
        require(len(done)==len(results)==len(accepted) and
                set(done)=={u.replace('-','') for u in accepted} and
                all(final[u]==s for u,s in done.items()), 'ME_UUID')
        require(re.findall(r'ME_END (\w+)',text)==report['end']==['ALL_BLACKLISTED']
                and 'ME_CANCEL_ACK 0' in text, 'ME_REASON')
        report.update(exploration=Counter(done.values()), blacklist=read(folder/'blacklist.json'))
    else:
        selections = by['WFD_SELECTION']
        require(len(selections)>0 and all(
            (x['state']=='EMPTY_VALID' and x['centroids']==0 and x['xy'] is None) or
            (x['state'] in ('BLOCKED_WAIT','DISPATCH') and x['centroids']>0 and x['xy'] is not None)
            for x in selections), 'SELECTION')
        report.update(source=by['WFD_SOURCE'], selections=Counter(x['state'] for x in selections),
                      sent=len(by['SUBMIT']), results=len(by['RESULT']),
                      map_age_max_s=max(x['map_receive_age_s'] for x in by['POSE_SAMPLE']))
    return report


if __name__ == '__main__':
    print(json.dumps([review(Path(sys.argv[1])/n) for n in ('649004','649033')],indent=2))
