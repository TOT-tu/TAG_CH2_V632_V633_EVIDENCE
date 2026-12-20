from pathlib import Path
import json, sys, subprocess
assert __debug__
name=sys.argv[1]
p=Path('runs')/name
e=p/'episode'
def lines(file):
    return [json.loads(s) for s in (e/file).read_text().splitlines()]
trace=lines('process_cleanup_trace.jsonl')
assert trace and all(a['monotonic_ns']<=b['monotonic_ns'] for a,b in zip(trace,trace[1:]))
assert not any(t['event'] in ('FAILED','MEMBERS_REMAIN') for t in trace)
groups={t['identity_file'] for t in trace}
assert {l.name for l in e.glob('*_identity.json') if json.loads(l.read_text()).get('termination_scope')=='process_group'} <= groups
for file in sorted(groups):
    rows=[t for t in trace if t['identity_file']==file]
    assert all(t['identity']==json.loads((e/file).read_text()) for t in rows)
    print(name,file,[(t['event'],t.get('action'),t.get('result')) for t in rows])
    assert rows[-1]['event'] in ('EMPTY','DRAINED')
    assert not any(m['state']!='Z' for m in rows[-1]['members'])
    if file=='control_session_identity.json':
        assert [(r['action'],r['result']) for r in rows if r['event']=='AFTER']==[('QUIT','ACK')]
assert 'Traceback' not in (e/'control_session.log').read_text()
assert 'start_request_state=SENT_CONFIRMED' in (e/'process_cleanup_summary.txt').read_text()
assert 'application_stop=CONFIRMED' in (e/'process_cleanup_summary.txt').read_text()
assert not (e/'nav2_startup_failure.json').exists()
events=lines('runner_exit_diagnostics.jsonl')
print(name,events[-1]['lifecycle_state_source'],events[-1]['lifecycle_gate_result'])
assert events[-1]['lifecycle_state_source']=='PERSISTENT_GET_STATE' and events[-1]['lifecycle_gate_result']=='PASS'
assert not subprocess.check_output(['docker','ps','-q'])
