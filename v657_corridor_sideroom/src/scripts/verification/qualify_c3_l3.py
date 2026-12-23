#!/usr/bin/env python3
"""Generate an independently verified C3-3-C qualification package."""
from __future__ import annotations
import argparse, json, os, shutil, tempfile, subprocess
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT/"c3"))
from c3_l3_qualification import qualify, file_sha
from build_reference_dataset import rename_noreplace, fsync_directory

def write(path,value):
    path.write_text(json.dumps(value,indent=2,sort_keys=True,allow_nan=False)+"\n",encoding="utf-8")
    with path.open("rb") as s: os.fsync(s.fileno())

def main():
    p=argparse.ArgumentParser();
    for n in ("dataset","problem","context","evidence_root","algorithm_repo","probe","output"): p.add_argument("--"+n,required=True,type=Path)
    p.add_argument("--batch-id",required=True); a=p.parse_args()
    try:
        clean=subprocess.run(["git","-C",str(a.algorithm_repo),"status","--porcelain","--untracked-files=all"],text=True,stdout=subprocess.PIPE,check=False)
        if clean.stdout.strip(): raise RuntimeError("ALGORITHM_REPOSITORY_NOT_CLEAN")
        source=subprocess.run(["git","-C",str(a.algorithm_repo),"rev-parse","HEAD"],text=True,stdout=subprocess.PIPE,check=True).stdout.strip()
        result=qualify(a.dataset,a.problem,a.context,a.evidence_root,a.batch_id,a.algorithm_repo,a.probe,source)
        target=a.output.resolve(); expected="l3_qualification_"+result["qualification"]["reference_matrix_id"]
        if target.name!=expected: raise RuntimeError("OUTPUT_IDENTITY_MISMATCH")
        parent=target.parent; parent.mkdir(parents=True,exist_ok=True); stage=Path(tempfile.mkdtemp(prefix=".l3_qualification_",dir=parent))
        try:
            write(stage/"evidence_index.json",result["evidence_index"]); write(stage/"verification_report.json",result["verification_report"])
            q=result["qualification"]; q["evidence_index_sha256"]=file_sha(stage/"evidence_index.json"); q["verification_report_sha256"]=file_sha(stage/"verification_report.json"); write(stage/"l3_qualification.json",q)
            # Internal package checks before publish.
            if q["qualification_status"]!="REFERENCE_DATA_VALID": raise RuntimeError("QUALIFICATION_NOT_VALID")
            from validate_c3_l3_qualification import validate_package
            validate_package(stage, a.dataset, mode="structure")
            if os.environ.get("TAG_CH2_INJECT_PRE_QUALIFICATION_FAILURE") == "1":
                raise RuntimeError("PRE_QUALIFICATION_PUBLISH_INVALID")
            for f in stage.iterdir():
                with f.open("rb") as s: os.fsync(s.fileno())
            fsync_directory(stage)
            rename_noreplace(stage,target); fsync_directory(parent)
            if os.environ.get("TAG_CH2_INJECT_POST_QUALIFICATION_FAILURE") == "1":
                raise RuntimeError("POST_QUALIFICATION_PUBLISH_INVALID")
            # Re-read independently after publication and repeat full source validation.
            validate_package(target, a.dataset, mode="full", problem=a.problem, context=a.context,
                             evidence_root=a.evidence_root, batch_id=a.batch_id,
                             algorithm_repo=a.algorithm_repo, probe=a.probe)
            print(json.dumps({"status":"PASS","qualification_status":q["qualification_status"],"reference_matrix_id":q["reference_matrix_id"]},sort_keys=True)); return 0
        finally:
            if stage.exists(): shutil.rmtree(stage)
    except Exception as e:
        print(json.dumps({"status":"FAIL","error":str(e)},sort_keys=True)); return 1
if __name__=="__main__": raise SystemExit(main())
