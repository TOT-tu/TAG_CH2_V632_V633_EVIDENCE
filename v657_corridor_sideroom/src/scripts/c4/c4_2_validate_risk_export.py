#!/usr/bin/env python3
"""Independent C4-2-C validator for published A/B risk exports."""
from __future__ import annotations
import argparse, csv, hashlib, json, math, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c3"),str(ROOT/"scripts/c4"),str(ROOT/"scripts/verification")]
from c1_problem_reader import c1, read_c1_problem
from c4_2_risk_source_preflight import preflight, inventory, validate_output_path
from build_reference_dataset import fsync_directory, rename_noreplace

TASK_ID="TAG_CH2-C4-2-C"; TOL=1e-12
FILES={"risk_features_A.csv","risk_features_B.csv","risk_export_manifest.json","risk_export_validation_summary.json"}
FIELDS=["schema_version","problem_id","reference_context_id","reference_matrix_id","risk_input_policy",
"source_node_id","target_node_id","relation_identity","occupancy_content_id","costmap_content_id",
"risk_configuration_id","risk_implementation_sha","corridor_half_width_m","occupied_threshold",
"corridor_cell_count","occupied_cell_count","unknown_cell_count","occupied_ratio","unknown_ratio",
"valid_cost_sample_count","cost_sample_coverage","cost_exposure","risk_score","feature_status","failure_reason"]
HEX64=re.compile(r"[0-9a-f]{64}\Z"); HEX40=re.compile(r"[0-9a-f]{40}\Z"); UINT=re.compile(r"0|[1-9][0-9]*\Z")

def require(v,m):
    if not v: raise ValueError(m)
