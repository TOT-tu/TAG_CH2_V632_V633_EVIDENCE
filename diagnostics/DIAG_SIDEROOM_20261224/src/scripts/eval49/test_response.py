import unittest
import tempfile
from pathlib import Path
from shutil import copyfile
from response import lifecycle


class LifecycleTests(unittest.TestCase):
    def test_recovered(self):
        raw = Path.home()/'TAG_CH2_V649/runs/649001/episode'
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            for file in raw.glob('environment_readiness*.json'):
                copyfile(file,p/file.name)
            warning = next(x for x in (raw/'benchmark.log').read_text().splitlines() if 'get_state (timeout)' in x)
            log = p/'benchmark.log'
            log.write_text(warning)
            with self.assertRaisesRegex(ValueError,"PHASE_CONTINUITY"):
                lifecycle(p)
            self.assertEqual(lifecycle(p,stability_s=3),[warning])
            log.write_text(warning+'\n'+warning)
            with self.assertRaisesRegex(ValueError,'MULTIPLE_RPC_FAILURES'):
                lifecycle(p,stability_s=3)
            log.write_text('failed to send response to /planner_server/change_state (timeout)')
            with self.assertRaisesRegex(ValueError,'NON_READ_RPC_ERROR'):
                lifecycle(p,stability_s=3)
            log.write_text('[9999999999.0] failed to send response to /planner_server/get_state (timeout): client will not receive response')
            with self.assertRaisesRegex(ValueError,'NO_RECOVERY'):
                lifecycle(p,stability_s=3)
