import json
import shutil
import tempfile
import unittest
from pathlib import Path
from shutdown import exits
from contracts import read


class ExitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)/'slot'
        shutil.copytree(Path.home()/'TAG_CH2_V649/readfinal/TAG_CH2_V649/runs/649001',root)
        self.e = root/'episode'
        # Replay the recorded shutdown with only the launch failure removed.
        self.events = [json.loads(s) for s in (self.e/'timeline.jsonl').read_text().splitlines()]
        self.events[-1]['code'] = 0
        self.write()
        path = self.e/'cleanup.json'
        path.write_text(json.dumps(dict(read(path),failed=[])))
        log = self.e/'benchmark.log'
        log.write_text('\n'.join(s for s in log.read_text().splitlines() if 'Caught exception' not in s))
        for item in self.events:
            if item['kind']=='BRIDGE_SIGINT':
                item['wall_ns'] = max(f.stat().st_mtime_ns for f in self.e.rglob('*'))+1000000000
        self.write()

    def write(self):
        (self.e/'timeline.jsonl').write_text('\n'.join(map(json.dumps,self.events)))

    def test_exit(self):
        self.assertEqual([v['code'] for v in exits(self.e)],[-6,-11,-2])
        self.events[-1]['code'] = 1
        self.write()
        with self.assertRaisesRegex(ValueError,'LAUNCH'):
            exits(self.e)

    def test_negative(self):
        self.events[-1]['empty'] = False
        self.write()
        with self.assertRaisesRegex(ValueError,'RESIDUAL'):
            exits(self.e)
        self.events[-1]['empty'] = True
        for item in self.events:
            if item['kind']=='AFTER' and item['role']=='benchmark':
                item['members'] = []
        self.write()
        with self.assertRaisesRegex(ValueError,'RUNTIME_DEATH'):
            exits(self.e)

    def test_late(self):
        for item in self.events:
            if item['kind']=='BRIDGE_SIGINT':
                item['wall_ns'] = 1
        self.write()
        with self.assertRaisesRegex(ValueError,'LATE_FILE'):
            exits(self.e)

    def test_other(self):
        with (self.e/'benchmark.log').open('a') as f:
            print('\n[ERROR] [planner_server-11]: process has died [pid 262, exit code -9,',file=f)
        self.assertEqual(exits(self.e)[-1],dict(node='planner_server',pid=262,code=-9))

    def test_group_sigint(self):
        with (self.e/'benchmark.log').open('a') as f:
            print('\n[ERROR] [bt_navigator-14]: process has died [pid 265, exit code -2,',file=f)
        self.assertEqual(exits(self.e)[-1],dict(node='bt_navigator',pid=265,code=-2))
        with (self.e/'benchmark.log').open('a') as f:
            print('[ERROR] [bt_navigator-14]: process has died [pid 98765, exit code -2,',file=f)
        with self.assertRaisesRegex(ValueError,'RUNTIME_DEATH'):
            exits(self.e)

    def test_gazebo_escalation(self):
        src = Path.home()/'TAG_CH2_V649/runs/649004'
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)/'copy'
            shutil.copytree(src,folder)
            self.assertEqual([v['code'] for v in exits(folder/'episode') if v['code']!=-2],[-11,-15])
            log = folder/'episode/benchmark.log'
            log.write_text('\n'.join(line for line in log.read_text().splitlines() if "sending signal 'SIGTERM'" not in line))
            self.assertIn(dict(node='gazebo',pid=69,code=-15),exits(folder/'episode'))

    def test_ros_shutdown_signals(self):
        p=self.e/'benchmark.log'
        old=p.read_text()
        line="[ERROR] [planner_server-11]: process has died [pid 262, exit code "
        for code in (-6,-11):
            p.write_text(old+'\n'+line+str(code)+',')
            self.assertEqual(exits(self.e)[-1]['code'],code)
        p.write_text(old+'\n'+line+'-15,')
        self.assertEqual(exits(self.e)[-1]['code'],-15)
        p.write_text(old+"\n[WARNING] [planner_server-11]: sending signal 'SIGTERM' to process[planner_server-11]\n"+line+'-15,')
        self.assertEqual(exits(self.e)[-1]['code'],-15)

    def test_formal_650058(self):
        from outcome import evaluate
        f=Path.home()/'TAG_CH2_V650/runs/650058'
        r=evaluate(f,read(f/'episode/request.json'))
        self.assertEqual((r['endpoint'],r['roi'],r['first_return'],r['actions']),('PASS',100.,True,11))
        self.assertIn(dict(node='async_slam_toolbox_node',pid=259,code=255),r['warning'])
        self.assertEqual(sum(v['code']==-2 for v in r['warning']),6)

    def test_new_child_exit_and_probe(self):
        with (self.e/'benchmark.log').open('a') as f:
            print('\n[ERROR] [new_ros_node-11]: process has died [pid 262, exit code 1,',file=f)
        self.assertEqual(exits(self.e)[-1],dict(node='new_ros_node',pid=262,code=1))
        with self.assertRaisesRegex(ValueError,'PROBE_CHILD_EXIT'):
            exits(self.e,probe=True)

    def test_pre_signal_zombie_and_stop(self):
        bridge=next(x for x in self.events if x['kind']=='BRIDGE_SIGINT')
        pid=next(m for m in bridge['members'] if m['pid']==259)
        before=pid['state']
        pid['state']='Z'
        self.write()
        with self.assertRaisesRegex(ValueError,'RUNTIME_DEATH'):
            exits(self.e)
        pid['state']=before
        next(x for x in self.events if x['kind']=='STOP_CONFIRMED')['monotonic_ns']=bridge['sent_ns']
        self.write()
        with self.assertRaisesRegex(ValueError,'STOP'):
            exits(self.e)

    def test_extra_map_late(self):
        f=self.e/'metrics/full_map_artifacts/extra.json'
        f.write_text('{}')
        import os
        when=next(x['wall_ns'] for x in self.events if x['kind']=='BRIDGE_SIGINT')
        os.utime(f,ns=(when,when))
        with self.assertRaisesRegex(ValueError,'LATE_FILE'):
            exits(self.e)
