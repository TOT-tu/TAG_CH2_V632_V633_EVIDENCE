import csv
import json
from pathlib import Path

D = Path(__file__).resolve().parent
DOC = D.parents[1]/'docs/chapter2'
IMAGE = 'sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59'


def read(path):
    return json.loads(path.read_bytes())


def require(condition, reason):
    if not condition:
        raise ValueError(reason)



CONFIG = read(D/'methods.json')
METHODS = CONFIG['methods']


def limits(r):
    return CONFIG['scenes'][r['scene']]


def plan():
    result=[]
    for i,m in enumerate(('O12','JDA'),1):
        n='DIAG_SIDEROOM_ufyo1cSi_'+m
        result.append(dict(scene='corridor',start='C3',block='C3-DIAG',order=str(i),seed=20264814,method=m,status='DIAGNOSTIC',run_id=n,slot=n,episode_id=n))
    return result
def retry(r):
    raise ValueError('NO_RETRY')
def validate_request(r):
    require(r in plan(),'DIAG_ONLY')
    cfg=read(D.parent/'e2/config/corridor_multistart_starts.json')
    require(cfg['benchmark_image_id']==IMAGE and [cfg['starts']['C3'][k] for k in ('world_x_m','world_y_m','world_z_m','world_yaw_rad')]==[-4.45,-4.85,.1,1.5708],'POSE')
    return cfg
