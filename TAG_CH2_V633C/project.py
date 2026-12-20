"""Independent 2-D transform and int8 recount using production mask points."""
import cmath, gzip, hashlib, json, math, sys
from pathlib import Path
import numpy as np
from scripts.e2.scene_start_audit import calibrate

if not __debug__:
    raise RuntimeError('Assertions required')
p = Path(sys.argv[1])
e = p/'episode'
m = e/'metrics/full_map_artifacts'
def read(path):
    return json.loads(path.read_bytes())
def xy(v):
    return complex(*v[:2])
def rot(q):
    x,y,z,w = q
    return cmath.exp(1j*math.atan2(2*(w*z+x*y), 1-2*(y*y+z*z)))
def pose(t):
    a,b = t['map_to_odom'],t['odom_to_base']
    return xy(a['translation_xyz'])+rot(a['rotation_xyzw'])*xy(b['translation_xyz']), rot(a['rotation_xyzw'])*rot(b['rotation_xyzw'])
cov = read(p.with_suffix('.coverage_evaluation.json'))
world = read(e/'gazebo_initial_entity_pose.json')
tf = read(m/'numeric_tf_samples.json')['samples']
start,heading = pose(tf['exploration_start'])
report,points = calibrate(world['scene_id'])
assert report['mask_sha256']==cov['mask_sha256']
mapped = start+(points[:,0]+1j*points[:,1]-xy(world['position_xyz']))*heading/rot(world['orientation_xyzw'])
for snap in cov['snapshots']:
    name = snap['name']
    meta = read(m/(name+'.json'))
    raw = gzip.decompress((m/(name+'.int8.gz')).read_bytes())
    assert hashlib.sha256(raw).hexdigest()==meta['data_sha256']
    grid = np.frombuffer(raw,dtype='int8').reshape(meta['height'],meta['width'])
    idx = (mapped-xy(meta['origin_position_xyz']))/rot(meta['origin_orientation_xyzw'])/meta['resolution_m']
    col,row = np.floor(idx.real).astype(int),np.floor(idx.imag).astype(int)
    valid = (col>=0)&(row>=0)&(col<meta['width'])&(row<meta['height'])
    sample = grid[row[valid],col[valid]]
    known = int((sample>=0).sum())
    assert known==snap['roi_known_free_cells']+snap['roi_known_occupied_cells']
    print(name,known,len(mapped),round(100*known/len(mapped),4))
events = [json.loads(line) for line in (e/'metrics/episode_boundary_events.jsonl').read_text().splitlines()]
if read(e/"runtime_stop_trigger.json")["reason"]=="TIME_LIMIT_REACHED":
    assert [v["event"] for v in events]==["EXPLORATION_STARTED"]
    assert any(s["name"]=="terminal_failure_last_valid" for s in cov["snapshots"])
    raise SystemExit(0)
assert [v['event'] for v in events]==['EXPLORATION_STARTED','FRONTIER_EXHAUSTED','RETURN_SUCCEEDED']
print('return_map_delta_m',round(abs(pose(tf['return_succeeded'])[0]-start),4))
