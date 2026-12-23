from extract import *
jobs=read(root/'summary.json')['records']
assert len(jobs)==16
save(root/'shutdown_warnings.csv',[dict(run_id=r['request']['run_id'],**w) for r in jobs for w in r['warning']])
partial=[]
for r in jobs:
    n=r['request']['run_id']
    e=root/'runs'/n/'episode'
    assert read(e.parent/'removed.json')['id']==read(e.parent/'container.json')['id']
    if r['reason']!='WALL_TIMEOUT':continue
    a=lines(e/'metrics/episode_boundary_events.jsonl')[0]['sim_time_ns']
    end=next(v['monotonic_ns'] for v in lines(e/'timeline.jsonl') if v['kind']=='END')
    od=[o for o in lines(e/'nav_diagnostic/odom_pose.jsonl') if o['header_stamp_ns']>=a and o['receive_monotonic_ns']<=end]
    assert all(o['record_validity']=='VALID' for o in od)
    t=np.array([o['header_stamp_ns'] for o in od])/1e9
    assert min(np.diff(t))>=0
    xy=np.array([[o['payload']['position'][k] for k in 'xy'] for o in od])
    partial.append(dict(run_id=n,samples=len(od),observed_sim_s=t[-1]-t[0],observed_distance_m=np.sum(np.linalg.norm(np.diff(xy,axis=0),axis=1)),max_gap_s=max(np.diff(t))))
save(root/'timeout_observed_only.csv',partial)
