import os,time,json,sys,pathlib
from rclpy.utilities import get_rmw_implementation_identifier
root=pathlib.Path('/evidence_parent')/sys.argv[1]/'episode'
print(json.dumps(dict(actual=get_rmw_implementation_identifier(),configured=os.getenv('RMW_IMPLEMENTATION'),uid=os.getuid())),flush=True)
seen=set()
def sample():
 stats={}
 for k in ('cpu.stat','memory.current'):
  f=pathlib.Path('/sys/fs/cgroup')/k
  if f.exists(): stats[k]=f.read_text().splitlines()[:1]
 stats['shm']=[p.name for p in pathlib.Path('/dev/shm').glob('*fastrtps*')]
 stats['time']=time.monotonic_ns()
 stats['rmw']={}
 for p in pathlib.Path('/proc').glob('[0-9]*'):
  try:
   maps=(p/'maps').read_bytes()
   if b'librmw_fastrtps_cpp.so' in maps:
    stats['rmw'][p.name]=[(p/'comm').read_text().strip(),b'FASTRTPS_DEFAULT_PROFILES_FILE=/workspace/tag_ch2_ws/scripts/e2/config/fastdds_udp.xml\0' in (p/'environ').read_bytes()]
  except OSError:pass
 print(json.dumps(stats),file=sys.stderr,flush=True)
for _ in range(1200):
 if _ % 15 == 0:sample()
 for file in root.glob('*_identity.json'):
  if file.name in seen: continue
  try:
   item=json.loads(file.read_text())
   if item.get('termination_scope')!='process_group':continue
   pid=item['pid']
   p=pathlib.Path('/proc')/str(pid)
   st=(p/'stat').read_bytes().rsplit(b') ',1)[1].split()
   print(json.dumps(dict(file=file.name,pid=pid,ppid=int(st[1]),pgid=int(st[2]),sid=int(st[3]),start_ticks=int(st[19]),exe=os.readlink(p/'exe'))),flush=True)
   seen.add(file.name)
  except (ValueError,FileNotFoundError,ProcessLookupError): pass
 if (root/'prestart_start_gate_audit.json').exists() or (root/'process_cleanup_summary.txt').exists():break
 time.sleep(.2)
sample()
