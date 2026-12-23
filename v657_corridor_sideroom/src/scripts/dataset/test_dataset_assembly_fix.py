#!/usr/bin/env python3
"""FIX-1 production-entrypoint and two-layer manifest counterexamples."""
import argparse, hashlib, json, shutil, tempfile
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'd_eval'))
import d_eval_run

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--dataset',type=Path,required=True); ap.add_argument('--evaluator',type=Path,required=True); a=ap.parse_args()
    ds=a.dataset; dm=ds/'dataset_manifest.json'; pm=ds/'prepared_input_manifest.json'
    d=json.loads(dm.read_text()); p=json.loads(pm.read_text())
    assert d['schema']=='tag_ch2_dataset_manifest_v1_1'
    assert 'prepared_input_manifest.json' not in d['file_sha256']
    assert p['dataset_manifest_sha256']==sha(dm)
    for case, entry in p['cases'].items():
        val=next((ds/'d2/prepared_inputs'/case).glob('*_input_validation.json'))
        assert entry['validation_sha256']==sha(val)
        assert entry['validation_dataset_manifest_sha256']==sha(dm)
    with tempfile.TemporaryDirectory(prefix='tag_ch2_fix1_') as td:
        temp=Path(td); copied=temp/'EP03_M2'; shutil.copytree(ds/'d2/prepared_inputs/EP03_M2',copied)
        bad=copied/'EP03_M2_A.input'; bad.write_text(bad.read_text()+'# tampered\n')
        try:
            d_eval_run.run(a.evaluator,copied,temp/'out',ds/'d2/evaluator_configuration.json',pm)
        except Exception as e:
            assert 'PREPARED_INPUT_BINDING_INVALID' in str(e), str(e)
        else: raise AssertionError('tampered prepared input accepted')
    print('FIX-T1 technical archive gate PASS')
    print('FIX-T2 two-layer manifest binding PASS')
    print('FIX-T3 tampered prepared input rejection PASS')
    return 0
if __name__=='__main__': raise SystemExit(main())
