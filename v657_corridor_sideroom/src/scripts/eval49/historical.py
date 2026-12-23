"""Read-only historical V6.49 bindings. Never imported by the formal entry."""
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


def plan(pilot=True, scene=None, block=None):
    with (DOC/'v648/draft.csv').open() as f:
        rows = list(csv.DictReader(f))
    require(len(rows)==96 and len({(r['block'],r['method']) for r in rows})==96,'PLAN')
    result = []
    for i,r in enumerate(rows,1):
        if pilot:
            if i>8:
                break
            n = 649000+i
            r.update(run_id=n,seed=20264901+(i-1)//4,block=r['block'][:2]+'-P1',
                     episode_id=f"CH2_V649_PILOT_{r['method']}_{r['start']}_{n}",
                     status='ENGINEERING_ONLY')
        if (not scene or scene==r['scene']) and (not block or block==r['block']):
            result.append(r)
    require(result,'EMPTY_SELECTION')
    return result


def probe():
    return dict(plan()[0],run_id=649009,episode_id='CH2_V649_STOP_ONLY_649009',status='NO_START')


def wfd_recovery():
    return dict(plan()[2],run_id=649013,recovery_of=649003,
                episode_id='CH2_V649_PILOT_WFD_S0_649013')


def wfd_probe():
    return dict(plan()[2],run_id=649010,episode_id='CH2_V649_GATE_WFD_S0_649010',status='NO_START')


def wfd_trial():
    return dict(plan()[2],run_id=649023,episode_id='CH2_V649_PILOT_WFD_S0_649023',
                admission=649010,previous=649013)


def remaining_trials():
    rows = plan()
    trial = dict(rows[2],run_id=649033,episode_id='CH2_V649_BENCH_WFD_S0_649033')
    return [dict(r,implementation='benchmark_nearest') if r['method']=='WFD' else r
            for r in [rows[3],trial,*rows[4:]]]


def validate_request(r):
    require(r in plan() or r in remaining_trials() or r in (probe(),wfd_recovery(),wfd_probe(),wfd_trial()),'NOT_AUTHORIZED')
    cfg = read(D.parent/'e2/config'/f"{r['scene']}_multistart_starts.json")
    require(cfg['benchmark_image_id']==IMAGE,'IMAGE')
    return cfg


def check_gate(e):
    require(read(e/'request.json')==wfd_probe(),'PROBE_ID')
    params = read(e/'prestart_parameter_readback.json')
    audit_gate = read(e/'prestart_start_gate_audit.json')
    require(params['status']=='PASS' and params['episode_id']==audit_gate['episode_id']==wfd_probe()['episode_id']
            and params['parameter_results']['/evaluation'][0]['actual_value'] is True
            and audit_gate['start_attempted_monotonic_ns'] is None,'PARAMETERS')
    samples = [v for v in map(json.loads,(e/'timeline.jsonl').read_text().splitlines()) if v['kind']=='POSE_SAMPLE']
    require(len(samples)==1,'SAMPLE_COUNT')
    s = samples[0]
    require(0<s['clock_ns'] and abs(s['clock_ns']-s['tf_ns'])<10**9 and
            0<=s['map_receive_age_s']<5 and params['readback_completed_monotonic_ns']<
            s['monotonic_ns']<audit_gate['gate_completed_monotonic_ns'],'FRESHNESS')
