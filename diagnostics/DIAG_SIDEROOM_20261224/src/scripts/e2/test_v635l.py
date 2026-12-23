import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts.c4.check_and_reserve_run_identity import prestart_evidence, reserve
from scripts.e2.test_formal_slot import identity
from scripts.e2.v635_batch import DEFAULT_REGISTRY, read, recovery_for, row_for


class Recovery59(unittest.TestCase):
    def test_rejections(self):
        parent = row_for(59)
        src = Path(parent['evidence_path'])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/src.name
            shutil.copytree(src, root)
            for f in src.parent.glob(src.name+'.*'):
                if f.is_file():
                    shutil.copy(f, tmp)
            self.assertEqual(prestart_evidence(parent, root)['run_id'], 635059)
            e = root/'episode'
            for path, old, new, reason in [
                (e/'benchmark.log', 'Aborting bringup', 'modified', 'ARCHIVED_635059'),
                (e/'process_cleanup_summary.txt', 'NOT_SENT', 'SEND_ATTEMPTED', 'START'),
                (e/'runtime_stop_timeline.json', 'SESSION_STARTED', 'START_RESPONSE', 'START'),
                (e/'metrics/episode_boundary_events.jsonl', '', '{}', 'ACTION'),
                (e/'oracle_cleanup_status.json', 'false', 'true', 'ORACLE'),
                (root.with_suffix('.cleanup.txt'), 'verified=true', 'verified=false', 'CONTAINER')]:
                content = path.read_text()
                self.assertIn(old, content)
                path.write_text(content.replace(old, new))
                with self.assertRaisesRegex(ValueError, 'RECOVERY_'+reason):
                    prestart_evidence(parent, root)
                path.write_text(content)

    def test_one_reservation(self):
        r = recovery_for(59)
        self.assertEqual((r['formal_run_id'], r['recovery_of'], r['seed']), (635119, 635059, 20263412))
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp)/'registry.json'
            original = read(DEFAULT_REGISTRY)
            original['reservations'] = [x for x in original['reservations'] if x['run_id'] != 635119]
            reg.write_text(json.dumps(original))
            args = ('635119', r['episode_id'], Path(r['evidence_path']), reg, identity(r))
            reserve(*args)
            self.assertEqual(read(reg)['reservations'][:-1], original['reservations'])
            with self.assertRaises((ValueError, RuntimeError)):
                reserve(*args)
