#!/usr/bin/env python3
"""C-T1..C-T7 and P-T1..P-T6 acceptance tests for C4-2-C PATCH-1."""
from __future__ import annotations
import argparse,csv,hashlib,json,shutil,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]; sys.path.insert(0,str(ROOT/"scripts/c4"))
import c4_2_validate_risk_export as validator
def require(v,m):
    if not v: raise AssertionError(m)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def command(a,export,output):
    return [sys.executable,str(ROOT/"scripts/c4/c4_2_validate_risk_export.py"),"--export",str(export),
      "--problem",str(a.problem),"--context",str(a.context),"--dataset",str(a.dataset),
      "--qualification",str(a.qualification),"--output",str(output),"--algorithm-repo",str(ROOT),
      "--worker",str(a.worker),"--reference-audit",str(a.reference_audit),"--problem-id",a.problem_id,
      "--reference-context-id",a.reference_context_id,"--reference-matrix-id",a.reference_matrix_id,
      "--batch-id",a.batch_id,"--full-evidence-root",str(a.full_evidence_root),"--probe",str(a.probe)]
def mutate_csv(directory,field,value,update_sha=True,policy="A"):
    path=directory/f"risk_features_{policy}.csv"
    with path.open(newline="",encoding="utf-8") as s: rows=list(csv.DictReader(s))
    rows[0][field]=value
    with path.open("w",newline="",encoding="utf-8") as s:
        w=csv.DictWriter(s,fieldnames=validator.FIELDS,lineterminator="\n"); w.writeheader(); w.writerows(rows)
    if update_sha:
        m=json.loads((directory/"risk_export_manifest.json").read_text()); m[f"risk_{policy}"]["feature_file_sha256"]=sha(path)
        (directory/"risk_export_manifest.json").write_text(json.dumps(m,indent=2,sort_keys=True)+"\n")

def synthetic_case(a,directory,name,start,goal,width,cost_value=0,policy="A"):
    """Run the production audit/parser/comparison chain for one synthetic edge."""
    case=directory/name; case.mkdir()
    occupancy=case/"occupancy.bin"; costmap=case/"costmap.bin"
    occupancy.write_bytes(bytes([0])*25); costmap.write_bytes(bytes([cost_value])*25)
    geometry={"width":5,"height":5,"resolution":1.0,"origin_x":0.0,"origin_y":0.0,"origin_yaw":0.0}
    binding={"policy":policy,"occupancy_content_id":"a"*64,"costmap_content_id":"b"*64,
             "occupancy_geometry":geometry,"costmap_geometry":geometry,
             "occupancy_source":str(occupancy),"costmap_source":str(costmap)}
    config={"corridor_half_width_m":width,"occupied_threshold":50,"risk_weight_occupied":0.4,
            "risk_weight_unknown":0.2,"risk_weight_navigation_cost":0.4}
    relation={"source_node_id":0,"target_node_id":1,"relation_identity":"d"*64,
              "requested_start":{"x":start[0],"y":start[1]},
              "requested_goal":{"x":goal[0],"y":goal[1]}}
    request=case/"audit.request"; validator.audit_request(request,binding,config,[relation])
    audits=validator.run_audit(a.reference_audit,request,binding,[relation]); audit=audits[0]
    status=audit["feature_status"]
    def value(key):
        item=audit[key]
        return "" if item is None else format(item,".17g") if isinstance(item,float) else str(item)
    row={field:"" for field in validator.FIELDS}
    row.update({"schema_version":"1","problem_id":"e"*64,"reference_context_id":"f"*64,
      "reference_matrix_id":"1"*64,"risk_input_policy":policy,"source_node_id":"0","target_node_id":"1",
      "relation_identity":relation["relation_identity"],"occupancy_content_id":binding["occupancy_content_id"],
      "costmap_content_id":binding["costmap_content_id"],"risk_configuration_id":"2"*64,
      "risk_implementation_sha":"3"*40,"corridor_half_width_m":format(width,".17g"),
      "occupied_threshold":"50","corridor_cell_count":str(audit["corridor_cell_count"]),
      "occupied_cell_count":value("occupied_cell_count"),"unknown_cell_count":value("unknown_cell_count"),
      "occupied_ratio":value("occupied_ratio"),"unknown_ratio":value("unknown_ratio"),
      "valid_cost_sample_count":str(audit["valid_cost_sample_count"]),
      "cost_sample_coverage":value("cost_sample_coverage"),"cost_exposure":value("cost_exposure"),
      "risk_score":value("risk_score"),"feature_status":status,
      "failure_reason":"" if status=="VALID" else "synthetic "+status.lower()})
    csv_path=case/"features.csv"
    with csv_path.open("w",newline="",encoding="utf-8") as stream:
        writer=csv.DictWriter(stream,fieldnames=validator.FIELDS,lineterminator="\n")
        writer.writeheader(); writer.writerow(row)
    pf={"problem_id":"e"*64,"reference_context_id":"f"*64,"reference_matrix_id":"1"*64,
        "legal_relation_count":1}
    rows,_=validator.read_csv(csv_path,pf,binding,[relation],config,"2"*64,"3"*40)
    return {"case":case,"binding":binding,"config":config,"relation":relation,"request":request,
            "audit":audit,"audits":audits,"csv":csv_path,"rows":rows,
            "processed":validator.process_policy(rows,audits,policy)}

