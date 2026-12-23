#!/usr/bin/env python3
"""C4-0 A-T1..A-T7 certificate integrity tests against the frozen R3 package."""
from __future__ import annotations
import argparse, hashlib, json, shutil, subprocess, tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
def run(cmd): return subprocess.run(cmd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=False)
def require(v,m):
    if not v: raise RuntimeError(m)
def dump(path,value): path.write_text(json.dumps(value,indent=2,sort_keys=True)+"\n")
def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def main():
 p=argparse.ArgumentParser()
 for n in ("certificate","dataset","problem","context","evidence_root","algorithm_repo","probe"): p.add_argument("--"+n.replace('_','-'),dest=n,type=Path,required=True)
 p.add_argument("--batch-id",required=True); a=p.parse_args()
 cli=["python3",str(ROOT/"scripts/verification/validate_c3_l3_qualification.py"),"--directory"]
 full_tail=["--dataset",str(a.dataset),"--mode","full","--problem",str(a.problem),"--context",str(a.context),"--evidence-root",str(a.evidence_root),"--batch-id",a.batch_id,"--algorithm-repo",str(a.algorithm_repo),"--probe",str(a.probe)]
 r=run(cli+[str(a.certificate)]+full_tail); require(r.returncode==0 and 'FULL_EVIDENCE_VERIFIED' in r.stdout and 'REFERENCE_DATA_VALID' in r.stdout,"A-T1 "+r.stdout); print("A-T1 PASS")
 with tempfile.TemporaryDirectory(prefix="tag_ch2_c4_0_cert_") as td:
  root=Path(td)
  def variant(name):
   d=root/name; shutil.copytree(a.certificate,d); return d
  d=variant("status"); q=json.loads((d/"l3_qualification.json").read_text()); q["qualification_status"]="REFERENCE_DATA_INVALID"; dump(d/"l3_qualification.json",q); r=run(cli+[str(d)]+full_tail); require(r.returncode!=0 and "QUALIFICATION_STATUS_MISMATCH" in r.stdout,"A-T2 "+r.stdout); print("A-T2 PASS")
  d=variant("source"); q=json.loads((d/"l3_qualification.json").read_text()); q["execution_source_sha"]="0"*40; dump(d/"l3_qualification.json",q); r=run(cli+[str(d)]+full_tail); require(r.returncode!=0 and "QUALIFICATION_FIELD_MISMATCH:execution_source_sha" in r.stdout,"A-T3 "+r.stdout); print("A-T3 PASS")
  d=variant("inventory"); e=json.loads((d/"evidence_index.json").read_text()); key=next(iter(e["source_file_inventory"])); e["source_file_inventory"][key]="0"*64; dump(d/"evidence_index.json",e); q=json.loads((d/"l3_qualification.json").read_text()); q["evidence_index_sha256"]=sha(d/"evidence_index.json"); dump(d/"l3_qualification.json",q); s=run(cli+[str(d),"--dataset",str(a.dataset),"--mode","structure"]); r=run(cli+[str(d)]+full_tail); require(s.returncode==0 and r.returncode!=0 and "EVIDENCE_INDEX_SOURCE_INVENTORY_MISMATCH" in r.stdout,"A-T4 "+r.stdout); print("A-T4 PASS")
  d=variant("report"); v=json.loads((d/"verification_report.json").read_text()); v["verification_level"]="STRUCTURE_VERIFIED"; dump(d/"verification_report.json",v); q=json.loads((d/"l3_qualification.json").read_text()); q["verification_report_sha256"]=sha(d/"verification_report.json"); dump(d/"l3_qualification.json",q); s=run(cli+[str(d),"--dataset",str(a.dataset),"--mode","structure"]); r=run(cli+[str(d)]+full_tail); require(s.returncode==0 and r.returncode!=0 and "VERIFICATION_REPORT_LEVEL_MISMATCH" in r.stdout,"A-T5 "+r.stdout); print("A-T5 PASS")
  r=run(cli+[str(a.certificate),"--dataset",str(a.dataset),"--mode","structure"]); require(r.returncode==0 and 'STRUCTURE_VERIFIED' in r.stdout and 'NOT_CHECKED' in r.stdout and 'FULL_EVIDENCE_VERIFIED' not in r.stdout,"A-T6 "+r.stdout); print("A-T6 PASS")
 expected={"l3_qualification.json":"ab86b9e378ed4f9fae05346fed4286aed7e8d735757259049c58ef9d9dfce2be","evidence_index.json":"7e4b73173bca3eb6cf5f546983b34276f366f50ab72ea8827d9804e688dda4e7","verification_report.json":"efd8e82d98dc3ff45b8f662d8c43ceb3c0d1fd991d9e01214a73bff83019d60e"}
 require(all(sha(a.certificate/k)==v for k,v in expected.items()),"A-T7 R3 SHA changed"); print("A-T7 PASS")
 print(json.dumps({"status":"PASS",**{f"A-T{i}":"PASS" for i in range(1,8)}},sort_keys=True)); return 0
if __name__=="__main__": raise SystemExit(main())
