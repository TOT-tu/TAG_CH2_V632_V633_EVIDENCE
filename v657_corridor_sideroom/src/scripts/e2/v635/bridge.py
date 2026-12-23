"""Independent shutdown audit. Preserve actual crash even with conditional continuation."""
import gzip,hashlib,json,re,sys
from pathlib import Path
if not __debug__: raise RuntimeError('enable assertions')
p=Path(sys.argv[1])
e=p/'episode'
def j(f):return json.loads(f.read_bytes())
def sha(data):return hashlib.sha256(data).hexdigest()
t=[json.loads(x) for x in (e/'process_cleanup_trace.jsonl').read_text().splitlines()]
b=[x for x in t if x['identity_file']=='benchmark_process_identity.json']
sig,=[x for x in b if x['event']=='BRIDGE_SIGINT']
end,=[x for x in b if x['event']=='BRIDGE_EXITED']
group=next(x for x in b if x['event']=='AFTER')
pid=sig['target']
assert pid==end['target'] and group['action']=='SIGINT' and group['result']=='SENT'
assert sig['sent_ns']<=sig['monotonic_ns']<=end['monotonic_ns']<group['monotonic_ns']
assert any(m['pid']==pid and m['start_ticks']==sig['start_ticks'] for m in b[0]['members'])
assert not any(m['pid']==pid and m['state']!='Z' for m in end['members'])
assert not any(x['event'] in ('FAILED','MEMBERS_REMAIN') for x in t)
for role in set(x['identity_file'] for x in t):
 last=[x for x in t if x['identity_file']==role][-1]
 assert last['event'] in ('EMPTY','DRAINED') and not any(m['state']!='Z' for m in last['members'])
 if role in ('metrics_collector_identity.json','nav_stall_observer_identity.json','tag_ch2_process_identity.json','explorer_process_identity.json'):
  assert last['monotonic_ns']<sig['sent_ns']
obs=j(e/'nav_diagnostic/observer_shutdown.json')
assert obs['flush_complete'] and not obs['truncated'] and obs['closed_monotonic_ns']<sig['sent_ns']
m=e/'metrics'
status=j(m/'collector_status.json')
assert status['samples']>0 and status['shutdown_observed'] and status['status']=='PASS'
maps=m/'full_map_artifacts'
files=[m/'episode_timeseries.csv',m/'collector_status.json',m/'episode_interval_metrics.json',maps/'artifact_manifest.json',e/'nav_diagnostic/observer_shutdown.json']
if j(e/'episode_request.json')['algorithm_id']!='ORIGINAL_MRTSP':
 files.append(e/'oracle_cleanup_status.json')
 assert j(files[-1])['status']=='ORACLE_IDLE_CONFIRMED'
assert (maps/'cleanup_final.json').is_file()
for f in sorted(maps.glob('*.int8.gz')):
 meta=f.with_suffix('').with_suffix('.json')
 row=j(meta)
 data=f.read_bytes()
 assert row['run_id']==j(e/'episode_request.json')['episode_id']
 assert sha(data)==row['compressed_sha256'] and sha(gzip.decompress(data))==row['data_sha256']
 assert row['capture_monotonic_ns']<sig['sent_ns']
 files.extend([f,meta])
assert len(list(maps.glob('*.int8.gz')))>0
stamp=Path(p.name+'.flush.json')
if '--capture' in sys.argv:
 assert not stamp.exists()
 stamp.write_text(json.dumps({str(f):[f.stat().st_mtime_ns,sha(f.read_bytes())] for f in files},indent=2)+'\n')
saved=j(stamp)
for f in files:
 ns,digest=saved[str(f)]
 assert ns<sig['wall_ns'] and digest==sha(f.read_bytes()),f
log=(e/'benchmark.log').read_text(errors='replace').splitlines()
start,=[l for l in log if 'parameter_bridge-' in l and f'process started with pid [{pid}]' in l]
s,=[i for i,l in enumerate(log) if 'parameter_bridge-' in l and 'signal_handler(' in l]
z,=[i for i,l in enumerate(log) if 'parameter_bridge-' in l and 'process has ' in l and f'pid {pid}' in l]
gz,=[int(re.search(r'pid \[(\d+)\]',l)[1]) for l in log if '[gazebo-' in l and 'process started with pid' in l]
assert any(m['pid']==gz and m['state']!='Z' for m in end['members'])
assert s<z and any(f'finished cleanly [pid {gz}]' in l for l in log)
from shutdown import audit
assert 'finished cleanly' in log[z] or 'process has died' in log[z]
assert set(saved)==set(map(str,files))
assert all(f.stat().st_mtime_ns==saved[str(f)][0] for f in files)
assert {x['name'] for x in j(maps/'artifact_manifest.json')['files']}=={f.name[:-8] for f in maps.glob('*.int8.gz')}
from outcome import navigation_diagnostics
log=navigation_diagnostics(log,(e/'frontier_explorer.log').read_text())
progress=sum(line.startswith("NAV_NO_PROGRESS ") for line in log)
result=audit(log,z,t,end,sig['wall_ns'],int(sys.argv[sys.argv.index('--recovered')+1]) if '--recovered' in sys.argv else 0)
print(p.name,result,'controller_no_progress',progress,'pid',pid,'signal/end lines',s+1,z+1,'wait_ms',round((end['monotonic_ns']-sig['sent_ns'])/1e6,2),'files',len(files),'min_margin_ms',round((sig['wall_ns']-max(x[0] for x in saved.values()))/1e6,2))
