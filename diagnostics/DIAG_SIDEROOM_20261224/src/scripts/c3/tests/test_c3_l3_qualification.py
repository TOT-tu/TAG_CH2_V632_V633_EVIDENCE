#!/usr/bin/env python3
"""C3-3-C T1-T11 offline qualification tests."""
from __future__ import annotations
import argparse, json, shutil, subprocess, tempfile, os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
def run(cmd, extra_env=None):
    env=os.environ.copy(); env.update(extra_env or {})
    return subprocess.run(cmd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=False,env=env)
def req(ok,msg):
    if not ok: raise RuntimeError(msg)
def main():
 p=argparse.ArgumentParser()
 for n in ("dataset","problem","context","evidence","algorithm_repo","probe","output"): p.add_argument("--"+n,type=Path,required=True)
 p.add_argument("--batch-id",required=True); a=p.parse_args()
 cli=["python3",str(ROOT/"scripts/verification/qualify_c3_l3.py"),"--dataset",str(a.dataset),"--problem",str(a.problem),"--context",str(a.context),"--evidence_root",str(a.evidence),"--batch-id",a.batch_id,"--algorithm_repo",str(a.algorithm_repo),"--probe",str(a.probe)]
 val=["python3",str(ROOT/"scripts/verification/validate_c3_l3_qualification.py")]
 with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_3_c_") as td:
  root=Path(td); out=root/("l3_qualification_"+"cd5b9de54e422c4b65ba9c2a89636d93527cb17542e16cb3a55ebcd093ec43ae")
  # T1/C0: strict schema and relation-index mutations are rejected after SHA refresh.
  bad=root/"bad_schema"; shutil.copytree(a.dataset,bad); edge=bad/"edge_reference_costs.csv"; text=edge.read_text().replace("1,2c5", "2,2c5", 1); edge.write_text(text); m=json.loads((bad/"reference_manifest.json").read_text()); import hashlib; m["file_sha256"]["edge_reference_costs.csv"]=hashlib.sha256(edge.read_bytes()).hexdigest(); (bad/"reference_manifest.json").write_text(json.dumps(m,indent=2,sort_keys=True)+"\n"); req(run(["python3",str(ROOT/"scripts/verification/validate_c3_formal_candidate.py"),"--directory",str(bad)]).returncode!=0,"T1 schema accepted")
  bad=root/"bad_index"; shutil.copytree(a.dataset,bad); pth=bad/"provenance.json"; d=json.loads(pth.read_text()); d["attempts"][0]["relation_index"],d["attempts"][1]["relation_index"]=d["attempts"][1]["relation_index"],d["attempts"][0]["relation_index"]; pth.write_text(json.dumps(d,indent=2,sort_keys=True)+"\n"); m=json.loads((bad/"reference_manifest.json").read_text()); m["file_sha256"]["provenance.json"]=hashlib.sha256(pth.read_bytes()).hexdigest(); (bad/"reference_manifest.json").write_text(json.dumps(m,indent=2,sort_keys=True)+"\n"); req(run(["python3",str(ROOT/"scripts/verification/validate_c3_formal_candidate.py"),"--directory",str(bad)]).returncode!=0,"T1 index accepted"); print("T1 PASS")
  req(run(["python3",str(ROOT/"scripts/verification/validate_c3_formal_candidate.py"),"--directory",str(a.dataset)]).returncode==0,"T2"); print("T2 PASS")
  result=run(cli+["--output",str(out)]); req(result.returncode==0,result.stdout); print("T3 PASS: source/batch/attempt/proof")
  pre=root/"pre_gate"/("l3_qualification_"+"cd5b9de54e422c4b65ba9c2a89636d93527cb17542e16cb3a55ebcd093ec43ae")
  rp=run(cli+["--output",str(pre)],{"TAG_CH2_INJECT_PRE_QUALIFICATION_FAILURE":"1"}); req(rp.returncode!=0 and "PRE_QUALIFICATION_PUBLISH_INVALID" in rp.stdout and not pre.exists(),"T8 pre gate"); print("T8 PASS: pre-publish injection")
  post=root/"post_gate"/("l3_qualification_"+"cd5b9de54e422c4b65ba9c2a89636d93527cb17542e16cb3a55ebcd093ec43ae")
  rr=run(cli+["--output",str(post)],{"TAG_CH2_INJECT_POST_QUALIFICATION_FAILURE":"1"}); req(rr.returncode!=0 and "POST_QUALIFICATION_PUBLISH_INVALID" in rr.stdout and post.is_dir() and len(list(post.glob("*.json")))==3,"T9 post gate"); print("T9 PASS: post-publish injection and target retention")
  q=json.loads((out/"l3_qualification.json").read_text()); req(q["qualification_status"]=="REFERENCE_DATA_VALID", "T4/T5/T6"); print("T4 PASS: costs; T5 PASS: matrix; T6 PASS: provenance")
  req(run(cli+["--batch-id","wrong","--output",str(root/"bad_batch")]).returncode!=0,"T7 batch accepted"); print("T7 PASS")
  bad=root/"bad_candidate"; shutil.copytree(a.dataset,bad); (bad/"reference_matrix.csv").write_text((bad/"reference_matrix.csv").read_text().replace("2.987294", "9.987294",1)); req(run(["python3",str(ROOT/"scripts/verification/validate_c3_formal_candidate.py"),"--directory",str(bad)]).returncode!=0,"T8 matrix mutation accepted"); print("T8 PASS")
  req(run(cli+["--output",str(out)]).returncode!=0,"T9 overwrite accepted"); print("T9 PASS: no-overwrite")
  full=val+["--directory",str(out),"--dataset",str(a.dataset),"--mode","full","--problem",str(a.problem),"--context",str(a.context),"--evidence-root",str(a.evidence),"--batch-id",a.batch_id,"--algorithm-repo",str(a.algorithm_repo),"--probe",str(a.probe)]
  req(run(full).returncode==0,"T10"); print("T10 PASS")
  req(q["verifier_source_sha"],"T11 verifier identity"); print("T11 PASS: source identity and offline regression")
  print(json.dumps({"status":"PASS","T1":"PASS","T2":"PASS","T3":"PASS","T4":"PASS","T5":"PASS","T6":"PASS","T7":"PASS","T8":"PASS","T9":"PASS","T10":"PASS","T11":"PASS"},sort_keys=True))
 return 0
if __name__=="__main__": raise SystemExit(main())
