import sys,json
sys.path.insert(0,'src/scripts/eval49')
from transport import *
from contracts import plan,retry
from scripts.e2.scene_start_audit import calibrate
from scripts.e2.multistart_contract import resolve_scene_start
g=read(Path('config/geometry_audit.json'))
a,p=calibrate('corridor')
assert len(p)==28527 and a['mask_sha256']==g['mask_sha256']
assert all(x['net_lower_bound_m']>0 for x in read(Path('config/door_clearance.json')))
ids=set()
for row in plan():
 for r in [row,retry(row)]:
    validate_request(r)
    b=resolve_scene_start(ROOT,'corridor',r['start'])
    assert b['start_name']==r['start'] and g['starts'][r['start']]['net_gap_m']>0
    ids.add(r['run_id'])
    try:validate_request(dict(r,seed=0))
    except ValueError as e:assert str(e)=='NOT_AUTHORIZED'
    else:raise AssertionError
assert len(ids)==32
assert not any(str(x['run_id']) in ids|{n[-6:] for n in ids} for x in read(GLOBAL_REGISTRY)['reservations'])
v=read(H/'diagnostics/DIAG_SIDEROOM_20261224/runtime_environment_comparison.json')
v['shared'].pop('seed');v['differences']=['SR_LL/SR_UR isolated schedule and registry','continuous TF observer','seeds per config/schedule.csv']
Path('runtime_environment_comparison.json').write_text(json.dumps(v))
print('PASS',len(p),a['mask_sha256'],len(ids))
