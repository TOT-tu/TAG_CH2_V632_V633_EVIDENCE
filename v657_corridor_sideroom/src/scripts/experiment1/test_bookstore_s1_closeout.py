"""Offline closeout tests for Corridor correction and Bookstore S1 admission."""
from pathlib import Path
import tempfile
import unittest

from experiment1_capture_chain import load_config
from experiment1_real_runner import finalize_staged_capture
from s1_data_admission_v2 import _completion_evidence, audit


ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'scripts/experiment1/config/experiment1_s1_staged_capture_v2.json'
CORRIDOR_93007 = Path('/home/robot/TAG_CH2_MULTI_START_AND_FULL_CAPTURE_RECOVERY_20261213/corridor_s1_full/attempt')
CORRIDOR_94001 = Path('/home/robot/TAG_CH2_CORRIDOR_S1_RETURN_V2_20261214_RUN94001/corridor/attempt')


class BookstoreS1CloseoutTest(unittest.TestCase):
    def test_real_corridor_terminal_qualification_is_episode_derived(self):
        incomplete = _completion_evidence(CORRIDOR_93007)
        complete = _completion_evidence(CORRIDOR_94001)
        self.assertEqual(incomplete['status'], 'FULL_EXPLORATION_INCOMPLETE')
        self.assertEqual(complete['status'], 'FULL_EXPLORATION_RETURN_COMPLETED')
        self.assertEqual(complete['return_succeeded'], True)
        self.assertEqual(complete['cleanup_pass'], True)

    def test_corridor_audit_preserves_qualification_and_problem_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            result = audit(CORRIDOR_94001, Path(directory), label='94001', scene='corridor')
            self.assertEqual(result['exploration_completion_qualification'],
                             'FULL_EXPLORATION_RETURN_COMPLETED')
            self.assertEqual(result['selected_by_stage'], {'Early': 2, 'Middle': 2, 'Late': 0})
            self.assertEqual(result['queries'], 165)

    def test_finalizer_uses_authoritative_c1_manifest_and_nonempty_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            result = finalize_staged_capture(
                CORRIDOR_94001, 'corridor', load_config(CONFIG), Path(directory) / 'derived')
            self.assertEqual(result['snapshot_pool_manifest_verification']['status'], 'PASS')
            self.assertEqual(result['snapshot_pool_manifest_verification']['source'],
                             str(CORRIDOR_94001 / 'c1_export/snapshot_pool_manifest.json'))
            self.assertEqual(result['total_candidate_event_count'], 15)
            self.assertEqual(result['nonempty_candidate_event_count'], 11)
            self.assertEqual(result['stage_boundaries'],
                             {'Early': (1, 4), 'Middle': (5, 8), 'Late': (9, 11)})
            self.assertEqual(result['selected_count'], 4)

    def test_missing_authoritative_manifest_cannot_grant_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'c1_export').mkdir()
            (root / 'runtime').mkdir()
            result = finalize_staged_capture(root, 'corridor', load_config(CONFIG), root / 'derived')
            self.assertEqual(result['snapshot_pool_manifest_verification']['status'], 'FAIL')
            self.assertEqual(result['selected_count'], 0)
            self.assertNotEqual(result['status'], 'S1_FULL_EXPLORATION_ENGINEERING_PASS')

    def test_runtime_wrapper_contains_scene_specific_full_modes(self):
        source = (ROOT / 'scripts/experiment1/run_multi_start_runtime_recovery.sh').read_text()
        self.assertIn('bookstore-prestart', source)
        self.assertIn('bookstore-full', source)
        self.assertIn('corridor-full', source)
        self.assertIn('RUNTIME_MODE_INVALID', source)


if __name__ == '__main__':
    unittest.main()
