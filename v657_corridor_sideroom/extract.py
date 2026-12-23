"""Offline export from accepted receipts. Never write inside a run."""
from room import room
from pathlib import Path
import csv,sys,json,math,hashlib,gzip,shutil,re
import numpy as np
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root/'src'))
from scripts.e2.evaluate_ch2_calibration_map import start_transform,yaw,rot

def read(f):return json.loads(f.read_bytes())
def lines(f):return list(map(json.loads,f.open()))
def save(f,data):
    with f.open('w') as out:
        w=csv.DictWriter(out,fieldnames=data[0]);w.writeheader();w.writerows(data)
def extract(d,out):
    r=read(d/'receipt.json');q=r['request'];e=d/'episode';m=e/'metrics/full_map_artifacts'
    assert r['starts']==1 and r['state']=='RECORDED' and d.name==q['run_id']
    out.mkdir(parents=True,exist_ok=True)
    meta=read(m/(r['frame']+'.json'))
    assert meta['run_id']==q['episode_id']
    for ext in ('.int8.gz','.json'):
        shutil.copyfile(m/(r['frame']+ext),out/(r['frame']+ext))
    data=(out/(r['frame']+'.int8.gz')).read_bytes()
    assert hashlib.sha256(data).hexdigest()==meta['compressed_sha256'] and hashlib.sha256(gzip.decompress(data)).hexdigest()==meta['data_sha256']
    cfg=read(e/'prestart_parameter_readback.json')
    assert cfg['status']=='PASS' and cfg['episode_id']==q['episode_id']
    params=[p for node in cfg['parameter_results'].values() for p in node]
    assert params and all(p['status']=='PASS' and p['actual_value']==p['expected_value'] for p in params)
    shutil.copyfile(e/'prestart_parameter_readback.json',out/'prestart_parameter_readback.json')
    tf=read(m/'numeric_tf_samples.json');g=read(e/'gazebo_initial_entity_pose.json')
    R,t,align=start_transform(g,tf)
    records=lines(e/'diag_tf.jsonl')
    def chain(parent,child):
        v={a['stamp_ns']:[*a['translation_xyz'][:2],yaw(a['rotation_xyzw'])] for a in records if (a['parent'],a['child'])==(parent,child)}
        return np.array([[ts/1e9,*v[ts]] for ts in sorted(v)])
    A,B=chain('map','odom'),chain('odom','base_footprint')
    assert len(A)>1 and len(B)>1
    ev=[a['sim_time_ns']/1e9 for a in lines(e/'metrics/episode_boundary_events.jsonl')]
    a=ev[0];b=ev[1] if len(ev)>=2 else math.inf;c=ev[2] if len(ev)==3 else min(A[-1,0],B[-1,0])
    A[:,3]=np.unwrap(A[:,3]);pts=[]
    for ts,x,y,h in B:
        if ts<max(a,A[0,0]) or ts>min(A[-1,0],c):continue
        tx,ty,angle=[np.interp(ts,A[:,0],A[:,k]) for k in [1,2,3]]
        mp=rot(angle)@np.array([x,y])+[tx,ty]
        X,Y=R.T@(mp-t)
        pts.append(dict(sim_time_s=ts,elapsed_s=round(ts-a,6),phase='explore' if ts<=b else 'return',map_x=mp[0],map_y=mp[1],map_yaw_rad=math.remainder(h+angle,2*math.pi),world_est_x=X,world_est_y=Y))
    save(out/'trajectory.csv',pts)
    align.update(run_id=d.name,registration=r['registration'],reg15=r['sensitivity'],roi=r['roi'],frame=r['frame'],samples=len(pts),map_gap_s=float(max(np.diff(A[:,0]))),base_gap_s=float(max(np.diff(B[:,0]))),start_gap_s=pts[0]['sim_time_s']-a,end_gap_s=c-pts[-1]['sim_time_s'],source='TF interpolation; initial rigid transform; not Gazebo truth')
    (out/'alignment.json').write_text(json.dumps(align,indent=2))
    actions=read(e/'actions.json');rec={};dur={}
    for event in lines(e/'nav_diagnostic/navigate_feedback.jsonl'):
        k=event['goal_uuid'];v=event['payload']
        assert k in actions
        rec[k]=max(rec.get(k,0),v['number_of_recoveries'])
        dur[k]=max(dur.get(k,0),v['navigation_time_ns']/1e9)
    log=(e/'explorer.log').read_text()
    stalls=re.findall(r'NO_PROGRESS_MEMORY dispatch_id=(\d+)',log)
    for i in stalls:assert f'dispatch_id={i} NavigateToPose terminal_status=5' in log
    assert len(actions)==r['actions']
    n=r['return_attempts']
    return dict(run_id=d.name,start=q['start'],seed=q['seed'],method=q['method'],endpoint=r['endpoint'],reason=r['reason'],roi=r['roi'],reg20=r['registration']['status'],reg15=r['sensitivity'],**{k:r.get(k) for k in ('explore_distance_m','explore_time_s','return_time_s','total_time_s')},nav_goals_total=len(actions),explore_goals=len(actions)-n,first_return=r['first_return'],return_retries=max(0,n-1),large90=r.get('large90'),reverse120=r.get('reverse120'),no_progress_cancels=len(stalls),nav2_recoveries=sum(rec.values()),nav2_progress_failures=(e/'benchmark.log').read_text().count('Failed to make progress'),wall_status='WALL_TIMEOUT' if r['reason']=='WALL_TIMEOUT' else 'WITHIN_LIMIT',feedback_missing=len(actions)-len(rec),max_action_feedback_s=max(dur.values(),default=None),task_wall_s=r['task_wall_s'],slot=q['slot'],params_checked=len(params),shutdown_warnings=len(r['warning']),**room(pts,q['start'],r['returned']))
if __name__=='__main__':
    jobs=read(root/'summary.json')['records']
    assert len(jobs)==16 and len({j['request']['slot'] for j in jobs})==16
    rows=[extract(root/'runs'/r['request']['run_id'],root/'exports'/r['request']['run_id']) for r in jobs]
    save(root/'runs_v657_16.csv',rows)
