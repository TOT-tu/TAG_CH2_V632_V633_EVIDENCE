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


def plan(scene=None,block=None):
    with (D/'schedule.csv').open() as f:
        rows=list(csv.DictReader(f))
    require(len(rows)==16,'PLAN')
    for i,r in enumerate(rows):
        r['seed']=int(r['seed'])
        require(r['run_id']==r['slot']==r['episode_id']==f'CH2_V657_SR_{657001+i}' and r['scene']=='corridor'
                and r['start']==('SR_LL','SR_UR')[i//8] and r['seed']==20264802+6*(i//2%4)
                and r['method']==('O12','JDA')[(i//8+i//2+i)%2],'ORDER')
    out=[r for r in rows if scene in (None,r['scene']) and block in (None,r['block'])]
    require(out,'EMPTY_SELECTION')
    return out

def retry(r):
    require(r['slot']==r['run_id'],'RETRY_LIMIT')
    n='CH2_V657_SR_'+str(int(r['slot'][-6:])+100)
    return dict(r,run_id=n,recovery_of=r['slot'],episode_id=n)

def validate_request(r):
    require(any(r==s or r==retry(s) for s in plan()),'NOT_AUTHORIZED')
    cfg=read(D.parent/'e2/config/sideroom_starts.json')
    require(cfg['benchmark_image_id']==IMAGE and r['start'] in cfg['starts'],'IMAGE_OR_START')
    return cfg
