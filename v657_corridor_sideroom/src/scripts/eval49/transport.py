"""Verified single-container transport, independent of the scheduler."""
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
from contracts import D,IMAGE,validate_request,METHODS,limits,require,read

ROOT = D.parents[1]
sys.path.insert(0,str(ROOT))
from scripts.c4.check_and_reserve_run_identity import DEFAULT_REGISTRY as GLOBAL_REGISTRY

H = Path.home()
WORK = H/'TAG_CH2_V649'
RUNS = ROOT.parent/'runs'
LOCK = H/'TAG_CH2_V645'
SETUP = '''set -e
umask 022
source /opt/ros/jazzy/setup.bash
source /opt/benchmark_ws/install/setup.bash
source /validation/install/setup.bash
source /work/install/local_setup.bash
export PYTHONPATH=/src:/verified:$PYTHONPATH
export PYTHONDONTWRITEBYTECODE=1
'''
PROBE = '''id
ros2 pkg prefix bme_ros2_navigation
ros2 pkg prefix frontier_exploration_ros2
ros2 pkg prefix tag_ch2_ros_adapter
glxinfo -B
touch /episode/write_probe
chown 1000:1000 /episode/write_probe
python3 -c "import episode, adapters, nav2_wfd.wavefront_frontier"
test "$(ros2 pkg prefix frontier_exploration_ros2)" = /validation/install/frontier_exploration_ros2
test "$(ros2 pkg prefix explore_lite)" = /work/install/explore_lite
'''


def write_request(ep,r):
    (ep/'request.json').write_text(json.dumps(r))


def output(*args):
    return sp.check_output(args,text=True,timeout=60).strip()


def flags(r,folder):
    base = H/'TAG_CH2_V634A' if METHODS[r["method"]]["deployment"]=="original" else LOCK
    mounts = [(ROOT,'/src:ro'),(base/'deploy','/validation:ro'),
              (WORK/'buildroot/install','/work/install:ro'),(D.parent/'e1','/verified:ro'),
              ('/tmp/.X11-unix','/tmp/.X11-unix:rw'),(os.environ['XAUTHORITY'],'/tmp/c1_xauth:ro'),
              (folder,'/episode:rw')]
    env = ['DISPLAY=:0','XAUTHORITY=/tmp/c1_xauth','LIBGL_ALWAYS_SOFTWARE=0','QT_X11_NO_MITSHM=1',
           'NVIDIA_DRIVER_CAPABILITIES=all','ROS_DOMAIN_ID=223','ROS_LOCALHOST_ONLY=0',
           'FASTRTPS_DEFAULT_PROFILES_FILE=/src/scripts/e2/config/fastdds_udp.xml']
    return ['--pull=never','--network','bridge','--runtime','runc','--shm-size','1g',
            *[v for a,b in mounts for v in ('-v',f'{a}:{b}')],
            *[v for kv in env for v in ('-e',kv)],'-w','/src/scripts/eval49',IMAGE,'bash','-c']


def preflight(rows):
    require(os.getuid()==1000 and os.environ['DISPLAY']==':0','DESKTOP')
    require(output('docker','image','inspect','autonomous-exploration-benchmark:jazzy-harmonic',
                   '--format','{{.Id}}')==IMAGE,'IMAGE')
    require(not output('docker','ps','-q'),'BUSY')
    sp.run(['xdpyinfo'],stdout=sp.DEVNULL,check=True)
    sp.run(["sha256sum","--quiet","-c",D/"deployment.sha256"],cwd=H,check=True)
    for base in (LOCK,H/'TAG_CH2_V634A'):
        sp.run(['sha256sum','--quiet','-c','deployment.sha256','install.sha256'],cwd=base,check=True)
    sp.run(['sha256sum','--quiet','-c','external.sha256'],cwd=WORK,check=True)
    (RUNS.parent/"probe").mkdir(exist_ok=True)
    for method in {METHODS[r["method"]]["deployment"]=="original" for r in rows}:
        r = next(x for x in rows if (METHODS[x["method"]]["deployment"]=="original")==method)
        sp.run(['docker','run','--rm',*flags(r,RUNS.parent/"probe"),SETUP+PROBE],check=True)
        require(os.access(RUNS.parent/"probe/write_probe",os.W_OK),'EVIDENCE_WRITABLE')


def execute(r):
    validate_request(r)
    require(not output('docker','ps','-q') and shutil.disk_usage(WORK).free>10*2**30,'RESOURCE')
    n = str(r['run_id'])
    folder = RUNS/n
    folder.mkdir()
    ep = folder/'episode'
    ep.mkdir()
    entry = reserve(n,r['episode_id'],folder,DEFAULT_REGISTRY)
    (folder/'reservation.json').write_text(json.dumps(entry))
    write_request(ep,r)
    name = 'ch2-eval-'+n
    cid = output('docker','create','--name',name,*flags(r,ep),SETUP+'exec python3 -u episode.py')
    try:
        state = json.loads(output('docker','inspect',cid))[0]
        host=state['HostConfig']
        require(host['NetworkMode']=='bridge' and host['Runtime']=='runc' and host['ShmSize']==2**30 and
                not host['Privileged'] and not host['DeviceRequests'] and
                {m['Destination'] for m in state['Mounts'] if m['RW']}=={'/tmp/.X11-unix','/episode'},'HOST')
        (folder/'host.json').write_text(json.dumps(dict(host=host,mounts=state['Mounts'],config=state['Config'])))
        require(state['Image']==IMAGE and state['State']['Status']=='created','CONTAINER')
        (folder/'container.json').write_text(json.dumps(dict(id=cid,image=state['Image'],name=name)))
        with (folder/'container.log').open('xb') as log:
            sp.run(['docker','start','-a',cid],stdout=log,stderr=sp.STDOUT,timeout=limits(r)["wall_s"]+700,check=True)
        require(output('docker','inspect','-f','{{.State.ExitCode}}',cid)=='0','EXIT')
    finally:
        status = output('docker','inspect','-f','{{.State.Status}}',cid)
        if status=='running':
            sp.run(["docker","stop","-t","45",cid],check=True,timeout=65)
        sp.run(["docker","rm",cid],check=True,timeout=60)
        require(not output('docker','ps','-aq','--no-trunc','--filter','id='+cid),'REMOVE')
        (folder/'removed.json').write_text(json.dumps(dict(id=cid,status=status)))

DEFAULT_REGISTRY=RUNS.parent/'registry.json'
def reserve(n,ep,folder,registry):
    require(n==ep and n.startswith('CH2_V657_SR_') and folder==RUNS/n,'SCOPE')
    data=read(registry)
    require(not any(x.get('episode_id')==ep or str(x['run_id']) in (n,n[-6:]) for x in data['reservations']+read(GLOBAL_REGISTRY)['reservations']),'DUPLICATE')
    entry=dict(run_id=n,episode_id=ep,output=str(folder),status='RESERVED')
    data['reservations'].append(entry)
    tmp=registry.with_suffix('.tmp')
    tmp.write_text(json.dumps(data))
    tmp.rename(registry)
    return entry
