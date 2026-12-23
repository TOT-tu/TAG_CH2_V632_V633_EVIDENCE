"""Exercise real readiness phases with simulated ROS callbacks and replay evidence."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, Mock

import e1_runtime_readiness as guard
from readiness_responses import assess


class Readiness(unittest.TestCase):
    def phases(self, root, missing=None):
        seconds = [100.]
        step = lambda: int(seconds[0]*1e9)
        clock = NS(monotonic=lambda: seconds[0], monotonic_ns=step, time_ns=step)
        node = Mock()
        callbacks = {}
        clients = {}
        def client(kind, name):
            c = Mock()
            c.call_async.return_value.result.return_value.current_state.id = 3
            c.service_is_ready.side_effect = lambda: not (missing == name and seconds[0] > 110)
            clients[name] = c
            return c
        node.create_client.side_effect = client
        node.create_subscription.side_effect = lambda kind, topic, cb, qos: callbacks.update({topic:cb})

        def spin(*args, **kwargs):
            seconds[0] += .2
            stamp = NS(sec=int(seconds[0]), nanosec=step()%10**9)
            msg = NS(clock=stamp, header=NS(stamp=stamp), ranges=[1], range_min=0, range_max=2,
                     info=NS(width=1, height=1), metadata=NS(size_x=1, size_y=1), data=[1])
            for topic, cb in callbacks.items():
                if missing != topic or seconds[0] <= 110:
                    cb(msg)
        ros = Mock()
        ros.create_node.return_value = node
        ros.spin_once.side_effect = spin
        ros.ActionClient.return_value.server_is_ready.return_value = True
        modules = {x:ros for x in ('rclpy','rclpy.time','rclpy.action','rclpy.qos','lifecycle_msgs.srv',
                   'nav2_msgs.action','nav2_msgs.msg','nav_msgs.msg','tf2_ros','rosgraph_msgs.msg','sensor_msgs.msg')}
        a,b = [root/('environment_readiness'+x+'.json') for x in ('','_stable')]
        with patch.dict(sys.modules, modules), patch.object(guard,'time',clock), patch.object(
                sys,'argv',['guard','--output',str(a),'--stable-output',str(b)]):
            rc = guard.main()
        self.assertEqual(node.create_client.call_count,4)
        self.assertTrue(all(c.call_async.call_count == 2 for name,c in clients.items() if name != missing))
        first,last = [json.loads(f.read_text()) for f in (a,b)]
        self.assertEqual(first['status'],'PASS')
        self.assertGreaterEqual(last['phase_started_ns']-first['checked_ns'],10**10)
        self.assertEqual(rc, int(bool(missing)))
        return last

    def test_phases(self):
        with tempfile.TemporaryDirectory() as tmp:
            for key,code in [(None,None),('/scan','SCAN_MISSING'),('/planner_server/get_state','PLANNER_SERVER_NOT_ACTIVE')]:
                last=self.phases(Path(tmp),key)
                if code:
                    self.assertIn(code,last['failures'])
                else:
                    self.assertEqual(last['status'],'PASS')

    def test_responses(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            self.phases(p)
            # External parameter and runner evidence from the actual historical case.
            base=Path.home()/'TAG_CH2_V633O_bridge/runs/B1J_87056/episode'
            for f in ('prestart_parameter_readback.json','prestart_start_gate_audit.json','runner_invocation_status.json'):
                (p/f).write_bytes((base/f).read_bytes())
            raw=next(l for l in (base/'benchmark.log').read_text().splitlines() if 'failed to send response' in l)
            line=raw.replace('1797767009.079107158','105.000000000')
            log=p/'benchmark.log'
            log.write_text('ready')
            self.assertEqual(assess(p)['status'],'PASS')
            log.write_text(line)
            self.assertEqual(assess(p, True)['status'],'PENDING_EXIT')
            self.assertEqual(assess(p)['status'],'WARN')
            for text,reason in [(line+'\n'+line,'MULTIPLE'), (raw,'NO_SUBSEQUENT'),
                                (line.replace('get_state','change_state'),'NON_READ'),
                                (line.replace('planner_server','other'),'NON_READ')]:
                log.write_text(text)
                with self.assertRaisesRegex(ValueError,reason):
                    assess(p)
            log.write_text(line)
            (p/'runner_invocation_status.json').write_text('{"runner_exit_code":1}')
            with self.assertRaisesRegex(ValueError,'RUNNER_FAILURE'):
                assess(p)
            (p/'prestart_parameter_readback.json').write_bytes((base/'prestart_parameter_readback.json').read_bytes()+b' ')
            with self.assertRaisesRegex(ValueError,'PARAMETER_FAILURE'):
                assess(p, True)
