from pathlib import Path
import tempfile, shutil, unittest
from unittest.mock import patch
from scripts.e2 import v635_batch as b
from scripts.e2.test_formal_slot import identity, verify_binding
from scripts.c4.check_and_reserve_run_identity import prestart_evidence, reserve

class Recovery(unittest.TestCase):
    def test_mapping(self):
        ids=set()
        for i in range(1,61):
            r=b.recovery_for(i)
            verify_binding(r['plan_index'],identity(r))
            self.assertEqual(r['plan_key'],b.row_for(i)['plan_key'])
            ids.add(int(r['formal_run_id']))
        self.assertEqual(ids,set(range(635061,635121)))
        self.assertEqual(int(b.recovery_for(25)['formal_run_id']),635062)

    def test_evidence(self):
        p=b.row_for(25)
        src=Path(p['evidence_path'])
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/src.name
            shutil.copytree(src,root)
            for f in src.parent.glob(src.name+'.*'):
                if f.is_file():
                    shutil.copy(f,d)
            prestart_evidence(p,root)
            e=root/'episode'
            s=e/'process_cleanup_summary.txt'
            for f,x,y in [(s,'NOT_SENT','UNKNOWN'),(s,'NOT_SENT','SENT'),
                          (s,'oracle_cleanup=NOT_APPLICABLE','oracle_cleanup=BUSY'),
                          (e/'process_cleanup_trace.jsonl','DRAINED','FAILED'),
                          (root.with_suffix('.cleanup.txt'),'verified=true','verified=false')]:
                old=f.read_text()
                self.assertIn(x,old)
                f.write_text(old.replace(x,y))
                with self.assertRaises(ValueError):
                    prestart_evidence(p,root)
                f.write_text(old)
            (e/'decision_001.json').touch()
            with self.assertRaisesRegex(ValueError,'ACTION'):
                prestart_evidence(p,root)
            reg=Path(d)/'registry.json'
            data=b.read(b.DEFAULT_REGISTRY)
            data['reservations']=[x for x in data['reservations'] if int(x['run_id'])!=635062]
            reg.write_text(b.json.dumps(data))
            r=b.recovery_for(25)
            args=('635062',r['episode_id'],Path(r['evidence_path']),reg,identity(r))
            reserve(*args)
            self.assertEqual(b.read(reg)['reservations'][:-1],data['reservations'])
            with self.assertRaises((ValueError,RuntimeError)):
                reserve(*args)

    def test_stop(self):
        with patch.object(b,'execute',side_effect=b.sp.CalledProcessError(1,['test'])) as run, patch.object(b.time,'sleep') as sleep, patch.object(b,'replacement',return_value=b.recovery_for(25)):
            with self.assertRaises(b.sp.CalledProcessError):
                b.guarded_run(b.row_for(25))
            self.assertEqual(run.call_count,2)
            sleep.assert_called_once_with(20)
        with patch.object(b,'execute',side_effect=FileExistsError), patch.object(b,'replacement') as retry:
            with self.assertRaises(FileExistsError):
                b.guarded_run(b.row_for(25))
            retry.assert_not_called()
