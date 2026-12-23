"""Classify only after removal. Any inconsistent evidence raises and stops scheduling."""
import hashlib
from shutdown import term_warning
from contracts import read,require,limits,CONFIG,METHODS


def verify_map_identity(e,r,env,identity):
    original = (e/'request.json').read_bytes()
    copied = (e/'episode_request.json').read_bytes()
    legacy = (r['run_id']==650001 and
              hashlib.sha256(original).hexdigest()=='8ecb8bba3cab06744f137bc07e4f2c7e65440723e5a738ed4e4dc43a31805218' and
              hashlib.sha256(copied).hexdigest()=='e043bd778d6cdc4ff4fed826cbebc7c2908c37a96a031a1468477dd24a2b6fb8')
    require(original==copied or legacy,'MAP_IDENTITY')
    source = e/'episode_request.json'
    require(read(source)==r and not identity["errors"] and identity["source_identity"]==dict(
            algorithm_runtime_sha=env["algorithm"],explorer_runtime_sha=env["explorer"],
            episode_request_sha256=hashlib.sha256(source.read_bytes()).hexdigest()),"MAP_IDENTITY")


def controlled_cold_term(e,log,closed,groups):
    if (closed != dict(failed=['benchmark'],roles=['benchmark']) or len(groups)!=1
            or groups[0]['code']!=-15 or groups[0]['empty'] is not True):
        return False
    # Only the benchmark exists when lifecycle admission fails.
    kinds=[x['kind'] for x in log]
    if (kinds[:4]!=['ENV','COLD_BOOT','LAUNCH','EXCEPTION'] or log[-1]!=groups[0]
            or any(k in kinds for k in ('START_ATTEMPT','SUBMIT','READY_STACK','CLEANUP_ERROR'))
            or 'persistent_lifecycle_gate.py' not in log[3]['message']):
        return False
    ident=read(e/'benchmark.identity.json')
    def leader(event):
        return next((m for m in event['members'] if
                     all(m[k]==ident[k] for k in ('pid','pgid','sid','start_ticks'))),None)
    term=[x for x in log if x.get('role')=='benchmark' and x.get('action')=='SIGTERM'
          and x['kind'] in ('BEFORE','AFTER')]
    if [x['kind'] for x in term]!=['BEFORE','AFTER']:
        return False
    before,after=term
    if (after.get('result')!='SENT' or leader(before) is None or leader(before)['state']=='Z'
            or not log[3]['monotonic_ns']<before['monotonic_ns']<after['monotonic_ns']):
        return False
    tail=log[log.index(after)+1:-1]
    if not tail or tail[0].get('action')!='SIGTERM':
        return False
    if any(x.get('role')!='benchmark' for x in tail):
        return False
    times=[x['monotonic_ns'] for x in [after,*tail,groups[0]]]
    if any(a>=b for a,b in zip(times,times[1:])):
        return False
    # An empty snapshot also proves exit when the leader has already disappeared.
    for snapshot in (after,tail[0]):
        if any(m['pid']==ident['pid'] for m in snapshot['members']) and leader(snapshot) is None:
            return False
    if tail[0]['kind']=='EMPTY':
        return len(tail)==1 and all(m['state']=='Z' for m in tail[0]['members'])
    if ([x['kind'] for x in tail]!=['GRACE_EXPIRED','BEFORE','LEADER_GONE','PIDFD_SENT','DRAINED']
            or any(x.get('action')!='SIGKILL' for x in tail[1:])
            or any(m['state']!='Z' for m in tail[-1]['members'])):
        return False
    pins=[x for x in log[:log.index(before)] if x['kind']=='PINNED' and x['role']=='benchmark']
    if len(pins)!=1:
        return False
    pinned={m['pid']:m['start_ticks'] for m in pins[0]['members'] if m['pid'] in pins[0]['pids']}
    # PIDFD pins cover children only. The launch leader has its own captured identity.
    pinned[ident['pid']]=ident['start_ticks']
    for snapshot in tail[:3]:
        if any(m['pid']==ident['pid'] and m['state']!='Z' for m in snapshot['members']):
            return False
        if any(m['pgid']!=ident['pgid'] or m['sid']!=ident['sid']
               or pinned.get(m['pid'])!=m['start_ticks'] for m in snapshot['members']):
            return False
    children={m['pid'] for m in tail[2]['members'] if m['pid']!=ident['pid']}
    return set(tail[3]['pids'])<=children


