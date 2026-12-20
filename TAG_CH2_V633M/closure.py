"""Verify cleanup, launcher identity and receipts. Never issue ROS requests."""
from pathlib import Path
import json,sys,re
from collections import Counter
assert __debug__
p=Path(sys.argv[1])
def load(file):
    return json.loads(file.read_bytes())
e=p/'episode'
state,=load(p.with_suffix('.container_state.json'))
cid=state['Id']
assert state['State']['Status']=='exited'
assert cid==p.with_suffix('.container_remove.log').read_text().strip()
assert 'absent_verified=true' in p.with_suffix('.cleanup.txt').read_text()
assert cid not in p.with_suffix('.after_remove.txt').read_text()
assert load(p.with_suffix('.runtime_environment_comparison.json'))['pass']
summary=(e/'process_cleanup_summary.txt').read_text()
assert 'cleanup_benchmark_process=CONFIRMED' in summary
if p.name=='B1J_87027':
    assert 'cleanup_control_session=' not in summary and 'bounded termination failed' in summary
    assert 'cleanup_tag_ch2_process=' not in summary and 'cleanup_tag_ch2_launch=' not in summary
    assert p.with_suffix('.blocked').exists() and state['State']['ExitCode']==137
else:
    assert 'cleanup_control_session=CONFIRMED' in summary
bench=(e/'benchmark.log').read_text().splitlines()
shutdown=next(i for i,l in enumerate(bench) if 'SIGINT' in l)
died=[(i,l.split(']')[1],re.search('exit code (-?\\d+)',l).group(1)) for i,l in enumerate(bench) if 'process has died' in l]
print(p.name,'shutdown_line',shutdown+1,'post_signal_exits',[(i+1,n,v) for i,n,v in died])
assert all(i>shutdown for i,_,_ in died)
print('repeat_shutdown','rcl_shutdown already called' in (e/'control_session.log').read_text())
if p.name.endswith('87026'):
    assert 'start_request_state=NOT_SENT' in summary
    assert not any((e/i).exists() for i in ('explorer_start.log','frontier_explorer.log','nav_diagnostic','collector_ready.json'))
    r=load(e/'environment_readiness.json')
    assert r['status']=='FAIL' and r['clock_first_ns']==r['clock_last_ns']==1450000000
    assert r['planner_goal_submission_count']==r['navigate_goal_submission_count']==0
    assert p.with_suffix('.blocked').exists()
    print('pre-start HOLD',r['failures'])
else:
    log=(e/'frontier_explorer.log').read_text()
    lead=[(int(x)-int(y))/1e6 for x,y in re.findall(r'phase=active .*?grid_ns=(\d+) now_ns=(\d+).*?result=LOCAL_GRID_STALE_OR_FUTURE',log)]
    print('local_veto_lead_ms',lead,'reasons',Counter(l.split('cancel_reason=')[1].split(' (')[0] for l in log.splitlines() if 'PREEMPTION_EVALUATED' in l and 'cancel_reason=' in l))
    assert 'application_stop=CONFIRMED' in summary and 'start_request_state=SENT_CONFIRMED' in summary
