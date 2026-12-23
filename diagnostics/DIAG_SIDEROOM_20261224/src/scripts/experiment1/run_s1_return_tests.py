"""Execute the task suites and preserve actual per-test outcomes."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import unittest
from s1_data_admission_v2 import write


class Result(unittest.TextTestResult):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.rows=[]
    def addSuccess(self,test):
        super().addSuccess(test);self.rows.append(dict(test=test.id(),status='PASS'))
    def addFailure(self,test,err):
        super().addFailure(test,err);self.rows.append(dict(test=test.id(),status='FAIL'))
    def addError(self,test,err):
        super().addError(test,err);self.rows.append(dict(test=test.id(),status='FAIL'))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    modules=['test_s1_return_v2','test_s1_staged_capture','test_p0_runtime_contract',
             'test_bookstore_s1_closeout']
    suite=unittest.defaultTestLoader.loadTestsFromNames(modules)
    stream=io.StringIO();r=unittest.TextTestRunner(stream=stream,verbosity=2,resultclass=Result).run(suite)
    data=dict(status='PASS' if r.wasSuccessful() else 'FAIL',tests_run=r.testsRun,skipped=len(r.skipped),
              rows=r.rows,original_output=stream.getvalue(),evidence_type='STRUCTURED_TEST_RESULT',evidence_scope='SYNTHETIC_TEST',
              command='PYTHONPATH=scripts/experiment1:scripts/c3:scripts/c2 python3 scripts/experiment1/run_s1_return_tests.py --output <delivery>',
              source_hashes={str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in Path('scripts/experiment1').glob('*.py')})
    write(a.output/'TASK_OFFLINE_TEST_RESULTS.json',data)
    write(a.output/'TAG_CH2_FULL_EXPLORATION_TERMINALITY_TEST.json',dict(status=data['status'],
        tests=[row for row in r.rows if 'terminal' in row['test'] or 'finalizer' in row['test']],
        source='TASK_OFFLINE_TEST_RESULTS.json'))
    print(stream.getvalue());raise SystemExit(0 if r.wasSuccessful() else 1)
