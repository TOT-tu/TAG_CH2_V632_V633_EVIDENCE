from pathlib import Path
import sys,json,math,csv,itertools,re,numpy as np
P=Path(__file__).parent
sys.path.insert(0,str(P/'src'))
from scripts.e2.evaluate_ch2_calibration_map import start_transform,yaw,rot
def read(f):return json.loads(f.read_text())
for f in sorted((P/'runs').glob('*/receipt.json')):
 d=f.parent;e=d/'episode';r=read(f);m=r['request']['method']
 tf=read(e/'metrics/full_map_artifacts/numeric_tf_samples.json')
 R,t,_=start_transform(read(e/'gazebo_initial_entity_pose.json'),tf)
 events=list(map(json.loads,(e/'metrics/episode_boundary_events.jsonl').open()))
 a,b,c=[v['sim_time_ns']/1e9 for v in events]
 records=list(map(json.loads,(e/'diag_tf.jsonl').open()))
 def chain(parent):
  return np.array(sorted([v['stamp_ns']/1e9,*v['translation_xyz'][:2],yaw(v['rotation_xyzw'])] for v in records if v['parent']==parent))
 A,B=chain('map'),chain('odom')
 assert A[0,0]<=a and A[-1,0]>=c
 A[:,3]=np.unwrap(A[:,3])
 rows=[]
 for ts,x,y,h in B:
  if ts<a or ts>c:continue
  tx,ty,angle=[np.interp(ts,A[:,0],A[:,k]) for k in [1,2,3]]
  mp=rot(angle)@np.array([x,y])+[tx,ty]
  X,Y=R.T@(mp-t)
  region='corridor'
  if Y < -2.1:region='lower_left' if X<-2 else 'lower_mid' if X<2 else 'lower_right'
  if Y > 2.1:region='upper_left' if X<0 else 'upper_right'
  rows.append(dict(sim_s=ts,elapsed_s=round(ts-a,3),phase='explore' if ts<=b else 'return',map_x=mp[0],map_y=mp[1],map_yaw=math.remainder(h+angle,2*math.pi),world_est_x=X,world_est_y=Y,region=region))
 with (P/(m+'_route.csv')).open('w') as out:
  w=csv.DictWriter(out,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
 print(m,len(rows),'tf gaps',np.max(np.diff(A[:,0])),np.max(np.diff(B[:,0])))
 for k,chunk in itertools.groupby(rows,key=lambda r:(r['phase'],r['region'])):
  g=list(chunk);xx=[q['world_est_x'] for q in g];yy=[q['world_est_y'] for q in g]
  print(k,g[0]['elapsed_s'],g[-1]['elapsed_s'],'x %.2f..%.2f y %.2f..%.2f'%(min(xx),max(xx),min(yy),max(yy)))
 print('5s',[(round(x['world_est_x'],1),round(x['world_est_y'],1)) for x in rows[::125]])
 print('No progress', (e/'explorer.log').read_text().count('NO_PROGRESS_MEMORY'))
 print({k:r.get(k) for k in ['reason','endpoint','actions','registration','sensitivity','roi','return_attempts','explore_distance_m','explore_time_s','return_time_s','total_time_s','large90','reverse120','warning']})