def digest(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def strict_json(path):
    path=Path(path); require(path.is_file() and not path.is_symlink(),"UNSAFE_OR_MISSING_FILE:"+path.name)
    def hook(pairs):
        out={}
        for k,v in pairs: require(k not in out,"DUPLICATE_JSON_KEY:"+k); out[k]=v
        return out
    return json.loads(path.read_text(encoding="utf-8"),object_pairs_hook=hook,
                      parse_constant=lambda v: (_ for _ in ()).throw(ValueError("NONFINITE_JSON:"+v)))
def uint(value,field): require(isinstance(value,str) and UINT.fullmatch(value),"INVALID_UINT:"+field); return int(value)
def optional_uint(value,field): return None if value=="" else uint(value,field)
def unit(value,field):
    if value=="": return None
    try: result=float(value)
    except ValueError as e: raise ValueError("INVALID_NUMBER:"+field) from e
    require(math.isfinite(result) and 0<=result<=1,"NUMBER_OUT_OF_RANGE:"+field); return result
def close(a,b): return abs(a-b)<=TOL

def risk_config(problem):
    v=problem.loaded["configuration"]["values"]
    payload={"schema":"tag_ch2_risk_configuration_v1","corridor_half_width_m":float(v["corridor_half_width_m"]),
             "occupied_threshold":int(v["occupied_threshold"]),"risk_weight_occupied":float(v["risk_weight_occupied"]),
             "risk_weight_unknown":float(v["risk_weight_unknown"]),
             "risk_weight_navigation_cost":float(v["risk_weight_navigation_cost"])}
    values=[payload[k] for k in ("corridor_half_width_m","risk_weight_occupied","risk_weight_unknown","risk_weight_navigation_cost")]
    require(all(math.isfinite(x) for x in values) and values[0]>0 and all(x>=0 for x in values[1:]) and
            abs(sum(values[1:])-1)<=TOL and 0<=payload["occupied_threshold"]<=100,"INVALID_FROZEN_RISK_CONFIG")
    return payload,c1.sha(c1.encoded(c1.canonical(payload)))

def read_csv(path, pf, binding, relations, config, config_id, implementation):
    path=Path(path); require(path.is_file() and not path.is_symlink(),"UNSAFE_OR_MISSING_CSV")
    with path.open(newline="",encoding="utf-8") as stream:
        raw=csv.reader(stream); header=next(raw,None); values=list(raw)
    require(header==FIELDS and len(set(header or []))==len(FIELDS),"CSV_HEADER_INVALID")
    require(all(len(row)==len(FIELDS) for row in values),"CSV_COLUMN_COUNT_INVALID")
    rows=[dict(zip(FIELDS,row)) for row in values]
    require(len(rows)==len(relations)==pf["legal_relation_count"],"CSV_RELATION_COUNT_INVALID")
    seen=set(); maxima={"occupied":0.0,"unknown":0.0,"coverage":0.0,"risk":0.0}
    weights=(config["risk_weight_occupied"],config["risk_weight_unknown"],config["risk_weight_navigation_cost"])
    for row,relation in zip(rows,relations):
        edge=(uint(row["source_node_id"],"source"),uint(row["target_node_id"],"target"))
        require(edge not in seen and edge[0]!=edge[1] and edge==(relation["source_node_id"],relation["target_node_id"]),"EDGE_INVALID")
        seen.add(edge)
        expected={"schema_version":"1","problem_id":pf["problem_id"],"reference_context_id":pf["reference_context_id"],
          "reference_matrix_id":pf["reference_matrix_id"],"risk_input_policy":binding["policy"],
          "relation_identity":relation["relation_identity"],"occupancy_content_id":binding["occupancy_content_id"],
          "costmap_content_id":binding["costmap_content_id"],"risk_configuration_id":config_id,
          "risk_implementation_sha":implementation}
        require(all(row[k]==v for k,v in expected.items()),"ROW_IDENTITY_INVALID")
        require(close(float(row["corridor_half_width_m"]),config["corridor_half_width_m"]) and
                uint(row["occupied_threshold"],"threshold")==config["occupied_threshold"],"ROW_CONFIG_INVALID")
        corridor=uint(row["corridor_cell_count"],"corridor"); occ=optional_uint(row["occupied_cell_count"],"occupied")
        unk=optional_uint(row["unknown_cell_count"],"unknown"); valid=uint(row["valid_cost_sample_count"],"valid_cost")
        ro,ru,cov,exposure,risk=(unit(row[f],f) for f in ("occupied_ratio","unknown_ratio","cost_sample_coverage","cost_exposure","risk_score"))
        require(valid<=corridor,"VALID_COST_COUNT_EXCEEDS_CORRIDOR")
        status=row["feature_status"]; reason=row["failure_reason"]
        if status in ("VALID","NO_VALID_COST"):
            require(corridor>0 and occ is not None and unk is not None and occ+unk<=corridor and
                    ro is not None and ru is not None,"OCCUPANCY_FEATURE_INVALID")
            eo=occ/corridor; eu=unk/corridor
            maxima["occupied"]=max(maxima["occupied"],abs(ro-eo)); maxima["unknown"]=max(maxima["unknown"],abs(ru-eu))
            require(close(ro,eo) and close(ru,eu),"OCCUPANCY_RATIO_MISMATCH")
        if status=="VALID":
            require(valid>0 and cov is not None and exposure is not None and risk is not None and reason=="","VALID_STATE_INVALID")
            ec=valid/corridor; er=weights[0]*ro+weights[1]*ru+weights[2]*exposure
            maxima["coverage"]=max(maxima["coverage"],abs(cov-ec)); maxima["risk"]=max(maxima["risk"],abs(risk-er))
            require(close(cov,ec) and close(risk,er),"VALID_NUMERIC_MISMATCH")
        elif status=="NO_VALID_COST":
            require(valid==0 and cov==0 and exposure is None and risk is None and reason!="","NO_VALID_COST_STATE_INVALID")
        elif status=="TRUNCATED":
            require(occ is None and unk is None and ro is None and ru is None and valid==0 and cov is None and
                    exposure is None and risk is None and reason!="","TRUNCATED_STATE_INVALID")
        elif status=="EMPTY_CORRIDOR":
            require(corridor==0 and occ is None and unk is None and ro is None and ru is None and valid==0 and
                    cov is None and exposure is None and risk is None and reason!="","EMPTY_STATE_INVALID")
        else: raise ValueError("FEATURE_STATUS_INVALID")
        row["_typed"]={"corridor":corridor,"occupied":occ,"unknown":unk,"valid_cost":valid,
                       "occupied_ratio":ro,"unknown_ratio":ru,"coverage":cov,"exposure":exposure,"risk":risk}
    return rows,maxima

def verify_core(manifest, repo):
    implementation=manifest.get("risk_implementation_sha"); require(isinstance(implementation,str) and HEX40.fullmatch(implementation),"IMPLEMENTATION_SHA_INVALID")
    sources=manifest.get("risk_core_source_sha256"); require(isinstance(sources,dict) and len(sources)>=12,"CORE_SOURCE_SET_INVALID")
    required=("tag_ch2_risk_features.cpp","tag_ch2_occupancy_features.cpp","tag_ch2_cost_features.cpp","tag_ch2_fast_corridor.cpp","tag_ch2_grid_geometry.cpp")
    require(all(any(Path(name).name==item for name in sources) for item in required),"CORE_SOURCE_REQUIRED_FILE_MISSING")
    subprocess.run(["git","-C",str(repo),"cat-file","-e",implementation+"^{commit}"],check=True)
    for name,expected in sources.items():
        require(HEX64.fullmatch(expected) is not None,"CORE_SOURCE_SHA_INVALID")
        current=(repo/name).read_bytes(); committed=subprocess.check_output(["git","-C",str(repo),"show",f"{implementation}:{name}"])
        require(current==committed and hashlib.sha256(current).hexdigest()==expected,"CORE_SOURCE_BINDING_INVALID:"+name)
    return implementation

def audit_request(path,binding,config,relations):
    def f(x): require(math.isfinite(float(x)),"NONFINITE_REQUEST"); return format(float(x),".17g")
    def g(label,value): return f"{label} {value['width']} {value['height']} {f(value['resolution'])} {f(value['origin_x'])} {f(value['origin_y'])} {f(value['origin_yaw'])}"
    lines=["TAG_CH2_RISK_REFERENCE_AUDIT_V1",g("OCC",binding["occupancy_geometry"]),g("COST",binding["costmap_geometry"]),
      "RISK "+" ".join((f(config["corridor_half_width_m"]),str(config["occupied_threshold"]),f(config["risk_weight_occupied"]),f(config["risk_weight_unknown"]),f(config["risk_weight_navigation_cost"]))),f"EDGE_COUNT {len(relations)}"]
    for r in relations: lines.append(f"EDGE {r['source_node_id']} {r['target_node_id']} {f(r['requested_start']['x'])} {f(r['requested_start']['y'])} {f(r['requested_goal']['x'])} {f(r['requested_goal']['y'])}")
    path.write_text("\n".join(lines)+"\n",encoding="ascii")

def run_audit(binary,request,binding,relations):
    cp=subprocess.run([str(binary),str(request),binding["occupancy_source"],binding["costmap_source"]],text=True,capture_output=True)
    require(cp.returncode==0,"REFERENCE_AUDIT_FAILED:"+cp.stderr.strip()); lines=cp.stdout.splitlines()
    require(lines and lines[0]=="TAG_CH2_RISK_REFERENCE_RESULT_V2" and len(lines)==len(relations)+1,"REFERENCE_AUDIT_OUTPUT_INVALID")
    out=[]
    for rel,line in zip(relations,lines[1:]):
        f=line.split(); require(len(f)==15 and f[0]=="RESULT","REFERENCE_RESULT_INVALID")
        edge=(int(f[1]),int(f[2])); require(edge==(rel["source_node_id"],rel["target_node_id"]),"REFERENCE_EDGE_INVALID")
        status=f[3]; require(status in {"VALID","TRUNCATED","EMPTY_CORRIDOR","NO_VALID_COST"},"REFERENCE_STATUS_INVALID")
        require(f[4] in {"MATCH","MISMATCH"},"REFERENCE_MATCH_FLAG_INVALID")
        corridor=uint(f[5],"reference_corridor"); occupied=optional_uint("" if f[6]=="-" else f[6],"reference_occupied")
        unknown=optional_uint("" if f[7]=="-" else f[7],"reference_unknown"); valid=uint(f[8],"reference_valid_cost")
        def number(value,name):
            if value=="-": return None
            try: result=float(value)
            except ValueError as error: raise ValueError("REFERENCE_NUMBER_INVALID:"+name) from error
            require(math.isfinite(result) and 0<=result<=1,"REFERENCE_NUMBER_OUT_OF_RANGE:"+name); return result
        ro,ru,cov,exposure,risk=(number(f[i],name) for i,name in zip(range(9,14),("occupied","unknown","coverage","exposure","risk")))
        cells=[] if f[14]=="-" else [uint(x,"reference_cell_index") for x in f[14].split(",")]
        require(len(cells)==corridor and cells==sorted(set(cells)),"REFERENCE_CELL_SET_INVALID")
        if status=="VALID":
            require(corridor>0 and occupied is not None and unknown is not None and valid>0 and
                    all(x is not None for x in (ro,ru,cov,exposure,risk)),"REFERENCE_VALID_FIELDS_INVALID")
        elif status=="NO_VALID_COST":
            require(corridor>0 and occupied is not None and unknown is not None and valid==0 and cov==0 and
                    ro is not None and ru is not None and exposure is None and risk is None,"REFERENCE_NO_COST_FIELDS_INVALID")
        elif status=="TRUNCATED":
            require(occupied is None and unknown is None and valid==0 and all(x is None for x in (ro,ru,cov,exposure,risk)),
                    "REFERENCE_TRUNCATED_FIELDS_INVALID")
        else:
            require(corridor==0 and occupied is None and unknown is None and valid==0 and
                    all(x is None for x in (ro,ru,cov,exposure,risk)),"REFERENCE_EMPTY_FIELDS_INVALID")
        out.append({"source_node_id":edge[0],"target_node_id":edge[1],"feature_status":status,
          "fast_reference_set_match":f[4]=="MATCH","corridor_cell_count":corridor,
          "occupied_cell_count":occupied,"unknown_cell_count":unknown,"valid_cost_sample_count":valid,
          "occupied_ratio":ro,"unknown_ratio":ru,"cost_sample_coverage":cov,"cost_exposure":exposure,
          "risk_score":risk,"corridor_cell_indices_sha256":hashlib.sha256(",".join(map(str,cells)).encode()).hexdigest(),
          "corridor_cell_indices":cells})
    return out

def compare_audit(rows,audits):
    errors={"occupied":0.0,"unknown":0.0,"coverage":0.0,"risk":0.0,"exposure":0.0}
    comparisons={key:0 for key in errors}; details=[]
    for row,audit in zip(rows,audits):
        t=row["_typed"]; status=row["feature_status"]
        require(status==audit["feature_status"],"REFERENCE_FEATURE_STATUS_MISMATCH")
        require(audit["fast_reference_set_match"],"FAST_REFERENCE_CORRIDOR_MISMATCH")
        require((t["corridor"],t["valid_cost"])==(audit["corridor_cell_count"],audit["valid_cost_sample_count"]),
                "REFERENCE_BASE_COUNT_MISMATCH")
        def same_missing(csv_key,typed_key):
            require(t[typed_key] is None and audit[csv_key] is None,"REFERENCE_EXPECTED_MISSING_VALUE")
        def compare_value(key,csv_key,typed_key):
            actual=audit[csv_key]; claimed=t[typed_key]
            require(actual is not None and claimed is not None,"REFERENCE_VALUE_MISSING")
            errors[key]=max(errors[key],abs(actual-claimed)); comparisons[key]+=1
            require(close(actual,claimed),"REFERENCE_FLOAT_MISMATCH:"+key)
        if status in ("VALID","NO_VALID_COST"):
            require((t["occupied"],t["unknown"])==(audit["occupied_cell_count"],audit["unknown_cell_count"]),
                    "REFERENCE_OCCUPANCY_COUNT_MISMATCH")
            compare_value("occupied","occupied_ratio","occupied_ratio")
            compare_value("unknown","unknown_ratio","unknown_ratio")
        else:
            require(t["occupied"] is None and t["unknown"] is None and
                    audit["occupied_cell_count"] is None and audit["unknown_cell_count"] is None,
                    "REFERENCE_INVALID_OCCUPANCY_PRESENCE")
            same_missing("occupied_ratio","occupied_ratio"); same_missing("unknown_ratio","unknown_ratio")
        if status=="VALID":
            compare_value("coverage","cost_sample_coverage","coverage")
            compare_value("exposure","cost_exposure","exposure")
            compare_value("risk","risk_score","risk")
        elif status=="NO_VALID_COST":
            require(t["valid_cost"]==0 and t["coverage"]==0 and audit["cost_sample_coverage"]==0,
                    "REFERENCE_NO_COST_COVERAGE_INVALID")
            comparisons["coverage"]+=1
            same_missing("cost_exposure","exposure"); same_missing("risk_score","risk")
        else:
            require(t["valid_cost"]==0,"REFERENCE_INVALID_COST_COUNT")
            same_missing("cost_sample_coverage","coverage"); same_missing("cost_exposure","exposure"); same_missing("risk_score","risk")
            if status=="EMPTY_CORRIDOR": require(t["corridor"]==0,"REFERENCE_EMPTY_CORRIDOR_COUNT")
        details.append({k:v for k,v in audit.items() if k!="corridor_cell_indices"})
    return errors,comparisons,details

def qualify_policy(source_ok,file_ok,relations_ok,numeric_ok,reference_ok,statuses,policy):
    if not source_ok or not file_ok: return "SOURCE_VALIDATION_FAILED"
    if not relations_ok or not numeric_ok or not reference_ok: return "NUMERIC_VALIDATION_FAILED"
    if any(s!="VALID" for s in statuses): return "C4_DIAGNOSTIC_ONLY"
    return "C4_RISK_READY_A" if policy=="A" else "C4_RISK_READY_B"

def process_policy(rows,audits,policy):
    errors,comparisons,details=compare_audit(rows,audits)
    statuses=[row["feature_status"] for row in rows]
    qualification=qualify_policy(True,True,True,True,True,statuses,policy)
    invalid=[{"source_node_id":row["source_node_id"],"target_node_id":row["target_node_id"],
              "feature_status":row["feature_status"],"failure_reason":row["failure_reason"]}
             for row in rows if row["feature_status"]!="VALID"]
    return {"qualification":qualification,"reference_max_errors":errors,
            "reference_comparison_counts":comparisons,"reference_details":details,
            "invalid_relations":invalid}

def validate_summary(summary,export_dir,rows_by_label,audits_by_label,relations):
    require(summary.get("status")=="PASS","SUMMARY_STATUS_INVALID")
    require(summary.get("row_counts")=={label:len(rows_by_label[label]) for label in ("risk_A","risk_B")},
            "SUMMARY_ROW_COUNTS_INVALID")
    expected_sha={name:digest(export_dir/name) for name in ("risk_features_A.csv","risk_features_B.csv")}
    require(summary.get("csv_sha256")==expected_sha,"SUMMARY_CSV_SHA_INVALID")
    requests=summary.get("request_contract"); require(isinstance(requests,dict) and set(requests)=={"risk_A","risk_B"},"SUMMARY_REQUEST_SET_INVALID")
    for contract in requests.values():
        require(contract.get("protocol")=="TAG_CH2_RISK_WORKER_V1" and
                contract.get("uses_requested_endpoints") is True and contract.get("uses_reference_cost") is False and
                contract.get("uses_planned_path") is False and HEX64.fullmatch(contract.get("sha256", "")) and
                HEX64.fullmatch(contract.get("worker_stdout_sha256", "")),"SUMMARY_REQUEST_CONTRACT_INVALID")
    diagnostics=summary.get("relation_diagnostics")
    require(isinstance(diagnostics,dict) and set(diagnostics)=={"risk_A","risk_B"},"SUMMARY_DIAGNOSTIC_SET_INVALID")
    for label in ("risk_A","risk_B"):
        values=diagnostics[label]; require(isinstance(values,list) and len(values)==len(relations),"SUMMARY_DIAGNOSTIC_COUNT_INVALID")
        for item,row,audit,relation in zip(values,rows_by_label[label],audits_by_label[label],relations):
            require(type(item.get("source_node_id")) is int and type(item.get("target_node_id")) is int and
                    type(item.get("valid_cost_sample_count")) is int and isinstance(item.get("feature_status"),str) and
                    isinstance(item.get("corridor_cell_indices_sha256"),str) and
                    (item.get("source_node_id"),item.get("target_node_id"))==
                    (relation["source_node_id"],relation["target_node_id"]) and
                    item.get("feature_status")==row["feature_status"] and
                    item.get("valid_cost_sample_count")==row["_typed"]["valid_cost"] and
                    item.get("corridor_cell_indices_sha256")==audit["corridor_cell_indices_sha256"],
                    "SUMMARY_RELATION_DIAGNOSTIC_INVALID")
            for field,typed in (("occupied_ratio","occupied_ratio"),("unknown_ratio","unknown_ratio"),
                                ("cost_sample_coverage","coverage"),("cost_exposure","exposure"),("risk_score","risk")):
                claimed=item.get(field); actual=row["_typed"][typed]
                if actual is None: require(claimed is None,"SUMMARY_EXPECTED_MISSING_VALUE:"+field)
                else:
                    require(not isinstance(claimed,bool) and isinstance(claimed,(int,float,str)) and
                            math.isfinite(float(claimed)) and
                            close(float(claimed),actual),"SUMMARY_NUMERIC_VALUE_INVALID:"+field)
    return {"status":"PASS","self_report_only_fields":["uses_requested_endpoints","uses_reference_cost","uses_planned_path"]}

def validate(args):
    export_dir=args.export.resolve(); require(export_dir.is_dir() and not export_dir.is_symlink(),"EXPORT_DIRECTORY_INVALID")
    require({p.name for p in export_dir.iterdir() if p.is_file()}==FILES,"EXPORT_FILE_SET_INVALID")
    before={str(p.resolve()):inventory(p) for p in (args.problem,args.context,args.dataset,args.qualification,export_dir)}
    manifest=strict_json(export_dir/"risk_export_manifest.json")
    summary=strict_json(export_dir/"risk_export_validation_summary.json")
    pf=preflight(args); problem=read_c1_problem(args.problem)
    config,config_id=risk_config(problem); require(config_id==manifest.get("risk_configuration_id") and config==manifest.get("risk_configuration_payload"),"RISK_CONFIG_IDENTITY_INVALID")
    implementation=verify_core(manifest,args.algorithm_repo)
    require(digest(args.worker)==manifest.get("worker_executable_sha256"),"WORKER_BINARY_SHA_MISMATCH")
    require(HEX64.fullmatch(manifest.get("worker_executable_sha256", "")) is not None,"WORKER_SHA_INVALID")
    require(manifest.get("worker_protocol")=="TAG_CH2_RISK_WORKER_V1" and
            isinstance(manifest.get("worker_build_command"),str) and manifest["worker_build_command"],
            "WORKER_BUILD_EVIDENCE_INVALID")
    require(manifest.get("problem_id")==pf["problem_id"] and manifest.get("reference_context_id")==pf["reference_context_id"] and manifest.get("reference_matrix_id")==pf["reference_matrix_id"],"MANIFEST_SOURCE_IDENTITY_INVALID")
    relations=pf["directed_relation_bindings"]
    c3_manifest=strict_json(args.dataset/"reference_manifest.json")
    require(c3_manifest.get("reference_matrix_id")==pf["reference_matrix_id"] and c3_manifest.get("legal_relation_count")==len(relations),"C3_MATRIX_BINDING_INVALID")
    with (args.dataset/"edge_reference_costs.csv").open(newline="",encoding="utf-8") as s: c3rows=list(csv.DictReader(s))
    require(len(c3rows)==len(relations) and
            [(int(r["source_node_id"]),int(r["target_node_id"]),r["relation_identity"]) for r in c3rows]==
            [(r["source_node_id"],r["target_node_id"],r["relation_identity"]) for r in relations] and
            all(r["final_status"]=="SUCCESS" and r["l2_query_validity"]=="L2_QUERY_VALID" and
                math.isfinite(float(r["reference_cost"])) for r in c3rows),"C3_REFERENCE_RELATIONS_INVALID")
    results={}; all_max={"occupied":0.0,"unknown":0.0,"coverage":0.0,"exposure":0.0,"risk":0.0}
    all_counts={key:0 for key in all_max}; audit_details={}; rows_by_label={}; audits_by_label={}
    stage=Path(tempfile.mkdtemp(prefix=".c4_2_c_runtime_",dir=args.output.parent.resolve()))
    try:
      for label,filename in (("risk_A","risk_features_A.csv"),("risk_B","risk_features_B.csv")):
        binding=pf[label]; entry=manifest[label]
        require(entry.get("policy")==binding["policy"] and
                entry.get("occupancy_content_id")==binding["occupancy_content_id"] and
                entry.get("costmap_content_id")==binding["costmap_content_id"],
                "MANIFEST_POLICY_SOURCE_BINDING_INVALID")
        require(digest(export_dir/filename)==entry["feature_file_sha256"],"CSV_MANIFEST_SHA_MISMATCH")
        rows,maxima=read_csv(export_dir/filename,pf,binding,relations,config,config_id,implementation)
        require(entry["row_count"]==len(rows) and entry["status_counts"]=={s:sum(r["feature_status"]==s for r in rows) for s in ("VALID","TRUNCATED","EMPTY_CORRIDOR","NO_VALID_COST")},"MANIFEST_STATUS_COUNT_INVALID")
        request=stage/(label+".request"); audit_request(request,binding,config,relations)
        audits=run_audit(args.reference_audit,request,binding,relations)
        processed=process_policy(rows,audits,label[-1])
        results[label]={"status":"PASS","qualification":processed["qualification"],"row_count":len(rows),"csv_sha256":digest(export_dir/filename),
          "source_binding":{k:binding[k] for k in ("policy","occupancy_content_id","costmap_content_id","occupancy_raw_sha256","costmap_raw_sha256")},
          "numeric_max_errors":maxima,"reference_max_errors":processed["reference_max_errors"],
          "reference_comparison_counts":processed["reference_comparison_counts"],
          "invalid_relations":processed["invalid_relations"],"status_counts":entry["status_counts"]}
        audit_details[label]=processed["reference_details"]
        rows_by_label[label]=rows; audits_by_label[label]=audits
        for k in all_max:
            all_max[k]=max(all_max[k],maxima.get(k,0.0),processed["reference_max_errors"][k])
            all_counts[k]+=processed["reference_comparison_counts"][k]
      summary_validation=validate_summary(summary,export_dir,rows_by_label,audits_by_label,relations)
      after={str(p.resolve()):inventory(p) for p in (args.problem,args.context,args.dataset,args.qualification,export_dir)}
      require(before==after,"SOURCE_CHANGED_DURING_VALIDATION")
      validation={"schema":"tag_ch2_c4_2_c_validation_v1","task_id":TASK_ID,"status":"PASS","input_export":str(export_dir),
        "input_file_sha256":{name:digest(export_dir/name) for name in sorted(FILES)},"problem_id":pf["problem_id"],
        "reference_context_id":pf["reference_context_id"],"reference_matrix_id":pf["reference_matrix_id"],
        "risk_configuration_id":config_id,"risk_implementation_sha":implementation,"results":results,
        "maximum_errors":all_max,"comparison_counts":all_counts,"export_summary_validation":summary_validation,
        "l3_recheck_level":pf["l3_qualification"]["l3_recheck_level"],
        "full_evidence_status":pf["l3_qualification"]["full_evidence_status"],"source_unchanged":True,
        "reference_qualification_changed":False,"validator_source_sha256":digest(Path(__file__))}
      audit={"schema":"tag_ch2_c4_2_c_reference_audit_v2","status":"PASS","reference_protocol":"TAG_CH2_RISK_REFERENCE_RESULT_V2","reference_algorithm":"generate_corridor_bruteforce",
        "accelerated_cross_check":"generate_corridor_fast exact cell-set comparison","cost_mapping":"compute_navigation_cost_exposure reused",
        "reference_audit_executable_sha256":digest(args.reference_audit),"results":audit_details}
      qualification={"schema":"tag_ch2_c4_2_c_qualification_v1","task_id":TASK_ID,"status":"PASS",
        "input_file_sha256":validation["input_file_sha256"],"risk_A_qualification":results["risk_A"]["qualification"],
        "risk_B_qualification":results["risk_B"]["qualification"],"risk_input_qualification_only":True,
        "reference_qualification_changed":False,"l3_recheck_level":validation["l3_recheck_level"],
        "full_evidence_status":validation["full_evidence_status"],"c4_dataset_granted":False,
        "validator_source_sha256":validation["validator_source_sha256"],
        "reference_audit_source_sha256":digest(ROOT/"src/tag_ch2_path_refinement/tools/tag_ch2_risk_reference_audit.cpp")}
      return validation,audit,qualification
    finally: shutil.rmtree(stage,ignore_errors=True)

def save(path,value):
    path.write_text(json.dumps(value,indent=2,sort_keys=True,ensure_ascii=False,allow_nan=False)+"\n",encoding="utf-8")
    with path.open("rb") as s: os.fsync(s.fileno())
def parser():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("export","problem","context","dataset","qualification","output","algorithm-repo","worker","reference-audit"): p.add_argument("--"+n,type=Path,required=True)
    for n in ("problem-id","reference-context-id","reference-matrix-id","batch-id"): p.add_argument("--"+n,required=True)
    p.add_argument("--full-evidence-root",type=Path); p.add_argument("--probe",type=Path)
    return p
def main(argv=None):
    args=parser().parse_args(argv); protected=(args.export,args.problem,args.context,args.dataset,args.qualification)
    target=validate_output_path(args.output,protected); target.parent.mkdir(parents=True,exist_ok=True)
    validation,audit,qualification=validate(args)
    stage=Path(tempfile.mkdtemp(prefix=".c4_2_c_publish_",dir=target.parent))
    try:
        save(stage/"risk_validation_report.json",validation); save(stage/"risk_reference_audit.json",audit); save(stage/"risk_qualification.json",qualification)
        fsync_directory(stage); rename_noreplace(stage,target); fsync_directory(target.parent)
        for name in ("risk_validation_report.json","risk_reference_audit.json","risk_qualification.json"):
            require(strict_json(target/name).get("status")=="PASS","PUBLISHED_ARTIFACT_INVALID:"+name)
    finally:
        if stage.exists(): shutil.rmtree(stage)
    print(json.dumps({"status":"PASS","output":str(target),"risk_A_qualification":qualification["risk_A_qualification"],"risk_B_qualification":qualification["risk_B_qualification"]},sort_keys=True)); return 0
if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as error: print(json.dumps({"status":"FAIL","error":str(error)},sort_keys=True),file=sys.stderr); raise SystemExit(1)
