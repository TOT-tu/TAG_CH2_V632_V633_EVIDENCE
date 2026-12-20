"""Offline diagnosis only. All process, clock and signal interfaces are replaced."""
import json
from pathlib import Path
from unittest.mock import Mock, patch
from scripts.e1 import runtime_guards as guards

if not __debug__:
    raise RuntimeError('Assertions required')
path = Path('runs/B1J_87027')
record = json.loads((path/'episode/control_session_identity.json').read_text())
log = (path/'outer_capture/runner_stderr.log').read_text()
assert record['pid'] == 141 and record['pgid'] == 98 and record['exe'] == '/usr/bin/setsid'
assert '98 Killed' in log and 'timeout "$wall_time_safety_limit"' in log
os_mock, clock, proc = Mock(), Mock(), Mock()
clock.monotonic.side_effect = [0,6,7,10]
proc.return_value.iterdir.return_value = [Path('/proc/98'),Path('/proc/141')]
os_mock.getpgid.side_effect = lambda pid:pid
with patch.multiple(guards,os=os_mock,time=clock,Path=proc,
                    proc_state=Mock(return_value='S'),
                    process_identity=Mock(return_value=dict(record,pgid=141,exe='/usr/bin/python3.12'))):
    assert not guards.bounded_terminate(record, 5)
    requests = [(call.args[0],call.args[1].name) for call in os_mock.killpg.call_args_list]
    print('MOCK ONLY. Observed saved PID, PGID and outer killed PID:',141,98,98)
    print('Assumed current PGID 141. Mock requests:', requests)
    assert requests == [(98,'SIGINT'),(98,'SIGTERM'),(98,'SIGKILL')]
    os_mock.kill.assert_not_called()
