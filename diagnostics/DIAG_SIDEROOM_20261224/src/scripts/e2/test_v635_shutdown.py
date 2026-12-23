import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from scripts.e2.v635_batch import WORK, TOOLS


class Shutdown(unittest.TestCase):
    def test_replay_and_faults(self):
        name='B0-R1_J_635004'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            p=Path('runs')/name
            shutil.copytree(WORK/p,root/p)
            shutil.copy2(WORK/(name+'.flush.json'),root)
            e=root/p/'episode'
            def run():
                return subprocess.run(['python3','-B',TOOLS/'bridge.py',p],cwd=root,capture_output=True,text=True)
            self.assertIn('WARN_SLAM_SHUTDOWN_RAW_FAIL_MINUS6',run().stdout)
            log=e/'benchmark.log'
            raw=log.read_text()
            for text,reason in [
                (raw.replace('1797784130.306588685','1797784100.306588685'),'signal timestamp'),
                (raw.replace('exit code -6','exit code -9'),'unapproved death'),
                ('[ERROR] runtime failure\n'+raw,'runtime fault'),
                (raw.replace('context cannot be slept','other failure'),'shutdown signature/order')]:
                log.write_text(text)
                fail=run()
                self.assertNotEqual(fail.returncode,0)
                self.assertIn(reason,fail.stderr)
            log.write_text(raw)
            trace=e/'process_cleanup_trace.jsonl'
            lines=trace.read_text()
            trace.write_text(lines+json.dumps({'event':'FAILED','identity_file':'benchmark_process_identity.json'})+'\n')
            self.assertIn('MEMBERS_REMAIN',run().stderr)
            trace.write_text(lines)
            f=e/'metrics/full_map_artifacts/exploration_end.json'
            f.touch()
            self.assertIn('st_mtime_ns',run().stderr)
            f.unlink()
            self.assertIn('FileNotFoundError',run().stderr)

    def test_image_post_signal_only(self):
        from scripts.e2.v635.shutdown import audit
        e=WORK/'runs/C0-R1_D_635007/episode'
        log=(e/'benchmark.log').read_text().splitlines()
        trace=[json.loads(l) for l in (e/'process_cleanup_trace.jsonl').read_text().splitlines()]
        end,=[x for x in trace if x['event']=='BRIDGE_EXITED']
        sig,=[x for x in trace if x['event']=='BRIDGE_SIGINT']
        z,=[i for i,l in enumerate(log) if 'parameter_bridge-' in l and 'finished cleanly' in l]
        def run(lines):
            return audit(lines,z,trace,end,sig['wall_ns'])
        self.assertIn('WARN_SLAM',run(log))
        for marker in ('signal_handler','finished cleanly'):
            with self.assertRaises(ValueError):
                run([l for l in log if not ('image_bridge-4' in l and marker in l)])
        with self.assertRaises(ValueError):
            run([l.replace('1797785506.224685853','1797785505.224685853') for l in log])

    def test_bridge_and_tracker(self):
        from scripts.e2.v635.shutdown import audit
        for name,label in [('C1-R1_P_635018','MINUS11'),('B1-R1_A_635061','TRACKER')]:
            e=WORK/'runs'/name/'episode'
            log=(e/'benchmark.log').read_text().splitlines()
            trace=list(map(json.loads,(e/'process_cleanup_trace.jsonl').read_text().splitlines()))
            end,=[x for x in trace if x['event']=='BRIDGE_EXITED']
            sig,=[x for x in trace if x['event']=='BRIDGE_SIGINT']
            z,=[i for i,l in enumerate(log) if 'parameter_bridge-' in l and 'process has ' in l]
            def run(lines):
                return audit(lines,z,trace,end,sig['wall_ns'])
            self.assertIn(label,run(log))
            if label=='TRACKER':
                with self.assertRaises(ValueError):
                    run([l.replace('rcl_shutdown()', 'unknown') for l in log])
            else:
                with self.assertRaises(ValueError):
                    run([l.replace('process has died [pid 263','process has died [pid 99999') for l in log])
                with self.assertRaises(ValueError):
                    run([l.replace('signal_handler','absent') for l in log])
            trace.append({'action':'SIGKILL'})
            with self.assertRaisesRegex(ValueError,'forced cleanup'):
                run(log)