def cleanup(folder,r,*,cold_boot=False):
    from audit import rows
    e = folder/'episode'
    removed = read(folder/'removed.json')
    require(removed['status']=='exited' and removed['id']==read(folder/'container.json')['id'],'REMOVE')
    require(read(e/'request.json')==r,'REQUEST')
    log = rows(e/'timeline.jsonl')
    groups = [v for v in log if v['kind']=='REAP']
    closed = read(e/'cleanup.json')
    normal = not closed['failed'] and all(g['empty'] and g['code'] in (0,-2,130) for g in groups)
    require(groups and (normal or (not cold_boot and term_warning(e,log,closed))
                        or (cold_boot and controlled_cold_term(e,log,closed,groups)))
            and sorted(g['role'] for g in groups)==sorted(closed['roles'])==
            sorted(v['role'] for v in log if v['kind']=='LAUNCH'),'CLEANUP')
    return log


def cold(folder,r):
    e = folder/'episode'
    log = cleanup(folder,r,cold_boot=True)
    kinds = [x['kind'] for x in log]
    require('START_ATTEMPT' not in kinds and not (e/'prestart_start_gate_audit.json').exists()
            and not (e/'actions.json').exists() and not (e/'result.json').exists(),'START_UNCERTAIN')
    error, = [x for x in log if x['kind']=='EXCEPTION']
    roles = set(read(e/'cleanup.json')['roles'])
    require('benchmark' in roles and (('COLD_BOOT' in kinds and 'READY_STACK' not in kinds and
            roles=={'benchmark'} and error['error'] in ('CalledProcessError','TimeoutExpired','TimeoutError'))
            or ('COLD_BOOT' in kinds and error['error']=='ValueError'
                and error['message']=='MULTIPLE_RPC_FAILURES' and 'SUBMIT' not in kinds)
            or error['message'].startswith(('PARAMETER_READ_TIMEOUT:', 'WAIT_TIMEOUT_discovered',
                                           'WAIT_TIMEOUT_refreshed','NON_READ_RPC_ERROR'))),'NOT_COLD')
    nav = e/'nav_diagnostic'
    for f in [nav/'navigate_status.jsonl',nav/'navigate_feedback.jsonl',e/'metrics/episode_boundary_events.jsonl']:
        require(not f.exists() or not f.read_bytes().strip(),'ACTION_UNCERTAIN')
    require('Begin navigating' not in (e/'benchmark.log').read_text(errors='replace') and
            not (e/'control.json').exists() and not list(e.glob('decision_*.json')),'ACTION_UNCERTAIN')
    if roles!={'benchmark'}:
        obs = read(nav/'observer_status.json')
        require(obs['status']=='PASS' and obs['flush_complete'] and not obs['truncated'] and
                not obs['costmap_truncated'] and not obs['dropped_count'] and
                obs['record_counts'].get('odom_pose.jsonl',0)>0 and
                not obs['record_counts'].get('navigate_status.jsonl') and
                (e/'metrics/episode_boundary_events.jsonl').exists(),
                'OBSERVER')
        if 'me' in roles:
            require('ME_SUBMIT' not in (e/'me.log').read_text(),'ACTION_UNCERTAIN')
    result=dict(request=r,state='COLD',starts=0,error=error)
    if read(e/'cleanup.json')['failed']:
        result.update(benchmark_exit=-15,controlled_term=True,
                      killed_children=[pid for x in log if x['kind']=='PIDFD_SENT'
                                       and x['action']=='SIGKILL' for pid in x['pids']])
    return result


def endpoint(reg,pct,returned):
    if not returned:
        return 'FAIL'
    if reg!='PASS':
        return 'NOT_VERIFIED'
    return 'PASS' if pct>=CONFIG['roi_min_percent'] else 'FAIL'


LIMIT='NAV_SUBMISSION_LIMIT'