def expect_formal_failure(a,source,target,mutator,message):
    shutil.copytree(a.export,source); summary=source/"risk_export_validation_summary.json"
    value=json.loads(summary.read_text()); mutator(value); summary.write_text(json.dumps(value,indent=2,sort_keys=True)+"\n")
    cp=subprocess.run(command(a,source,target),text=True,capture_output=True)
    require(cp.returncode!=0 and not target.exists(),message)
def main():
    p=argparse.ArgumentParser()
    for n in ("export","problem","context","dataset","qualification","worker","reference-audit","full-evidence-root","probe"):p.add_argument("--"+n,type=Path,required=True)
    for n in ("problem-id","reference-context-id","reference-matrix-id","batch-id"):p.add_argument("--"+n,required=True)
    p.add_argument("--result-json",type=Path)
    a=p.parse_args(); matrix={}; before={x.name:sha(x) for x in a.export.iterdir() if x.is_file()}
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c4_2_c_test_") as td:
      t=Path(td); official=t/"official_validation"
      cp=subprocess.run(command(a,a.export,official),text=True,capture_output=True)
      require(cp.returncode==0,cp.stderr); v=json.loads((official/"risk_validation_report.json").read_text())
      q=json.loads((official/"risk_qualification.json").read_text()); audit=json.loads((official/"risk_reference_audit.json").read_text())
      require(v["problem_id"]==a.problem_id and v["reference_context_id"]==a.reference_context_id and
              v["reference_matrix_id"]==a.reference_matrix_id and v["results"]["risk_A"]["row_count"]==4 and
              v["results"]["risk_B"]["row_count"]==4,"C-T1 identity")
      matrix["C-T1"]="PASS"
      maximum=v["maximum_errors"]
      require(all(0<=maximum[k]<=validator.TOL for k in ("occupied","unknown","coverage","risk")),"C-T2 errors")
      matrix["C-T2"]="PASS"
      for policy in ("risk_A","risk_B"):
        require(len(audit["results"][policy])==4 and all(x["fast_reference_set_match"] for x in audit["results"][policy]),"C-T3 audit")
      matrix["C-T3"]="PASS"

      cases=[("risk_score","0.9",False),("risk_score","0.9",True),("occupied_cell_count","1",True),
             ("cost_sample_coverage","0.5",True),("costmap_content_id","f"*64,True),
             ("relation_identity","e"*64,True)]
      for i,(field,value,update) in enumerate(cases):
        case=t/f"tamper_{i}"; shutil.copytree(a.export,case); mutate_csv(case,field,value,update)
        target=t/f"tamper_out_{i}"; result=subprocess.run(command(a,case,target),text=True,capture_output=True)
        require(result.returncode!=0 and not target.exists(),"tamper accepted:"+field)
      case=t/"tamper_b_source"; shutil.copytree(a.export,case)
      mutate_csv(case,"costmap_content_id","a"*64,True,"B")
      target=t/"tamper_b_source_out"; result=subprocess.run(command(a,case,target),text=True,capture_output=True)
      require(result.returncode!=0 and not target.exists(),"B source tamper accepted")
      case=t/"tamper_config"; shutil.copytree(a.export,case)
      m=json.loads((case/"risk_export_manifest.json").read_text()); m["risk_configuration_id"]="d"*64
      (case/"risk_export_manifest.json").write_text(json.dumps(m,indent=2,sort_keys=True)+"\n")
      target=t/"tamper_config_out"; result=subprocess.run(command(a,case,target),text=True,capture_output=True)
      require(result.returncode!=0 and not target.exists(),"manifest config tamper accepted")
      matrix["C-T4"]="PASS"

      qp=validator.qualify_policy
      require(qp(True,True,True,True,True,["VALID"],"A")=="C4_RISK_READY_A" and
              qp(True,True,True,True,True,["VALID"],"B")=="C4_RISK_READY_B","both ready")
      require(qp(True,True,True,True,True,["VALID"],"A")=="C4_RISK_READY_A" and
              qp(True,True,True,True,True,["NO_VALID_COST"],"B")=="C4_DIAGNOSTIC_ONLY","A-only")
      require(qp(True,True,True,True,True,["TRUNCATED"],"A")=="C4_DIAGNOSTIC_ONLY" and
              qp(True,True,True,True,True,["VALID"],"B")=="C4_RISK_READY_B","B-only")
      require(qp(False,True,True,True,True,["VALID"],"A")=="SOURCE_VALIDATION_FAILED" and
              qp(True,True,True,False,True,["VALID"],"B")=="NUMERIC_VALIDATION_FAILED","failure classes")
      matrix["C-T5"]="PASS"
      require(v["l3_recheck_level"]=="STRUCTURE_VERIFIED" and
              v["full_evidence_status"]=="FULL_EVIDENCE_RECHECK_NOT_PERFORMED" and
              q["reference_qualification_changed"] is False and q["c4_dataset_granted"] is False and
              q["risk_input_qualification_only"] is True,"C-T6 level protection")
      matrix["C-T6"]="PASS"
      repeated=subprocess.run(command(a,a.export,official),text=True,capture_output=True)
      require(repeated.returncode!=0,"overwrite accepted")
      after={x.name:sha(x) for x in a.export.iterdir() if x.is_file()}
      require(before==after,"source export changed")
      matrix["C-T7"]="PASS"

      truncated=synthetic_case(a,t,"p_t1_truncated",(0.5,2.5),(3.5,2.5),0.6)
      require(truncated["audit"]["feature_status"]=="TRUNCATED" and
              truncated["processed"]["qualification"]=="C4_DIAGNOSTIC_ONLY" and
              all(v==0 for v in truncated["processed"]["reference_comparison_counts"].values()),
              "P-T1 truncated chain")
      matrix["P-T1"]="PASS"

      empty=synthetic_case(a,t,"p_t2_empty",(1.1,1.1),(1.1,1.1),0.01)
      require(empty["audit"]["feature_status"]=="EMPTY_CORRIDOR" and
              empty["audit"]["corridor_cell_count"]==0 and
              empty["processed"]["qualification"]=="C4_DIAGNOSTIC_ONLY" and
              all(v==0 for v in empty["processed"]["reference_comparison_counts"].values()),
              "P-T2 empty chain")
      matrix["P-T2"]="PASS"

      no_cost=synthetic_case(a,t,"p_t3_no_cost",(1.5,2.5),(3.5,2.5),0.1,255)
      counts=no_cost["processed"]["reference_comparison_counts"]
      require(no_cost["audit"]["feature_status"]=="NO_VALID_COST" and
              no_cost["audit"]["valid_cost_sample_count"]==0 and
              no_cost["audit"]["cost_sample_coverage"]==0 and
              no_cost["audit"]["cost_exposure"] is None and no_cost["audit"]["risk_score"] is None and
              no_cost["processed"]["qualification"]=="C4_DIAGNOSTIC_ONLY" and
              counts=={"occupied":1,"unknown":1,"coverage":1,"risk":0,"exposure":0},
              "P-T3 no-valid-cost chain")
      matrix["P-T3"]="PASS"

      valid_a=synthetic_case(a,t,"p_t4_valid_a",(1.5,2.5),(3.5,2.5),0.1,0,"A")
      valid_b=synthetic_case(a,t,"p_t4_valid_b",(1.5,2.5),(3.5,2.5),0.1,0,"B")
      no_cost_b=synthetic_case(a,t,"p_t4_no_cost_b",(1.5,2.5),(3.5,2.5),0.1,255,"B")
      invalid_a=truncated["processed"]; invalid_b=no_cost_b["processed"]
      require(valid_a["processed"]["qualification"]=="C4_RISK_READY_A" and
              valid_b["processed"]["qualification"]=="C4_RISK_READY_B" and
              invalid_a["qualification"]=="C4_DIAGNOSTIC_ONLY" and
              invalid_b["qualification"]=="C4_DIAGNOSTIC_ONLY","P-T4 actual policy chain")
      require((valid_a["processed"]["qualification"],invalid_b["qualification"])==
              ("C4_RISK_READY_A","C4_DIAGNOSTIC_ONLY") and
              (invalid_a["qualification"],valid_b["processed"]["qualification"])==
              ("C4_DIAGNOSTIC_ONLY","C4_RISK_READY_B"),"P-T4 independent policy outcomes")
      matrix["P-T4"]="PASS"

      mismatch_pairs=[(valid_a["rows"],no_cost["audits"],"VALID versus NO_VALID_COST"),
                      (truncated["rows"],valid_a["audits"],"TRUNCATED versus VALID")]
      for claimed,observed,label in mismatch_pairs:
          try: validator.process_policy(claimed,observed,"A")
          except ValueError as error: require("REFERENCE_FEATURE_STATUS_MISMATCH" in str(error),"wrong mismatch error: "+label)
          else: raise AssertionError("P-T5 status mismatch accepted: "+label)
      bad_csv=t/"p_t5_bad_csv"; shutil.copy2(no_cost["csv"],bad_csv)
      with bad_csv.open(newline="",encoding="utf-8") as stream: bad_rows=list(csv.DictReader(stream))
      bad_rows[0]["risk_score"]="0"
      with bad_csv.open("w",newline="",encoding="utf-8") as stream:
          writer=csv.DictWriter(stream,fieldnames=validator.FIELDS,lineterminator="\n"); writer.writeheader(); writer.writerows(bad_rows)
      try:
          validator.read_csv(bad_csv,{"problem_id":"e"*64,"reference_context_id":"f"*64,
            "reference_matrix_id":"1"*64,"legal_relation_count":1},no_cost["binding"],[no_cost["relation"]],
            no_cost["config"],"2"*64,"3"*40)
      except ValueError as error: require("NO_VALID_COST_STATE_INVALID" in str(error),"wrong invalid-state error")
      else: raise AssertionError("P-T5 invalid state fields accepted")
      missing_zero=t/"p_t5_missing_zero.csv"; shutil.copy2(no_cost["csv"],missing_zero)
      with missing_zero.open(newline="",encoding="utf-8") as stream: missing_rows=list(csv.DictReader(stream))
      missing_rows[0]["cost_sample_coverage"]=""
      with missing_zero.open("w",newline="",encoding="utf-8") as stream:
          writer=csv.DictWriter(stream,fieldnames=validator.FIELDS,lineterminator="\n"); writer.writeheader(); writer.writerows(missing_rows)
      try:
          validator.read_csv(missing_zero,{"problem_id":"e"*64,"reference_context_id":"f"*64,
            "reference_matrix_id":"1"*64,"legal_relation_count":1},no_cost["binding"],[no_cost["relation"]],
            no_cost["config"],"2"*64,"3"*40)
      except ValueError as error: require("NO_VALID_COST_STATE_INVALID" in str(error),"wrong missing-zero error")
      else: raise AssertionError("P-T5 valid zero replaced by missing accepted")
      mutations=[
        ("rows",lambda x:x["row_counts"].__setitem__("risk_A",999)),
        ("sha",lambda x:x["csv_sha256"].__setitem__("risk_features_A.csv","0"*64)),
        ("status",lambda x:x["relation_diagnostics"]["risk_A"][0].__setitem__("feature_status","TRUNCATED")),
        ("digest",lambda x:x["relation_diagnostics"]["risk_A"][0].__setitem__("corridor_cell_indices_sha256","0"*64))]
      for label,mutation in mutations:
          expect_formal_failure(a,t/("p_t5_summary_"+label),t/("p_t5_summary_"+label+"_out"),mutation,
                                "P-T5 summary mismatch accepted: "+label)
      matrix["P-T5"]="PASS"

      require(q["risk_A_qualification"]=="C4_RISK_READY_A" and q["risk_B_qualification"]=="C4_RISK_READY_B" and
              v["comparison_counts"]=={"occupied":8,"unknown":8,"coverage":8,"exposure":8,"risk":8} and
              before=={x.name:sha(x) for x in a.export.iterdir() if x.is_file()},"P-T6 historical compatibility")
      matrix["P-T6"]="PASS"
      result={"schema":"tag_ch2_c4_2_c_patch_1_test_result_v1","task_id":"TAG_CH2-C4-2-C-PATCH-1",
        "status":"PASS","tests":matrix,"maximum_errors":maximum,"risk_A_qualification":q["risk_A_qualification"],
        "risk_B_qualification":q["risk_B_qualification"],"evidence_record_type":"STRUCTURED_TEST_RESULT",
        "evidence_type":"SYNTHETIC_TEST_AND_HISTORICAL_REAL_DATA_OFFLINE_VALIDATION",
        "reference_audit_protocol":audit["reference_protocol"],"reference_audit_sha256":sha(a.reference_audit),
        "historical_export_sha256":before,"exit_code":0}
      if a.result_json:
          a.result_json.write_text(json.dumps(result,indent=2,sort_keys=True)+"\n",encoding="utf-8")
      print(json.dumps(result,sort_keys=True))
    return 0
if __name__=="__main__":raise SystemExit(main())
