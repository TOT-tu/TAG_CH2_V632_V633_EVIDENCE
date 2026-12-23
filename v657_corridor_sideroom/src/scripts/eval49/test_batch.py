import json
import unittest
import tempfile
from pathlib import Path
from contracts import plan,validate_request
from audit import trajectory,terminals


class Tests(unittest.TestCase):
    def test_observer(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'nav_diagnostic'
            p.mkdir()
            f = p/'navigate_status.jsonl'
            def write(status):
                f.write_text('\n'.join(json.dumps(dict(episode_id='e',goal_uuid=str(i),event_type=s))
                             for i,s in enumerate(['ABORTED',status])))
            write('EXECUTING')
            with self.assertRaisesRegex(ValueError,'UNKNOWN_TERMINAL'):
                terminals(Path(d),'e')
            write('SUCCEEDED')
            self.assertEqual(terminals(Path(d),'e'),{'0':6,'1':4})
            with self.assertRaisesRegex(ValueError,'FOREIGN_ACTION'):
                terminals(Path(d),'other')

    def test_recorded(self):
        p = Path.home()/'TAG_CH2_V645/runs/645001/episode'
        ep = 'CH2_V645_PILOT_FULL_PLANCOST_DA_DIRECTION_V1_S1_645001'
        self.assertEqual(len(terminals(p,ep)),11)
        self.assertGreaterEqual(trajectory(p,ep)[0],0)
        json.dumps(trajectory(p,ep))

    def test_reject_legacy_blacklist_boundary(self):
        RUNS = Path.home()/"TAG_CH2_V649/runs"
        from audit import audit,read
        e = RUNS/'649004/episode'
        with self.assertRaisesRegex(ValueError,'METRIC_END'):
            audit(e,read(e/'request.json'))

    def test_blocked_is_not_empty(self):
        import shutil
        RUNS = Path.home()/"TAG_CH2_V649/runs"
        from audit import audit,read
        with tempfile.TemporaryDirectory() as d:
            e = Path(d)/'episode'
            shutil.copytree(RUNS/'649004/episode',e)
            r = dict(read(e/'request.json'),method='WFD',implementation='benchmark_nearest')
            (e/'request.json').write_text(json.dumps(r))
            (e/'result.json').write_text(json.dumps(dict(read(e/'result.json'),reason='EMPTY_VALID')))
            path = e/'timeline.jsonl'
            trace = [json.loads(line) for line in path.read_text().splitlines()]
            pos = next(i for i,x in enumerate(trace) if x['kind']=='END')
            trace[pos]['reason'] = 'EMPTY_VALID'
            trace.insert(pos,dict(kind='WFD_SELECTION',state='BLOCKED_WAIT',centroids=1,xy=[1,2]))
            path.write_text('\n'.join(map(json.dumps,trace)))
            with self.assertRaisesRegex(ValueError,'WFD_NOT_EMPTY'):
                audit(e,r)

    def test_matrix(self):
        from collections import Counter
        from contracts import retry
        table = plan()
        self.assertEqual(len(table),96)
        self.assertEqual(len({r['run_id'] for r in table+[retry(x) for x in table]}),192)
        for scene in ['bookstore','corridor']:
            self.assertEqual(len(plan(scene)),48)
        for b in {r['block'] for r in table}:
            self.assertEqual(len(plan(block=b)),4)
        for start in {r['start'] for r in table}:
            group = [r for r in table if r['start']==start]
            self.assertEqual(len(set((r['order'],r['method']) for r in group)),16)
            seq = [r['method'] for r in group]
            self.assertEqual(len(Counter((seq[i],seq[i+1]) for i in range(15) if i%4!=3)),12)
        with self.assertRaisesRegex(ValueError,'NOT_AUTHORIZED'):
            validate_request(dict(table[0],seed=0))
