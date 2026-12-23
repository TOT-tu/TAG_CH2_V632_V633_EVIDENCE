#!/usr/bin/env python3
"""Expose C3 formal-batch verification as relation-level diagnostic evidence."""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts/c3'))
from c3_formal_batch_cost import sha256_bytes, verify_formal_batch

def main():
    p=argparse.ArgumentParser()
    for n in ('problem','context','evidence-root','algorithm-repo','probe','output'):p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--batch-id',required=True);a=p.parse_args()
    result=verify_formal_batch(a.problem,a.context,a.evidence_root,a.batch_id,a.algorithm_repo,a.probe,
        sha256_bytes(Path(__file__).read_bytes()))
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,indent=2,sort_keys=True,allow_nan=False)+'\n')
    print(json.dumps({'status':'PASS','relations':len(result['relations'])},sort_keys=True));return 0
if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as e:print(json.dumps({'status':'FAIL','error':str(e)},sort_keys=True),file=sys.stderr);raise SystemExit(1)