def budget_details(e,r,log,actions):
    from external import me_evidence
    from itertools import groupby
    cap=limits(r)['nav_limit']
    actual=len(actions)
    require(cap<=actual<=cap+int(r['method']=='ME'),'BUDGET_COUNT')
    result=dict(nav_limit=cap,actual_submissions=actual,overshoot=actual-cap)
    if r['method']=='ME':
        text=(e/'me.log').read_text()
        accepted,finished,_=me_evidence(text)
        coords=[line.split('ME_SUBMIT ',1)[1].strip() for line in text.splitlines() if 'ME_SUBMIT ' in line]
        returns=sum(x['kind']=='SUBMIT' for x in log)
        require(len(coords)==len(accepted) and len(coords)+returns==actual
                and set(accepted)<=set(actions) and set(finished)<=set(accepted)
                and 'ME_CANCEL_ACK 0' in text,'ME_BINDING')
        require(all(actions[u]==finished.get(u,5) for u in accepted),'ME_TERMINAL')
        result['repeated_coordinate_count']=max((len(list(g)) for _,g in groupby(coords)),default=0)
    elif r['method']=='WFD':
        require(sum(x['kind']=='SUBMIT' for x in log)==actual,'WFD_COUNT')
    return result


def original_limit(e,r,log):
    # Immutable pre-fix exception: no END/result/actions were emitted. Do not invent them.
    if r['run_id']!=650026:
        return False
    require(r['method']=='ME' and not (e/'result.json').exists() and not (e/'actions.json').exists()
            and hashlib.sha256((e/'timeline.jsonl').read_bytes()).hexdigest()=='799a2bd65c27829b07484df52eaea602429ea25e90b1b72375df49962e3b3493'
            and hashlib.sha256((e/'me.log').read_bytes()).hexdigest()=='3adccedf6676af06aca2e87baeb6ed950ccc467a304f938e57476a0a985c596f'
            and [x['message'] for x in log if x['kind']=='EXCEPTION']==['ME_PROTOCOL'],'ORIGINAL_LIMIT')
    return True


