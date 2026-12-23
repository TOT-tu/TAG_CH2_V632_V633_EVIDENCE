"""Offline-only V6.48 input contract and blocked schedule. No ROS or run IDs."""
import argparse,csv,hashlib,json,statistics as stats
from pathlib import Path
from collections import Counter
D=Path(__file__).resolve().parent
H=Path.home()
M=('O12','JDA','ME','WFD')
UP={'ME':('m-explore-ros2','326cf8a0b487c34246bb8f3326afbcd69576dc60'),
    'WFD':('wfd','07473294204663473fd6ae058729c4bba71b6074')}
def read(p):return json.loads(p.read_bytes())
def write(name,rows):
    with (D/name).open('w') as f:
        w=csv.DictWriter(f,list(rows[0]),lineterminator='\n')
        w.writeheader();w.writerows(rows)
def plan():
    ref=[json.loads(x) for x in (D.parent/'v634/plan.jsonl').read_text().splitlines()]
    starts={r['block_id'].split('-')[0]:(r['scene_id'],r['start_name']) for r in ref}
    out=[]
    for rep in range(4):
        for j,a in enumerate(starts):
            scene,start=starts[a]
            seed=20264801+6*rep+j
            for order,offset in enumerate((0,1,3,2),1):
                m=M[(rep+j+offset)%4]
                out.append(dict(block=f'{a}-N{rep+1}',scene=scene,start=start,seed=seed,order=order,
                                method=m,status='DRAFT_NOT_ADMITTED'))
    assert len(out)==96 and len(set(x['seed'] for x in out))==24
    assert not {r['seed'] for r in ref}&{r['seed'] for r in out}
    for a in starts:
        z=[x for x in out if x['block'].startswith(a+'-')]
        assert len({(x['method'],x['order']) for x in z})==16
        assert len({(x['method'],y['method']) for x,y in zip(z,z[1:]) if x['block']==y['block']})==12
    return out
def validate(expected,observed,nodes,identity):
    if not identity or identity!=observed.get('identity'):raise ValueError('IDENTITY')
    if not expected or Counter(nodes)!=Counter(list(expected)):raise ValueError('NODES')
    if set(expected)!=set(observed['parameters']):raise ValueError('PARAMETER_NODES')
    for node,spec in expected.items():
        actual=observed['parameters'][node]
        if not spec or set(spec)!=set(actual):raise ValueError('KEYS')
        for k,v in spec.items():
            if type(v)!=type(actual[k]) or v!=actual[k]:raise ValueError('VALUE')
def terminal(reason,goals,results,pending):
    if pending or len(goals)!=len(set(goals)) or Counter(goals)!=Counter([g for g,s in results]) or any(s not in (4,5,6) for g,s in results):
        return 'HOLD'
    if reason=='ALL_BLACKLISTED':return 'EXHAUSTED_BY_BLACKLIST'
    if reason=='EMPTY_VALID' and goals:return 'RETURN_ELIGIBLE'
    return 'REVIEW'
def history():
    data=[]
    for ver,method in [(642,'O4'),(645,'JDA'),(647,'V647')]:
        for i in range(1,6):
            n=ver*1000+i
            p=H/f'TAG_CH2_V{ver}/runs'
            ev=read(p/str(n)/'episode/runtime_stop_timeline.json')['events']
            def time(k):return next(x['monotonic_ns'] for x in ev if x['kind']==k)
            pre=(time('START_RESPONSE')-time('SESSION_STARTED'))/1e9
            attach=read(p/f'{n}.attach.json')['elapsed_s']
            assert 0<pre<attach
            wall=H/f'TAG_CH2_V{ver}/{n}.wall'
            data.append(dict(id=n,method=method,session_to_response_s=round(pre,3),attach_s=round(attach,3),
                             batch_one_s=round(float(wall.read_text()),3) if wall.exists() else ''))
    return data
def summarize():
    write('draft.csv',plan())
    h=history();write('history.csv',h)
    for m in ['O4','JDA','V647']:
        print(m,[(k,round(stats.mean(v),2)) for k in list(h[0])[2:] if (v:=[z[k] for z in h if z['method']==m and z[k]!=''])])
    # O12: use J-DA wall as planning proxy only, not as measured O12.
    internal=stats.mean(x['batch_one_s'] for x in h if x['method']=='JDA')
    for factor in [1,1.5,2]:
        hours=(48*internal*(1+factor)+95*20)/3600
        print(factor,round(hours,2),round(hours*1.2,2))
if __name__=='__main__':
    if not __debug__:raise SystemExit('assertions required')
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=['plan','preview'])
    p.add_argument('--block',choices=sorted(set(x['block'] for x in plan())))
    p.add_argument('--method',choices=M)
    a=p.parse_args()
    if a.mode=='plan':
        if a.block or a.method:p.error('plan is complete only')
        summarize()
    else:
        if not a.block or not a.method:p.error('specify block and method')
        x,=[x for x in plan() if x['block']==a.block and x['method']==a.method]
        lock=read(D.parent/'v647/release.json')
        x['source']=UP[a.method][1] if a.method in UP else lock['explorer']
        if a.method=='JDA':x['algorithm']=lock['algorithm']
        if a.method=='O12':x['source']='PENDING_O12_FREEZE'
        print(json.dumps(x))
