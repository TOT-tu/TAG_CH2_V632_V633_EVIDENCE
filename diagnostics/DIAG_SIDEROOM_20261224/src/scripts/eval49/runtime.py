"""Per-episode process ownership, persistent readiness and artifact gates."""
import json
import subprocess as sp
import time
from pathlib import Path
from scripts.e1 import runtime_guards as guards
from shutdown import controlled_final_term
from contracts import D, read, require

E = Path('/episode')
E1, E2 = D.parent/'e1', D.parent/'e2'


def save(name,data):
    with (E/name).open('x') as f:
        json.dump(data,f,indent=2)


def trace(kind,**data):
    with (E/'timeline.jsonl').open('a') as f:
        print(json.dumps(dict(kind=kind,monotonic_ns=time.monotonic_ns(),**data)),file=f)


class Processes:
    def __init__(self):
        self.groups = {}

    def launch(self,key,*args):
        trace('LAUNCH',role=key,argv=list(map(str,args)))
        with (E/(key+'.log')).open('xb') as out:
            proc = sp.Popen(args,stdout=out,stderr=sp.STDOUT,start_new_session=True)
        self.groups[key] = (proc,guards.capture_group(proc.pid))
        save(key+'.identity.json',self.groups[key][1])
        return proc.pid

    def check(self):
        require(not (E/'early_gazebo_exit').exists(),'GAZEBO_EXIT')
        for k,(p,_) in self.groups.items():
            require(p.poll() is None,'EXIT_'+k)

    def close(self):
        failed = []
        for k,(p,identity) in reversed(self.groups.items()):
            try:
                if k=='benchmark':
                    save('closing.json',dict(wall_ns=time.time_ns()))
                ok = guards.bounded_terminate(identity,8.,owned_benchmark=k=='benchmark',
                    trace=lambda event,**data:trace(event,role=k,**data))
                code = p.wait(timeout=4)
                trace('REAP',role=k,code=code,empty=ok)
                if ok and k=='benchmark' and code==-15 and not failed:
                    events=[json.loads(line) for line in (E/'timeline.jsonl').read_text().splitlines()]
                    if controlled_final_term(E,events,list(self.groups)):
                        continue
                if not ok or code not in (0,-2,130):
                    failed.append(k)
            except Exception as exc:
                trace('CLEANUP_ERROR',role=k,error=str(exc))
                failed.append(k)
        save('cleanup.json',dict(failed=failed,roles=list(self.groups)))
        require(not failed,'CLEANUP_FAILED:'+str(failed))


def benchmark(stack,r,cfg):
    scene,ep = r['scene'],r['episode_id']
    pose = cfg['starts'][r['start']]
    world = f'/opt/benchmark_ws/simulation/worlds/{scene}/{scene}.world'
    require(guards.sha256_file(Path(world))==cfg['benchmark_world_sha256'],'WORLD')
    pid = str(stack.launch('benchmark','ros2','launch',D/'benchmark.launch.py',
        'world:='+scene,*[f"{key}:={pose['world_'+key+'_m']}" for key in 'xyz'],
        'yaw:='+str(pose['world_yaw_rad'])))
    summary = E/'persistent_lifecycle_gate_summary.json'
    sp.run(['python3',E1/'persistent_lifecycle_gate.py','--run-id',ep,
        '--output',E/'persistent_lifecycle_gate.jsonl','--summary',summary,
        '--benchmark-pid',pid,'--benchmark-pgid',pid,'--initial-deadline-s','180',
        '--final-deadline-s','30','--request-timeout-s','3'],timeout=222,check=True)
    sp.run(['python3',E1/'lifecycle_gate_result.py','validate',summary,'--run-id',ep,
        '--output',E/'validated.json'],check=True,timeout=6)
    sp.run(['python3','/verified/e1_runtime_readiness.py','--output',E/'environment_readiness.json',
        '--stable-output',E/'environment_readiness_stable.json','--timeout-s','180'],check=True,timeout=195)
    ev = read(E/'gazebo_seed.json')
    import shlex
    argv = shlex.split(' '.join(ev['cmd']))
    require(ev['episode_id']==ep and argv[2:10]==['sim',world,'-s','-r','-v','-v1','--seed',str(r['seed'])]
        and argv.count('--seed')==1 and Path(f"/proc/{ev['pid']}").exists(),'SEED')
    stack.check()


def collectors(stack,ep,sha):
    for key in ('metrics','nav_diagnostic'):
        (E/key).mkdir()
    stack.launch('collector','python3',E2/'collect_episode_metrics.py','--output',E/'metrics',
                 '--episode-id',ep,'--ready-file',E/'metrics/collector_ready.json')
    stack.launch('observer','python3',E2/'nav_stall_observer.py','--output',E/'nav_diagnostic',
                 '--run-id',ep,'--episode-id',ep,'--source-revision',sha,
                 '--config',E2/'nav_stall_observer_bookstore_velocity_v1.json')


def ready(stack,ep):
    for key,path,flags in [
        ('collector','metrics/collector_ready.json','event_subscription_ready sim_clock_ready episode_identity_ready map_ready numeric_tf_ready'),
        ('observer','nav_diagnostic/observer_ready.json','subscriptions_created clock_ready')]:
        if not (E/path).exists():
            return False
        data = read(E/path)
        pid = stack.groups[key][0].pid
        require(data['episode_id']==ep and data['pid']==pid and
            data['process_start_ticks']==guards.proc_start_ticks(pid),'STALE_'+key)
        if not all(data.get(f) is True for f in flags.split()+['ready','odometry_ready']):
            return False
        for name in ('clock','odom'):
            if not 0<=time.monotonic_ns()-data[f'last_valid_{name}_receive_monotonic_ns']<=5e9:
                return False
    return True


def pose_gate(r,cfg,sha):
    scene = r['scene']
    sp.run(['python3',E2/'read_gazebo_entity_pose.py','--scene',scene,'--starts',
        E2/'config'/f'{scene}_multistart_starts.json','--start',r['start'],'--start-alias',r['block'][:2],
        '--world','default' if scene=='bookstore' else 'corridor','--entity','mogi_bot',
        '--episode-id',r['episode_id'],'--algorithm-sha',sha,'--scene-sha',cfg['benchmark_world_sha256'],
        '--output',E/'gazebo_initial_entity_pose.json'],check=True,timeout=40)