def evaluate(folder,r):
    from audit import audit,rows,terminals
    from shutdown import exits
    from pilot_roi import coverage
    from scripts.e2.v635_calibrate import grade
    e = folder/'episode'
    log = cleanup(folder,r)
    ep = r['episode_id']
    historical=original_limit(e,r,log)
    if historical:
        why=LIMIT
        start,stop=[x for x in log if x['kind'] in ('START_ATTEMPT','STOP_CONFIRMED')]
        require(start['kind']=='START_ATTEMPT' and start['monotonic_ns']<stop['monotonic_ns'],'START_STOP')
    else:
        result = read(e/'result.json')
        ep = r['episode_id']
        why = result['reason']
        require(result['episode_id']==ep and why in ('EMPTY_VALID','ALL_BLACKLISTED','WALL_TIMEOUT','RETURN_FAILED',LIMIT),'RESULT')
        start,end,stop = [x for x in log if x['kind'] in ('START_ATTEMPT','END','STOP_CONFIRMED')]
        require([start['kind'],end['kind'],stop['kind']]==['START_ATTEMPT','END','STOP_CONFIRMED'] and
                end['reason']==why and start['monotonic_ns']<=end['monotonic_ns']<=stop['monotonic_ns'],'START_STOP')
    seed = read(e/'gazebo_seed.json')
    cmd = ' '.join(seed['cmd']).split()
    require(seed['episode_id']==ep and cmd.count('--seed')==1 and cmd[cmd.index('--seed')+1]==str(r['seed']),'SEED')
    gate = read(e/'prestart_start_gate_audit.json')
    params = read(e/'prestart_parameter_readback.json')
    obs = read(e/'nav_diagnostic/observer_status.json')
    require(obs['episode_id']==ep and obs['output_complete'] and not obs['truncated']
            and not obs['costmap_truncated'] and not obs['dropped_count'],'OBSERVER')
    identity = read(e/"metrics/full_map_artifacts/artifact_manifest.json")
    env, = [x for x in log if x["kind"]=="ENV"]
    verify_map_identity(e,r,env,identity)
    require(gate['episode_id']==params['episode_id']==ep and params['status']=='PASS' and
            gate['readback_completed_monotonic_ns']<=gate['start_attempted_monotonic_ns']<=start['monotonic_ns'],'GATE')
    incomplete = why in ('WALL_TIMEOUT','RETURN_FAILED',LIMIT)
    warnings = exits(e,incomplete=incomplete,observer_only=historical)
    if r['method']=='ME':
        from external import me_evidence
        _,_,ends=me_evidence((e/'me.log').read_text())
        if len(ends)>1:
            warnings.append(dict(node='me',reason='DUPLICATE_ME_END',count=len(ends),end=ends[0]))
    extra={}
    if not incomplete:
        data = audit(e,r,warnings)
    else:
        require(obs['status']=='PASS' and obs['flush_complete'] and not obs['truncated'] and
                not obs['costmap_truncated'] and obs['dropped_count']==0,'OBSERVER')
        actions = terminals(e,ep,None if why==LIMIT else limits(r)['nav_limit'])
        if why==LIMIT:
            extra=budget_details(e,r,log,actions)
        if not historical:
            require(actions==read(e/'actions.json'),'TERMINALS')
        events = rows(e/'metrics/episode_boundary_events.jsonl')
        require([x['event'] for x in events] in (['EXPLORATION_STARTED'],
                ['EXPLORATION_STARTED','FRONTIER_EXHAUSTED'],['EXPLORATION_STARTED','ALL_BLACKLISTED'])
                and all(x['episode_id']==ep for x in events),'BOUNDARY')
        require(read(e/'metrics/collector_status.json')['status']=='PASS','COLLECTOR')
        if 'online' in METHODS[r['method']]:
            require(read(e/'oracle_cleanup_status.json')['status']=='ORACLE_IDLE_CONFIRMED','ORACLE')
        if why=='WALL_TIMEOUT':
            require(end['monotonic_ns']-gate['gate_completed_monotonic_ns']>=limits(r)['wall_s']*10**9,'EARLY_TIMEOUT')
        elif why=='RETURN_FAILED':
            results=[x for x in log if x['kind']=='RESULT']
            last=results[-3:]
            require(len(events)==2 and METHODS[r['method']]['adapter'] in ('me','wfd')
                    and len({x['uid'] for x in last})==3
                    and all(x['status'] in (5,6) and actions.get(x['uid'])==x['status']
                            for x in last),'RETURN_FAILED')
        data = dict(request=r,reason=why,actions=len(actions),starts=1)
    roi = coverage(e)
    frame = 'exploration_end' if 'exploration_end' in roi['frames'] else 'terminal_failure_last_valid'
    require(incomplete or frame=='exploration_end','END_MAP')
    v = roi['frames'][frame]
    original = v['registration']
    primary = grade(original,CONFIG['p95_m'])
    black = any(x['event']=='ALL_BLACKLISTED' for x in rows(e/'metrics/episode_boundary_events.jsonl'))
    attempts = None
    if METHODS[r['method']]['adapter']=='native':
        attempts = (e/'explorer.log').read_text().count('Return-to-start goal accepted')
    elif why!='WALL_TIMEOUT':
        attempts = sum(x['kind']=='SUBMIT' for x in log)-sum(
            x['kind']=='WFD_SELECTION' and x['state']=='DISPATCH' for x in log)
    if not incomplete:
        require(attempts and attempts>0,'RETURN_ATTEMPTS')
    return dict(data,**extra,state='RECORDED',warning=warnings,frame=frame,registration=primary,
                return_attempts=attempts,returned=not incomplete,
                first_return=not incomplete and attempts==1,
                task_wall_s=None if historical else (end['monotonic_ns']-start['monotonic_ns'])/1e9,
                wfd_selection_s=sum(x['elapsed_ns'] for x in log if x['kind']=='WFD_SELECTION')/1e9
                    if r['method']=='WFD' else None,
                sensitivity=original['status'],roi=v['percent'],blacklisted=black,
                algorithm_outcome='FAIL' if incomplete or black else 'COMPLETED',
                endpoint=endpoint(primary['status'],v['percent'],not incomplete))
