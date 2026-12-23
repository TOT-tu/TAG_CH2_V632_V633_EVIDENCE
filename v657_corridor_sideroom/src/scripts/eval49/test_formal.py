"""Real archived sensor/goal data, synthetic formal requests, no ROS launch."""
import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import batch
from contracts import read,plan,retry
from audit import rows,terminals
from outcome import endpoint

ARCH = Path.home()/'TAG_CH2_V649/runs'


def put(p,x):
    p.write_text(json.dumps(x))


def fixture(root,r,n):
    folder = root/str(r['run_id'])
    shutil.copytree(ARCH/str(n),folder,ignore=shutil.ignore_patterns('*.sock'))
    e = folder/'episode'
    old = read(e/'request.json')['episode_id']
    def bind(v):
        if isinstance(v,dict):
            return {k:bind(x) for k,x in v.items()}
        if isinstance(v,list):
            return [bind(x) for x in v]
        return r['episode_id'] if v==old else v
    for p in e.rglob('*.json'):
        put(p,bind(read(p)))
    for p in e.rglob('*.jsonl'):
        p.write_text(''.join(json.dumps(bind(x))+'\n' for x in rows(p)))

    import hashlib
    (e/"request.json").write_text(json.dumps(r,indent=2))
    (e/"episode_request.json").write_bytes((e/"request.json").read_bytes())
    env = rows(e/"timeline.jsonl")[0]
    for f in (e/"metrics/full_map_artifacts").glob("*.json"):
        m=read(f)
        if "source_identity" in m:
            m["source_identity"]=dict(algorithm_runtime_sha=env["algorithm"],explorer_runtime_sha=env["explorer"],episode_request_sha256=hashlib.sha256((e/"request.json").read_bytes()).hexdigest())
            put(f,m)
    seed=read(e/"gazebo_seed.json")
    seed["cmd"][1]=seed["cmd"][1].rsplit(" ",1)[0]+" "+str(r["seed"])
    put(e/"gazebo_seed.json",seed)
    t = rows(e/'timeline.jsonl')
    if n==649003:
        t.append(dict(kind='EXCEPTION',error='TimeoutError',message='PARAMETER_READ_TIMEOUT:/evaluation'))
    if n==649033:
        pos = next(i for i,x in enumerate(t) if x['kind']=='STOP_CONFIRMED')
        t.insert(pos,dict(kind='END',reason='WALL_TIMEOUT',monotonic_ns=t[pos]['monotonic_ns']))
        put(e/'result.json',dict(reason='WALL_TIMEOUT',episode_id=r['episode_id']))
        put(e/'actions.json',terminals(e,r['episode_id']))
    if n==649004:
        events = rows(e/'metrics/episode_boundary_events.jsonl')
        events[1]['event']='ALL_BLACKLISTED'
        (e/'metrics/episode_boundary_events.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in events))
        p = e/'metrics/episode_interval_metrics.json'
        put(p,dict(read(p),exploration_end_event='ALL_BLACKLISTED'))
    for x in t:
        if x['kind']=='BRIDGE_SIGINT':
            x['wall_ns']=max(p.stat().st_mtime_ns for p in e.rglob('*'))+10**9
    (e/'timeline.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in t))
    return e


class Formal(unittest.TestCase):
    def test_controlled_cold_reconcile(self):
        from outcome import cold, cleanup
        r=self.me
        folder=self.root/str(r['run_id'])
        shutil.copytree(batch.RUNS/folder.name,folder,ignore=shutil.ignore_patterns('receipt.json'))
        e=folder/'episode'
        with self.assertRaisesRegex(ValueError,'CLEANUP'):
            cleanup(folder,r)
        path=e/'timeline.jsonl'
        original=rows(path)
        for kind,fields in [('REAP',dict(empty=False)),('REAP',dict(code=-9)),
                            ('AFTER',dict(result='FAILED')),('BEFORE',dict(action='UNKNOWN'))]:
            changed=[dict(x,**fields) if x['kind']==kind and (kind=='REAP' or
                     x.get('action')=='SIGTERM') else x for x in original]
            path.write_text(''.join(json.dumps(x)+'\n' for x in changed))
            with self.assertRaisesRegex(ValueError,'CLEANUP'):
                cold(folder,r)
        path.write_text(''.join(json.dumps(x)+'\n' for x in original))
        for name,label in [('actions.json','START_UNCERTAIN'),('control.json','ACTION_UNCERTAIN')]:
            put(e/name,{})
            with self.assertRaisesRegex(ValueError,label):
                cold(folder,r)
            (e/name).unlink()
        entry=read(folder/'reservation.json')
        entry['output']=str(folder)
        put(folder/'reservation.json',entry)
        reg=self.root.parent/'registry.json'
        put(reg,dict(reservations=[entry]))
        batch.status(self.root.parent,state='HOLD',request=r,error="ValueError('CLEANUP')")
        with patch.multiple(batch,BASE=self.root.parent,RUNS=self.root,DEFAULT_REGISTRY=reg), \
             patch('sys.argv',['batch.py','reconcile','--block',r['block'],'--authorized']), \
             contextlib.redirect_stdout(io.StringIO()):
            batch.main()
            with self.assertRaises(ValueError):
                batch.main()
        receipt=read(folder/'receipt.json')
        self.assertEqual((receipt['state'],receipt['starts'],receipt['killed_children']),('COLD',0,[270]))
        self.assertEqual(batch.inspect(self.root,[r]),([],[retry(r)]))

    def test_original_map_identity_replay(self):
        from outcome import evaluate
        source=Path.home()/'TAG_CH2_V650/runs/650001'
        r=read(source/'episode/request.json')
        result=evaluate(source,r)
        self.assertEqual((result['endpoint'],result['reason'],result['first_return']),
                         ('PASS','EMPTY_VALID',True))
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'runs'
        self.root.mkdir()
        self.wfd,self.me=plan()[2:4]

    def simulate(self,queue,ids,damage=lambda e:None):
        def execute(r):
            n=next(it)
            e=fixture(self.root,r,n)
            damage(e)
            if n==649003:
                raise subprocess.CalledProcessError(1,['docker','start','-a','fixture'])
        it=iter(ids)
        with patch.object(batch,'execute',execute),patch('batch.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
            batch.schedule(self.root,queue)

    def test_retry_and_outcomes(self):
        queue=[self.wfd,self.me]
        self.simulate(queue,[649003,649033,649004])
        done,pending=batch.inspect(self.root,queue,True)
        self.assertEqual(pending,[])
        self.assertEqual(done[0]['request'],retry(self.wfd))
        self.assertEqual([v['reason'] for v in done],['WALL_TIMEOUT','ALL_BLACKLISTED'])
        self.assertEqual([v['algorithm_outcome'] for v in done],['FAIL','FAIL'])
        self.assertEqual([v['endpoint'] for v in done],['FAIL','PASS'])
        self.assertTrue(done[1]['blacklisted'])
        self.assertEqual(done[1]['sensitivity'],'NOT_VERIFIED')
        (self.root/str(self.me['run_id'])/'episode/me.log').write_text('corrupt')
        with self.assertRaisesRegex(ValueError,'EVIDENCE'):
            batch.inspect(self.root,queue)

    def test_double(self):
        with self.assertRaisesRegex(ValueError,'DOUBLE_COLD'):
            self.simulate([self.wfd,self.me],[649003,649003])
        self.assertEqual(read(self.root.parent/'status.json')['state'],'HOLD')
        self.assertEqual(len(list(self.root.iterdir())),2)

    def test_partial(self):
        (self.root/str(self.wfd['run_id'])).mkdir()
        with self.assertRaisesRegex(ValueError,'UNRESOLVED'):
            batch.inspect(self.root,[self.wfd])

    def test_no_retry_after_attempt(self):
        def damage(e):
            with (e/'timeline.jsonl').open('a') as f:
                print('{"kind":"START_ATTEMPT"}',file=f)
        with self.assertRaisesRegex(ValueError,'START_UNCERTAIN'):
            self.simulate([self.wfd],[649003],damage)

    def test_no_action(self):
        with self.assertRaisesRegex(ValueError,'ACTION_UNCERTAIN'):
            self.simulate([self.wfd],[649003],lambda e:(e/'nav_diagnostic/navigate_status.jsonl').write_text('{}'))

    def test_residual(self):
        with self.assertRaisesRegex(ValueError,'CLEANUP'):
            self.simulate([self.wfd],[649003],lambda e:put(e/'cleanup.json',dict(failed=['benchmark'])))

    def test_observer(self):
        def damage(e):
            p=e/'nav_diagnostic/observer_status.json'
            put(p,dict(read(p),truncated=True))
        with self.assertRaisesRegex(ValueError,'OBSERVER'):
            self.simulate([self.wfd,self.me],[649033],damage)
        self.assertEqual(len(list(self.root.iterdir())),1)

    def test_hang(self):
        with patch.object(batch,'execute',side_effect=subprocess.TimeoutExpired('docker',1300)):
            with self.assertRaises(subprocess.TimeoutExpired):
                batch.schedule(self.root,[self.wfd])
        self.assertEqual(read(self.root.parent/'status.json')['state'],'HOLD')

    def test_success(self):
        r=plan()[5]
        self.simulate([r],[649006])
        self.assertEqual(batch.inspect(self.root,[r])[0][0]['endpoint'],'PASS')
        self.assertEqual(endpoint('PASS',98.999,True),'FAIL')
        self.assertEqual(endpoint('NOT_VERIFIED',100,True),'NOT_VERIFIED')

    def test_loss(self):
        def damage(e):
            p=e/'nav_diagnostic/observer_status.json'
            put(p,dict(read(p),dropped_count=1))
        with self.assertRaisesRegex(ValueError,'OBSERVER'):
            self.simulate([self.wfd],[649033],damage)

    def test_recovery_success(self):
        r=plan()[5]
        self.simulate([r],[649003,649006])
        done,pending=batch.inspect(self.root,[r])
        self.assertEqual(done[0]['request']['recovery_of'],r['run_id'])
        self.assertEqual(pending,[])

    def test_early_timeout(self):
        def damage(e):
            t=rows(e/'timeline.jsonl')
            stamp=next(x['monotonic_ns'] for x in t if x['kind']=='START_ATTEMPT')
            next(x for x in t if x['kind']=='END')['monotonic_ns']=stamp+1
            (e/'timeline.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in t))
        with self.assertRaisesRegex(ValueError,'EARLY_TIMEOUT'):
            self.simulate([self.wfd],[649033],damage)

    def test_final_term_original_and_runtime(self):
        from unittest.mock import Mock
        from outcome import evaluate,cleanup
        import runtime
        folder=shutil.copytree(batch.RUNS/'650020',self.root/'650020',
                               ignore=shutil.ignore_patterns('receipt.json','result.json'))
        e=folder/'episode'
        r=read(e/'request.json')
        path=e/'timeline.jsonl'
        events=rows(path)
        put(e/'result.json',dict(episode_id=r['episode_id'],
                                 reason=next(x['reason'] for x in events if x['kind']=='END')))
        result=evaluate(folder,r)
        self.assertEqual((result['actions'],result['endpoint'],result['first_return']),(20,'PASS',True))
        self.assertIn(('benchmark',-15),[(x['node'],x['code']) for x in result['warning']])
        def emit(seq):
            path.write_text(''.join(json.dumps(x)+'\n' for x in seq))
        for role,fields in [('benchmark',dict(code=-9)),('benchmark',dict(empty=False)),
                            ('collector',dict(code=-15)),('me',dict(code=-15)),('observer',dict(code=-15))]:
            emit([dict(x,**fields) if x['kind']=='REAP' and x['role']==role else x for x in events])
            with self.assertRaisesRegex(ValueError,'CLEANUP'):
                cleanup(folder,r)
        for kind in ('STOP_CONFIRMED','GRACE_EXPIRED','FINAL_RPC'):
            emit([x for x in events if x['kind']!=kind])
            with self.assertRaisesRegex(ValueError,'CLEANUP'):
                cleanup(folder,r)
        # Replay the guard trace through the actual process owner and gate.
        stack=runtime.Processes()
        for role in read(e/'cleanup.json')['roles']:
            proc=Mock()
            proc.wait.return_value=-15 if role=='benchmark' else 0
            stack.groups[role]=(proc,role)
        def terminate(role,*args,**kwargs):
            if role=='benchmark':
                with path.open('a') as out:
                    for x in events:
                        if x.get('role')==role and x['kind'] not in ('REAP','LAUNCH'):
                            print(json.dumps(x),file=out)
            return True
        emit(events[:next(i for i,x in enumerate(events) if x['kind']=='FINAL_RPC')+1])
        for name in ('cleanup.json','closing.json'):
            (e/name).unlink()
        ticks=iter([x['monotonic_ns'] for x in events if x['kind']=='REAP'])
        with patch.object(runtime,'E',e),patch.object(runtime.guards,'bounded_terminate',terminate), \
             patch.object(runtime.time,'monotonic_ns',side_effect=ticks):
            stack.close()
        self.assertEqual(read(e/'cleanup.json')['failed'],[])
        self.assertEqual(evaluate(folder,r),result)

    def test_limit_original_and_resume(self):
        from outcome import evaluate
        r=plan(block='B0-N2')[1]
        f=shutil.copytree(batch.RUNS/'650026',self.root/'650026',ignore=shutil.ignore_patterns('receipt.json'))
        with patch.object(batch,'execute') as execute,patch('batch.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
            batch.schedule(self.root,[r])
            self.assertEqual(execute.call_count,1)
        done,q=batch.inspect(self.root,[r],True)
        x,=done
        self.assertEqual((q,x['reason'],x['endpoint'],x['algorithm_outcome'],x['returned']),
                         ([],'NAV_SUBMISSION_LIMIT','FAIL','FAIL',False))
        self.assertEqual((x['actual_submissions'],x['overshoot'],x['repeated_coordinate_count']),(101,1,85))
        self.assertEqual((x['frame'],x['roi'],x['registration']['status']),('terminal_failure_last_valid',100.,'PASS'))
        p=f/'episode/nav_diagnostic/observer_status.json'
        put(p,dict(read(p),truncated=True))
        with self.assertRaisesRegex(ValueError,'OBSERVER'):
            evaluate(f,r)
        shutil.copy2(batch.RUNS/'650026/episode/nav_diagnostic/observer_status.json',p)
        p=f/'episode/nav_diagnostic/navigate_status.jsonl'
        import os
        original=p.stat()
        p.write_text(''.join(line for line in p.read_text().splitlines(True) if 'CANCELED' not in line))
        os.utime(p,ns=(original.st_atime_ns,original.st_mtime_ns))  # keep fixture timing fixed
        with self.assertRaisesRegex(ValueError,'UNKNOWN_TERMINAL'):
            evaluate(f,r)

    def test_cap_and_protocol(self):
        from external import me_status
        from outcome import budget_details
        for method in ('O12','JDA','WFD','ME'):
            r=next(x for x in plan() if x['method']==method)
            e=self.root
            log=[dict(kind='SUBMIT')]*100 if method=='WFD' else []
            actions={str(i):4 for i in range(100)}
            text=''.join(f'ME_SUBMIT 1 2\nME_ACCEPT {i}\nME_TERMINAL {i} 4\n' for i in actions)+'ME_CANCEL_ACK 0\n'
            (e/'me.log').write_text(text)
            self.assertEqual(budget_details(e,r,log,actions)['overshoot'],0)
            with self.assertRaisesRegex(ValueError,'BUDGET_COUNT'):
                budget_details(e,r,log,dict(actions,a=4,b=4))
        self.assertIsNone(me_status(text,True,101))
        with self.assertRaisesRegex(ValueError,'NAV_SUBMISSION_LIMIT'):
            me_status(text,True,100)
        for bad in ('ME_ACCEPT 0','ME_END EMPTY_VALID\nME_END ALL_BLACKLISTED'):
            with self.assertRaisesRegex(ValueError,'ME_PROTOCOL'):
                me_status(text+bad,True,100)

    def test_identical_end_warn(self):
        def duplicate(e):
            with (e/'me.log').open('a') as f:
                f.write('\nME_END ALL_BLACKLISTED\n')
        self.simulate([self.me],[649004],duplicate)
        done,_=batch.inspect(self.root,[self.me],True)
        self.assertEqual(done[0]['warning'][-1]['reason'],'DUPLICATE_ME_END')

    def test_multiple_rpc_prestart(self):
        from outcome import cold
        from response import lifecycle
        e=fixture(self.root,self.wfd,649003)
        text=next(x for x in (ARCH/'649001/episode/benchmark.log').read_text().splitlines() if 'get_state (timeout)' in x)
        (e/'benchmark.log').write_text((text+'\n')*2)
        with self.assertRaisesRegex(ValueError,'MULTIPLE_RPC_FAILURES') as err:
            lifecycle(e)
        t=rows(e/'timeline.jsonl')
        # V649 fixture predates the two stack markers emitted by episode.main.
        t.insert(1,dict(kind='COLD_BOOT'))
        t[2:]=[v if v['kind']!='READINESS_RPC' else t[-1] for v in t[2:-1]]
        next(v for v in t if v['kind']=='EXCEPTION').update(error='ValueError',message=str(err.exception))
        path=e/'timeline.jsonl'
        path.write_text(''.join(json.dumps(x)+'\n' for x in t))
        self.assertEqual(cold(e.parent,self.wfd)['state'],'COLD')
        with path.open('a') as f:
            print(json.dumps(dict(kind='START_ATTEMPT')),file=f)
        with self.assertRaisesRegex(ValueError,'START_UNCERTAIN'):
            cold(e.parent,self.wfd)

    def test_observer_tail_limits(self):
        from audit import return_tail
        self.assertEqual(return_tail([0,10,20],1,15,20),0)
        self.assertEqual(return_tail([0,10,20],1,20,1000000020),1000000000)
        for stamps,a,b,c in [([0,10,20],1,15,1000000021),([0,10,9,20],1,15,21),
                             ([0,10,20],1,21,22),([2,10,20],1,15,21),([0,10,20],1,15,15)]:
            with self.assertRaisesRegex(ValueError,'TIME'):
                return_tail(stamps,a,b,c)

    def test_650008_tail(self):
        from outcome import evaluate
        from audit import trajectory
        f=batch.RUNS/'650008'
        r=read(f/'episode/request.json')
        result=evaluate(f,r)
        self.assertEqual((result['endpoint'],result['first_return'],result['actions']),('PASS',True,7))
        self.assertIn(dict(reason='OBSERVER_RETURN_TAIL',gap_ns=40000000),result['warning'])
        e=shutil.copytree(f/'episode',self.root/'episode')
        p=e/'metrics/episode_interval_metrics.json'
        data=read(p)
        data['associations'][-1]['source_sim_time_ns']+=1
        put(p,data)
        with self.assertRaisesRegex(ValueError,'RETURN_TIME_BINDING'):
            trajectory(e,r['episode_id'])

    def test_delayed_term_650029(self):
        from outcome import cold
        r=plan(block='C0-N2')[0]
        f=shutil.copytree(batch.RUNS/'650029',self.root/'650029',ignore=shutil.ignore_patterns('receipt.json'))
        receipt=cold(f,r)
        self.assertEqual((receipt['state'],receipt['starts'],receipt['killed_children']),('COLD',0,[270]))
        path=f/'episode/timeline.jsonl'
        original=path.read_bytes()
        for kind,key,value in [('GRACE_EXPIRED','state','R'),('AFTER','start_ticks',1),
                               ('GRACE_EXPIRED','pgid',1),('PIDFD_SENT','pids',[53])]:
            events=[json.loads(x) for x in original.splitlines()]
            event=next(x for x in events if x['kind']==kind and x.get('action')==('SIGKILL' if key=='pids' else 'SIGTERM'))
            target=event if key=='pids' else next(m for m in event['members'] if m['pid']==53)
            target[key]=value
            path.write_text(''.join(json.dumps(x)+'\n' for x in events))
            with self.assertRaisesRegex(ValueError,'CLEANUP'):
                cold(f,r)
        path.write_bytes(original)
        receipt.update(sha256=batch.digest(f))
        batch.write(f/'receipt.json',receipt)
        self.assertEqual(batch.inspect(self.root,[r]),([],[retry(r)]))
        self.assertEqual(retry(r)['run_id'],650129)
