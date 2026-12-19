import json,math,sys
from pathlib import Path
name=sys.argv[1]
p=Path('runs')/name
j=lambda f:json.loads(Path(f).read_text())
obs=j(name+'.probe.json')
g=j('B0.geometry.json' if name.startswith('B0') else str(p)+'.geometry.json')
assert obs['actual_rmw']=='rmw_fastrtps_cpp'
for k in ['local_costmap','global_costmap']:
 a=obs[k]
 assert sorted(json.loads(a['footprint']))==sorted(g['footprint']),a
 assert a['footprint_padding']==g['padding_m'] and a['resolution']==g['resolution'],a
pose=j(p/'episode/gazebo_initial_entity_pose.json')
assert pose['expected_world_pose']==g['starts'][pose['start_name']]['pose']
assert pose['world_sha256']==g['world_sha256']
result=dict(name=name,xyz=pose['position_xyz'],error=pose['position_error_m'],actual_rmw=obs['actual_rmw'])
for k in ['/scan','/local_costmap/costmap']:
 m=obs[k];dx,dy,_=m['translation'];x,y,z,w=m['rotation']
 def xy(a,b):return (dx+(1-2*(y*y+z*z))*a+2*(x*y-z*w)*b,dy+2*(x*y+z*w)*a+(1-2*(x*x+z*z))*b)
 if k=='/scan':
  pts=[xy(d*math.cos(m['angle_min']+i*m['step']),d*math.sin(m['angle_min']+i*m['step'])) for i,d in enumerate(m['ranges']) if d is not None]
 else:
  def cell(i):
   r,c=divmod(i,m['width'])
   return xy(m['origin'][0]+(c+.5)*m['resolution'],m['origin'][1]+(r+.5)*m['resolution'])
  pts=[cell(i) for i,v in enumerate(m['cells']) if v==100]
  inside=[v for i,v in enumerate(m['cells']) if (lambda a,b:abs(a)<=.23 and abs(b)<=.20)(*cell(i))]
  assert inside and min(inside)>=0 and max(inside)<99,(min(inside),max(inside))
  result['peak_inside']=max(inside)
 assert pts
 result[k]=dict(count=len(pts),nearest_center=min(math.hypot(a,b) for a,b in pts),nearest_padded=min(math.hypot(max(0,abs(a)-.23),max(0,abs(b)-.20)) for a,b in pts),forward_gap=min((a-.23 for a,b in pts if a>0 and abs(b)<=.20),default=None))
print(json.dumps(result))
