import unittest
import subprocess
import tempfile
import json
from pathlib import Path
from scripts.e2.v635_batch import rows, command, sequence, classify, grade, WORK, TOOLS, read


class Batch(unittest.TestCase):
    def test_plan(self):
        for n in range(1,61):
            r,=rows(n,n)
            self.assertIn(str(635000+n),command(r))
        for bounds in [(1,6),(5,6),(0,1),(61,61),(4,3)]:
            with self.assertRaises(ValueError):
                rows(*bounds)

    def test_stop(self):
        events=[]
        def run(n):
            events.append(n)
            if n==2:
                raise RuntimeError()
        with self.assertRaises(RuntimeError):
            sequence([1,2,3],run,events.append)
        self.assertEqual(events,[1,20,2])

    def test_hold(self):
        result=read(WORK/'runs/B0-R1_P_635001.coverage_evaluation.json')
        hold='HOLD_FORMAL_COVERAGE_UNVERIFIED'
        self.assertEqual(classify(78,hold,result)['supplemental']['accepted'],7)
        for rc,reason in [(1,hold),(78,hold+'\nOTHER'),(0,''),(78,'')]:
            with self.assertRaises(ValueError):
                classify(rc,reason,result)
        data=result['landmarks']
        self.assertEqual(grade(data,.15)['accepted'],3)
        self.assertEqual(grade(dict(data,median_occupied_to_wall_m=.151))['status'],'NOT_VERIFIED')
        for w in data['windows']:
            w['center_m']=[w['index'],0]
        self.assertEqual(grade(data)['status'],'NOT_VERIFIED')
        data['windows'].pop()
        with self.assertRaises(ValueError):
            grade(data)

    def test_truncated(self):
        with tempfile.TemporaryDirectory() as tmp:
            e=Path(tmp)/'episode'
            src=WORK/'runs/B0-R1_P_635001/episode'
            (e/'nav_diagnostic').mkdir(parents=True)
            for f in ['nav_stall_observer_effective_config.json','nav_diagnostic/observer_status.json']:
                data=read(src/f)
                if 'status' in f:
                    data['truncated']=True
                (e/f).write_text(json.dumps(data))
            proc=subprocess.run(['python3',TOOLS/'snapshots.py',tmp],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertIn('assert not status["truncated"]',proc.stderr)
