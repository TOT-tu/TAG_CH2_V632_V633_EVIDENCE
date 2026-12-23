"""Verify the completion branch on the archived production trace."""
import json,re,sys
from pathlib import Path
if not __debug__: raise RuntimeError('assertions required')
e=Path(sys.argv[1])/'episode'
log=(e/'frontier_explorer.log').read_text()
events=[json.loads(s)['event'] for s in (e/'metrics/episode_boundary_events.jsonl').read_text().splitlines()]
if sys.argv[2:] in (['TIME_LIMIT_REACHED'],['GLOBAL_BUDGET']):
    assert events==['EXPLORATION_STARTED']
    sys.exit(0)
assert events==['EXPLORATION_STARTED','FRONTIER_EXHAUSTED']+([] if len(sys.argv)>2 else ['RETURN_SUCCEEDED'])
assert 'ENDPOINT_WAIT_EXHAUSTED' not in log
marker='FRONTIER_COMPLETION reason=ALL_REMAINING_FRONTIERS_INELIGIBLE'
if marker in log:
    assert log.count(marker)==1
    before,after=log.split(marker)
    row=dict(re.findall(r'(\w+)=(\S+)',after.splitlines()[0]))
    assert int(row['pairs'])>=2 and int(row['rounds'])>=3
    assert int(row['elapsed_ns'])>=20_000_000_000
    assert min(int(row[k]) for k in ('excluded','raw_ns','global_ns'))>0
    assert 'ENDPOINT_WAIT reason=NO_VERIFIED_ENDPOINT' in before
    assert re.findall(r'NavigateToPose terminal_status=(\d+)',before)[-1] in ('4','5')
    assert 'FRONTIER_EXHAUSTED' in after and (len(sys.argv)>2 or 'RETURN_SUCCEEDED' in after)
    print(marker,row)
else:
    assert 'No more frontiers found' in log
    print('NO_FRONTIERS')
