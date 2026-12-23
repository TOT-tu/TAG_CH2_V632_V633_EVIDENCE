"""Exploration only. Sample odom along arc length; merge neighbouring turns."""
import numpy as np
import json, csv
from design import D,H,write
def detect(xy,arm=.75):
    if len(xy)<2 or not np.isfinite(xy).all():raise ValueError('ODOM')
    s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(xy,axis=0),axis=1))]
    keep=np.r_[True,np.diff(s)>0];s=s[keep];xy=xy[keep]
    peaks=[]
    def point(k):return np.array([np.interp(k,s,x) for x in xy.T])
    for k in np.arange(arm,s[-1]-arm+1e-8,.05):
        a,b=point(k)-point(k-arm),point(k+arm)-point(k)
        lengths=np.linalg.norm([a,b],axis=1)
        if min(lengths)<.1:continue
        angle=np.degrees(np.arccos(np.clip(a@b/np.prod(lengths),-1,1)))
        if angle>=90-1e-8:peaks.append((angle,k))
    taken=[]
    for a,k in sorted(peaks,reverse=True):
        if all(abs(k-l)>=1.-1e-8 for _,l in taken):taken.append((a,k))
    return len(taken),sum(a>120+1e-8 for a,k in taken)
if __name__=='__main__':
    assert detect(np.array([[0.,0],[2,0],[4,0]]))==(0,0)
    assert detect(np.array([[0.,0],[2,0],[2,2]]))==(1,0)
    assert detect(np.array([[0.,0],[2,0],[2,0],[0,0]]))==(1,1)
    out=[]
    for z in csv.DictReader((D.parent/'v645/comparison.csv').open()):
        if z['method'] not in ('O12','J-DA'):continue
        n=z['id'];root=H/('TAG_CH2_V'+n[:3])/'runs'
        e=next(root.glob(('*_' if n.startswith('635') else '')+n+'/episode'))
        def lines(p):return [json.loads(l) for l in (e/p).read_text().splitlines()]
        events=lines('metrics/episode_boundary_events.jsonl')
        assert [v['event'] for v in events]==['EXPLORATION_STARTED','FRONTIER_EXHAUSTED','RETURN_SUCCEEDED']
        a,b=[v['sim_time_ns'] for v in events[:2]]
        od=lines('nav_diagnostic/odom_pose.jsonl')
        assert all(v['episode_id']==events[0]['episode_id'] and v['record_validity']=='VALID' and v['frame_id']=='odom' for v in od)
        stamps=[v['header_stamp_ns'] for v in od]
        assert stamps[0]<=a<b<=stamps[-1] and min(np.diff(stamps))>=0
        xy=np.array([[v['payload']['position'][k] for k in 'xy'] for v in od if a<=v['header_stamp_ns']<=b])
        large,rev=detect(xy)
        out.append(dict(id=n,block=z['block'],method=z['method'],large90=large,reverse120=rev))
    assert len(out)==10
    write('turns.csv',out)
