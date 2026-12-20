"""Separate post-shutdown diagnostics. Never grants a normal exit."""
import hashlib,gzip,json,re,sys
from pathlib import Path
if not __debug__:raise RuntimeError("assertions disabled")
p=Path("runs")/sys.argv[1]
e=p/"episode"
def read(f):return json.loads(f.read_bytes())
def inner(s):return read(e/(s+'.json'))
t=inner('runtime_stop_timeline')['events']
idle,=[x for x in t if x['kind']=='IDLE_CONFIRMED']
assert idle['confirmed'] and idle['state']['state']=='idle'
trace=[json.loads(l) for l in (e/'process_cleanup_trace.jsonl').read_text().splitlines()]
b=[x for x in trace if x['identity_file']=='benchmark_process_identity.json']
assert b[0]['action']=='SIGINT' and b[0]['monotonic_ns']>idle['monotonic_ns']
sent=next(x for x in b if x['event']=='AFTER' and x['action']=='SIGINT')
assert sent['result']=='SENT' and b[-1]['event'] in ('EMPTY','DRAINED')
assert not [x for x in b[-1]['members'] if x['state']!='Z']
print("idle to SIGINT BEFORE ms", round((b[0]['monotonic_ns']-idle['monotonic_ns'])/1e6,3))
lines=(e/'benchmark.log').read_text().splitlines()
assert not any('rviz2-' in l for l in lines)
assert any('gazebo-' in l for l in lines) and any('Managed nodes are active' in l for l in lines)
procs=Path(p.name[:3]+'.processes').read_text().splitlines()
assert len(procs)>2 and not any(l.split()[-1]=='rviz2' for l in procs)
bad=[]
for n,line in enumerate(lines,1):
 if 'process has died' not in line: continue
 match=re.search(r'\[([^\]]+)\]: process has died \[pid (\d+), exit code (-?\d+)',line)
 tag,pid,code=match.groups()
 start,=[i for i,l in enumerate(lines,1) if f'[{tag}]: process started with pid [{pid}]' in l]
 signals=[i for i,l in enumerate(lines,1) if f'[{tag}]' in l and 'signal_handler(' in l]
 assert signals and start<signals[0]<n
 def ticks(row):
  m,=[m for m in row['members'] if m['pid']==int(pid) and m['state']!='Z']
  return m['start_ticks']
 assert ticks(b[0])==ticks(sent)
 print('FAIL exit',tag,pid,code,'start, own signal, death',start,signals[0],n)
 bad.append(tag)
for name in ['exploration_end','return_succeeded','cleanup_final']:
 path=e/'metrics/full_map_artifacts'/name
 meta=read(path.with_suffix('.json'))
 data=path.with_suffix('.int8.gz').read_bytes()
 assert hashlib.sha256(data).hexdigest()==meta['compressed_sha256']
 raw=gzip.decompress(data)
 assert len(raw)==meta['width']*meta['height'] and hashlib.sha256(raw).hexdigest()==meta['data_sha256']
 print(name,len(raw),'hashes OK')
assert not p.with_suffix('.blocked').exists()
c,=read(p.with_suffix('.container_state.json'))
assert c['State']['ExitCode']==0 and c['Id'] in p.with_suffix('.after_remove.log').read_text()
assert 'absent_verified=true' in p.with_suffix('.cleanup.txt').read_text()
print('abnormal exits',len(bad),'container removed')
