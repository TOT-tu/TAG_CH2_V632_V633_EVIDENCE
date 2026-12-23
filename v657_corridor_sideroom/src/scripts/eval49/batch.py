"""V6.50 formal scheduler. Only the explicit run command can reserve a slot."""
import argparse
from collections import Counter
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess
import time

from contracts import plan, retry, read, require, validate_request, D
from transport import ROOT, RUNS, DEFAULT_REGISTRY, execute, preflight
from outcome import cold, evaluate

BASE = RUNS.parent
FREEZE = D/'freeze.sha256'


def write(path,data):
    with path.open('x') as f:
        json.dump(data,f,indent=2)
        f.flush()
        os.fsync(f.fileno())


def status(base,**fields):
    temp = base/f'.status.{os.getpid()}'
    temp.write_text(json.dumps(dict(time=time.time(),**fields),indent=2))
    temp.replace(base/'status.json')


def digest(folder):
    h = hashlib.sha256()
    for p in sorted(folder.rglob('*')):
        if p.is_file() and p!=folder/'receipt.json':
            h.update(str(p.relative_to(folder)).encode()+b'\0'+hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def replay(folder,r):
    require((folder/'receipt.json').is_file(),'UNRESOLVED_SLOT:'+folder.name)
    receipt = read(folder/'receipt.json')
    require(receipt['request']==r and receipt['sha256']==digest(folder),'EVIDENCE:'+folder.name)
    return receipt


def inspect(root,slots,verify=False):
    completed, queue = [],[]
    for r in slots:
        first = root/str(r['run_id'])
        second = root/str(retry(r)['run_id'])
        if not first.exists():
            require(not second.exists(),'ORPHAN_RETRY')
            queue.append(r)
            continue
        receipt = replay(first,r)
        if receipt['state']=='COLD':
            cold(first,r)
            r = retry(r)
            if not second.exists():
                queue.append(r)
                continue
            first = second
            receipt = replay(first,r)
        else:
            require(not second.exists(),'REPEATED_START')
        require(receipt['state']=='RECORDED' and receipt['starts']==1,'DOUBLE_COLD')
        if verify:
            verified=evaluate(first,r)
            # Pre-V6.50e receipts omitted group SIGINT. Still verify every raw exit.
            if 'shutdown_schema' not in receipt:
                verified['warning']=[w for w in verified['warning'] if w.get('code')!=-2]
            else:
                require(receipt['shutdown_schema']=='all_child_exits_v1','SHUTDOWN_SCHEMA')
            require(all(receipt[k]==v for k,v in verified.items()),'REPLAY')
        completed.append(receipt)
    return completed,queue


def attempt(root,r):
    folder = root/str(r['run_id'])
    begin = time.time()
    try:
        execute(r)
    except subprocess.CalledProcessError as err:
        if err.cmd[:3]!=['docker','start','-a']:
            raise
        result = cold(folder,r)
    else:
        result = evaluate(folder,r)
    if result['state']=='RECORDED':
        result['shutdown_schema']='all_child_exits_v1'
    result.update(sha256=digest(folder),wall_s=time.time()-begin,finished=time.time())
    write(folder/'receipt.json',result)
    print(json.dumps(result),flush=True)
    return result


def schedule(root,queue):
    base = root.parent
    try:
        for slot in queue:
            r = slot
            while True:
                last = max((p.stat().st_mtime for p in root.glob('*/receipt.json')),default=0)
                time.sleep(max(0,20-(time.time()-last)))
                status(base,state='RUNNING',request=r)
                result = attempt(root,r)
                if result['state']=='RECORDED':
                    break
                require(r['run_id']==r['slot'],'DOUBLE_COLD')
                r = retry(r)
        status(base,state='BATCH_DONE',slots=len(queue))
    except BaseException as exc:
        status(base,state='HOLD',request=r,error=repr(exc))
        raise


def check(slots):
    require(shutil.disk_usage(Path.home()).free>10*2**30,'DISK')
    subprocess.run(['sha256sum','--quiet','-c',FREEZE],cwd=ROOT,check=True)
    from scripts.e2.scene_start_audit import calibrate
    from scripts.e2.multistart_contract import resolve_scene_start
    for scene in {r['scene'] for r in slots}:
        calibrate(scene)
    for scene,start in {(r['scene'],r['start']) for r in slots}:
        resolve_scene_start(ROOT,scene,start)
    preflight(slots)


def admission(slots):
    registry = {x['run_id']:x for x in read(DEFAULT_REGISTRY)['reservations']}
    all_slots = plan()
    allowed = {str(x['run_id']) for s in all_slots for x in (s,retry(s))}
    require(all(p.name in allowed for p in RUNS.iterdir()),'UNEXPECTED_RUN')
    for s in all_slots:
        for r in (s,retry(s)):
            folder = RUNS/str(r['run_id'])
            entry = registry.get(r['run_id'])
            require((entry is None and not folder.exists()) or
                    (entry is not None and entry==read(folder/'reservation.json') and
                     entry['episode_id']==r['episode_id'] and entry['output']==str(folder)),'REGISTRY')
    _,queue = inspect(RUNS,all_slots)
    return [r for r in queue if r['slot'] in {s['slot'] for s in slots}]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode',choices=['plan','dry-run','check','run','status','summary','reconcile'])
    parser.add_argument('--scene',choices=['bookstore','corridor'])
    parser.add_argument('--block')
    parser.add_argument('--authorized',action='store_true')
    args = parser.parse_args()
    if args.mode=='reconcile':
        require(args.authorized and args.block=='B0-N1' and args.scene is None,'RECONCILE_SCOPE')
        held=read(BASE/'status.json')
        if held.get('error')=="ValueError('CLEANUP')":
            r=plan(block=args.block)[3]
            folder=RUNS/str(r['run_id'])
            with (BASE/'batch.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                require(held==read(BASE/'status.json') and held['state']=='HOLD'
                        and held['request']==r and r['run_id']==650004
                        and not (RUNS/str(retry(r)['run_id'])).exists(),'RECONCILE_STATE')
                entry=read(folder/'reservation.json')
                require(entry['episode_id']==r['episode_id'] and entry['run_id']==r['run_id']
                        and entry['output']==str(folder) and entry in read(DEFAULT_REGISTRY)['reservations'],
                        'RECONCILE_ID')
                result=cold(folder,r)
                require(result.get('controlled_term') and not result['starts'],'RECONCILE_RESULT')
                result.update(sha256=digest(folder),wall_s=None,finished=time.time(),
                              reconciliation='V6.50b',original_hold=held)
                write(folder/'receipt.json',result)
                status(BASE,state='RECONCILED',request=r)
            print(json.dumps(result))
            return
        r=plan(block='B0-N1')[0]
        folder=RUNS/str(r['run_id'])
        require(read(BASE/'status.json')['state']=='HOLD' and
                read(BASE/'status.json')['error']=="ValueError('MAP_IDENTITY')" and
                not (folder/'receipt.json').exists(),'RECONCILE_STATE')
        with (BASE/'batch.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            require(read(folder/'reservation.json')['episode_id']==r['episode_id'],'RECONCILE_ID')
            result=evaluate(folder,r)
            require(result['state']=='RECORDED' and result['reason']=='EMPTY_VALID' and
                    result['endpoint']=='PASS' and result['first_return'],'RECONCILE_RESULT')
            result.update(sha256=digest(folder),wall_s=None,finished=time.time(),
                          reconciliation='V6.50a original request bytes preserved')
            write(folder/'receipt.json',result)
            status(BASE,state='RECONCILED',request=r)
        print(json.dumps(result))
        return
    slots = plan(args.scene,args.block)
    if args.mode in ('plan','dry-run'):
        for r in slots:
            validate_request(r)
            validate_request(retry(r))
        print(json.dumps(dict(count=len(slots),slots=slots)))
        return
    if args.mode in ('status','summary'):
        if (BASE/'status.json').exists():
            print((BASE/"status.json").read_text(),file=sys.stderr)
        if args.mode=='status':
            receipts = [read(p) for r in slots for x in (r,retry(r))
                        if (p:=RUNS/str(x['run_id'])/'receipt.json').exists()]
            print(json.dumps(dict(total=len(slots),counts=Counter(v['state'] for v in receipts),
                                  endpoints=Counter(v.get('endpoint') for v in receipts))))
            return
        done,queue = inspect(RUNS,slots,True)
        print(json.dumps(dict(total=len(slots),recorded=len(done),remaining=len(queue),
            endpoints=Counter(x['endpoint'] for x in done),reasons=Counter(x['reason'] for x in done),
            blacklisted=sum(x['blacklisted'] for x in done),
            records=done)))
        if queue:
            raise ValueError("NOT_COMPLETE")
        return
    if args.mode=='run':
        require(args.authorized and (args.scene or args.block),'EXPLICIT_AUTHORIZATION_AND_SCOPE')
    RUNS.mkdir(parents=True,exist_ok=True)
    with (BASE/'batch.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if (BASE/'status.json').exists():
            require(read(BASE/'status.json')['state']!='HOLD','HUMAN_REVIEW_REQUIRED')
        queue = admission(slots)
        check(slots)
        print('PREFLIGHT_PASS',len(queue),flush=True)
        if args.mode=='run':
            schedule(RUNS,queue)


if __name__=='__main__':
    main()
