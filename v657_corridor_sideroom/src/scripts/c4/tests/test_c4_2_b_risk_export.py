#!/usr/bin/env python3
"""B-T1..B-T8 acceptance tests for the C4-2-B offline exporter."""
from __future__ import annotations
import argparse, csv, hashlib, json, math, os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/c4")]
import c4_2_export_risk_features as export

def require(v, m):
    if not v: raise AssertionError(m)

def worker_case(worker, root, name, start, goal, width, occ, cost):
    req = root / (name + ".txt"); ob = root / (name + ".occ"); cb = root / (name + ".cost")
    ob.write_bytes(bytes(255 if x == -1 else x for x in occ)); cb.write_bytes(bytes(cost))
    req.write_text("TAG_CH2_RISK_WORKER_V1\nOCC 5 5 1 0 0 0\nCOST 5 5 1 0 0 0\n"
                   f"RISK {width:.17g} 65 0.40000000000000002 0.20000000000000001 0.40000000000000002\n"
                   f"EDGE_COUNT 1\nEDGE 1 2 {start[0]:.17g} {start[1]:.17g} {goal[0]:.17g} {goal[1]:.17g}\n")
    cp = subprocess.run([str(worker), str(req), str(ob), str(cb)], text=True, capture_output=True)
    require(cp.returncode == 0, cp.stderr); f = cp.stdout.splitlines()[1].split()
    return {"status": f[3], "cells": f[13], "occ": f[7], "unk": f[8], "coverage": f[10],
            "cost": f[11], "risk": f[12], "reason": f[14], "raw": cp.stdout}

def production_case(worker, root, name, start, goal, width, occ, cost):
    ob=root/(name+".prod.occ"); cb=root/(name+".prod.cost"); req=root/(name+".prod.request")
    ob.write_bytes(bytes(255 if x == -1 else x for x in occ)); cb.write_bytes(bytes(cost))
    geometry={"width":5,"height":5,"resolution":1.0,"origin_x":0.0,"origin_y":0.0,"origin_yaw":0.0}
    binding={"policy":"ORIGINAL_FROZEN_INPUT","occupancy_source":str(ob),"costmap_source":str(cb),
             "occupancy_geometry":geometry,"costmap_geometry":geometry,"occupancy_content_id":"o"*64,
             "costmap_content_id":"c"*64}
    relation={"source_node_id":1,"target_node_id":2,"relation_identity":"r"*64,
              "requested_start":{"x":start[0],"y":start[1]},"requested_goal":{"x":goal[0],"y":goal[1]}}
    pf={"problem_id":"p"*64,"reference_context_id":"x"*64,"reference_matrix_id":"m"*64,
        "legal_relation_count":1}
    config={"corridor_half_width_m":width,"occupied_threshold":65,"risk_weight_occupied":.4,
            "risk_weight_unknown":.2,"risk_weight_navigation_cost":.4}
    config_id=export.risk_configuration(config)[1]; implementation="1"*40
    export.make_request(req,binding,config,[relation])
    computed,_=export.run_worker(worker,req,binding,[relation])
    rows=export.build_csv_rows(pf,binding,[relation],computed,config,config_id,implementation)
    csv_path=root/(name+".prod.csv"); export.write_csv(csv_path,rows)
    require(export.validate_export_csv(csv_path,pf,binding,[relation],config,config_id,implementation)["status"]=="PASS",
            "production CSV validation failed")
    return computed[0],rows[0],csv_path,pf,binding,[relation],config_id,implementation

def cli(args, output, worker, extra=()):
    command = [sys.executable, str(ROOT / "scripts/c4/c4_2_export_risk_features.py"),
        "--problem", str(args.problem), "--context", str(args.context), "--dataset", str(args.dataset),
        "--qualification", str(args.qualification), "--output", str(output), "--algorithm-repo", str(ROOT),
        "--worker", str(worker), "--problem-id", args.problem_id, "--reference-context-id", args.reference_context_id,
        "--reference-matrix-id", args.reference_matrix_id, "--batch-id", args.batch_id,
        "--risk-implementation-sha", args.risk_implementation_sha, "--full-evidence-root", str(args.full_evidence_root),
        "--probe", str(args.probe), "--build-command", args.build_command, *extra]
    return subprocess.run(command, text=True, capture_output=True)

def read_csv(path):
    with path.open(newline="", encoding="utf-8") as f: return list(csv.DictReader(f))

def main():
    p=argparse.ArgumentParser()
    for n in ("problem","context","dataset","qualification","worker","full-evidence-root","probe"): p.add_argument("--"+n,type=Path,required=True)
    for n in ("problem-id","reference-context-id","reference-matrix-id","batch-id","risk-implementation-sha","build-command"): p.add_argument("--"+n,required=True)
    a=p.parse_args(); matrix={}
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c4_2_b_test_") as td:
        t=Path(td)
        base={"corridor_half_width_m":.5,"occupied_threshold":65,"risk_weight_occupied":.4,
              "risk_weight_unknown":.2,"risk_weight_navigation_cost":.4}
        payload, ident=export.risk_configuration(base)
        require(export.risk_configuration(dict(reversed(list(base.items()))))[1]==ident,"order changed id")
        for k in ("corridor_half_width_m","risk_weight_occupied"):
            changed=dict(base); changed[k]+=0.01
            if k.startswith("risk_weight"): changed["risk_weight_navigation_cost"]-=0.01
            require(export.risk_configuration(changed)[1]!=ident,"change not reflected")
        for bad in ({**base,"corridor_half_width_m":0.0},{**base,"risk_weight_occupied":-1.0},
                    {**base,"risk_weight_unknown":math.inf},{**base,"occupied_threshold":101}):
            try: export.risk_configuration(bad); raise AssertionError("invalid config accepted")
            except ValueError: pass
        zero={**base,"risk_weight_occupied":0.0,"risk_weight_navigation_cost":0.8}
        require(export.risk_configuration({**zero,"risk_weight_occupied":-0.0})[1] ==
                export.risk_configuration(zero)[1], "signed zero mismatch")
        matrix["B-T1"]="PASS"

        occ=[0]*25; cost=[0]*25
        for i,v in zip((11,12,13),(80,-1,20)): occ[i]=v
        for i,v in zip((11,12,13),(0,127,254)): cost[i]=v
        valid=worker_case(a.worker,t,"valid",(1.5,2.5),(3.5,2.5),.1,occ,cost)
        require(valid["status"]=="VALID" and abs(float(valid["occ"])-1/3)<1e-12 and
                abs(float(valid["unk"])-1/3)<1e-12 and abs(float(valid["cost"])-.5)<1e-12 and
                abs(float(valid["risk"])-.4)<1e-12,"worker numerical mismatch")
        novalid=worker_case(a.worker,t,"novalid",(1.5,2.5),(3.5,2.5),.1,occ,[255]*25)
        require(novalid["status"]=="NO_VALID_COST" and novalid["risk"]=="-" and novalid["cost"]=="-", "255 rule failed")
        matrix["B-T2"]="PASS"

        truncated_prod=production_case(a.worker,t,"p_truncated",(.5,2.5),(3.5,2.5),.6,occ,cost)
        tr=truncated_prod[1]
        require(tr["feature_status"]=="TRUNCATED" and tr["occupied_cell_count"]=="" and
                tr["unknown_cell_count"]=="" and tr["occupied_ratio"]=="" and tr["unknown_ratio"]=="" and
                tr["cost_exposure"]=="" and tr["risk_score"]=="" and tr["failure_reason"],"P-T1 fields")
        matrix["P-T1"]="PASS"
        empty_prod=production_case(a.worker,t,"p_empty",(1.1,1.1),(1.1,1.1),.01,occ,cost)
        er=empty_prod[1]
        require(er["feature_status"]=="EMPTY_CORRIDOR" and er["corridor_cell_count"]==0 and
                er["occupied_cell_count"]=="" and er["unknown_cell_count"]=="" and
                er["valid_cost_sample_count"]==0 and er["risk_score"]=="" and er["failure_reason"],"P-T2 fields")
        matrix["P-T2"]="PASS"
        no_prod=production_case(a.worker,t,"p_no_cost",(1.5,2.5),(3.5,2.5),.1,occ,[255]*25)
        nr=no_prod[1]
        require(nr["feature_status"]=="NO_VALID_COST" and nr["occupied_cell_count"]==1 and
                nr["unknown_cell_count"]==1 and nr["occupied_ratio"]!="" and nr["unknown_ratio"]!="" and
                nr["valid_cost_sample_count"]==0 and float(nr["cost_sample_coverage"])==0 and
                nr["cost_exposure"]=="" and nr["risk_score"]=="","P-T3 fields")
        matrix["P-T3"]="PASS"
        zero_prod=production_case(a.worker,t,"p_zero",(1.5,2.5),(3.5,2.5),.1,[0]*25,[0]*25)
        zr=zero_prod[1]
        require(zr["feature_status"]=="VALID" and zr["occupied_cell_count"]==0 and
                zr["unknown_cell_count"]==0 and float(zr["occupied_ratio"])==0 and
                float(zr["unknown_ratio"])==0 and float(zr["cost_exposure"])==0 and
                float(zr["risk_score"])==0,"P-T4 zero preservation")
        matrix["P-T4"]="PASS"

        _,valid_row,_,vpf,vbinding,vrelations,vcid,vimpl=zero_prod
        vconfig={"corridor_half_width_m":.1,"occupied_threshold":65,"risk_weight_occupied":.4,
                 "risk_weight_unknown":.2,"risk_weight_navigation_cost":.4}
        invalid=[]
        def variant(**updates):
            row=dict(valid_row); row.update(updates); return [row]
        invalid += [variant(risk_score=""), variant(feature_status="TRUNCATED",occupied_cell_count=0,
                    unknown_cell_count="",occupied_ratio="",unknown_ratio="",valid_cost_sample_count=0,
                    cost_sample_coverage="",cost_exposure="",risk_score="",failure_reason="bad"),
                    variant(risk_score="nan"),variant(risk_score="1.1"),variant(occupied_cell_count=4,
                    corridor_cell_count=3),variant(occupied_cell_count=2,unknown_cell_count=2,corridor_cell_count=3),
                    variant(occupied_cell_count="-1"),variant(feature_status="NO_VALID_COST",valid_cost_sample_count=0,
                    cost_sample_coverage="0",cost_exposure="0",risk_score="",failure_reason="bad"),
                    [],variant(costmap_content_id="z"*64)]
        duplicate=[dict(valid_row),dict(valid_row)]
        for index,rows in enumerate(invalid+[duplicate]):
            path=t/f"invalid_{index}.csv"; export.write_csv(path,rows)
            try: export.validate_export_csv(path,vpf,vbinding,vrelations,vconfig,vcid,vimpl); raise AssertionError("invalid CSV accepted")
            except ValueError: pass
        fake=t/"semantic_bad_worker"
        fake.write_text("#!/bin/sh\nprintf '%s\\n' 'TAG_CH2_RISK_RESULT_V1' "
                        "'RESULT 0 1 VALID 1 2 0 0 0 1 1 0 0 0 -' "
                        "'RESULT 0 2 VALID 1 2 0 0 0 1 1 0 0 0 -' "
                        "'RESULT 1 2 VALID 1 2 0 0 0 1 1 0 0 0 -' "
                        "'RESULT 2 1 VALID 1 2 0 0 0 1 1 0 0 0 -'\n")
        fake.chmod(0o755); bad_target=t/"semantic_bad_publish"
        require(cli(a,bad_target,fake).returncode!=0 and not bad_target.exists(),"invalid CSV was published")
        matrix["P-T5"]="PASS"

        out1=t/"export1"; cp=cli(a,out1,a.worker); require(cp.returncode==0,cp.stderr)
        rows_a,rows_b=read_csv(out1/"risk_features_A.csv"),read_csv(out1/"risk_features_B.csv")
        require(len(rows_a)==len(rows_b)==4,"M2 row count")
        require([(r["source_node_id"],r["target_node_id"]) for r in rows_a]==[("0","1"),("0","2"),("1","2"),("2","1")],"order")
        require({r["risk_configuration_id"] for r in rows_a+rows_b}=={ident},"config binding")
        require({r["costmap_content_id"] for r in rows_a}!={r["costmap_content_id"] for r in rows_b},"A/B cost binding")
        matrix["B-T3"]="PASS"
        require(hashlib.sha256((out1/"risk_features_A.csv").read_bytes()).hexdigest()==
                "e000690494adaaf8e366e623b67da7c2d6d3458d743f00505c0014a7135d2fea" and
                hashlib.sha256((out1/"risk_features_B.csv").read_bytes()).hexdigest()==
                "9580aaf127be997069136c4e9c80c088a6b3a63dfbd9a0b92a49c7b2ac657054","historical CSV changed")
        matrix["P-T6"]="PASS"
        summary=json.loads((out1/"risk_export_validation_summary.json").read_text())
        for policy in ("risk_A","risk_B"):
            d={(x["source_node_id"],x["target_node_id"]):x for x in summary["relation_diagnostics"][policy]}
            keys=("corridor_cell_indices_sha256","valid_cost_sample_count","occupied_ratio","unknown_ratio",
                  "cost_sample_coverage","cost_exposure","risk_score","feature_status")
            require(tuple(d[(1,2)][k] for k in keys)==tuple(d[(2,1)][k] for k in keys),"directional features differ")
        matrix["B-T4"]="PASS"

        truncated=worker_case(a.worker,t,"truncated",(.5,2.5),(3.5,2.5),.6,occ,cost)
        empty=worker_case(a.worker,t,"empty",(1.1,1.1),(1.1,1.1),.01,occ,cost)
        require(truncated["status"]=="TRUNCATED" and empty["status"]=="EMPTY_CORRIDOR" and
                novalid["status"]=="NO_VALID_COST","invalid states")
        wrong=cli(a,t/"wrong",a.worker,("--problem-id","0"*64)); require(wrong.returncode!=0 and not (t/"wrong").exists(),"wrong id published")
        matrix["B-T5"]="PASS"
        manifest=json.loads((out1/"risk_export_manifest.json").read_text())
        require(manifest["risk_A"]["policy"]=="ORIGINAL_FROZEN_INPUT" and manifest["risk_B"]["policy"]=="CONTROLLED_INPUT_VARIANT", "policy labels")
        require(all(x["uses_requested_endpoints"] and not x["uses_reference_cost"] and not x["uses_planned_path"] for x in summary["request_contract"].values()),"forbidden worker input")
        matrix["B-T6"]="PASS"

        out2=t/"export2"; require(cli(a,out2,a.worker).returncode==0,"second export failed")
        for n in ("risk_features_A.csv","risk_features_B.csv"):
            require((out1/n).read_bytes()==(out2/n).read_bytes(),"nondeterministic CSV")
        old={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in out1.iterdir() if p.is_file()}
        require(cli(a,out1,a.worker).returncode!=0,"overwrite accepted")
        require(old=={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in out1.iterdir() if p.is_file()},"target changed")
        require(cli(a,a.problem/"forbidden",a.worker).returncode!=0,"source output accepted")
        fake=t/"fail_worker"; fake.write_text("#!/bin/sh\nexit 9\n"); fake.chmod(0o755)
        failed=t/"failed_publication"; require(cli(a,failed,fake).returncode!=0 and not failed.exists(),"failed stage published")
        matrix["B-T7"]="PASS"

        sources=export.verify_core(ROOT,a.risk_implementation_sha)
        require(len(sources)==len(export.CORE_FILES),"core identity incomplete")
        require(manifest["worker_executable_sha256"]==hashlib.sha256(a.worker.read_bytes()).hexdigest(),"worker sha")
        matrix["B-T8"]="PASS"
        matrix["P-T7"]="PASS"
        result={"schema":"tag_ch2_c4_2_b_test_result_v1","task_id":"TAG_CH2-C4-2-B",
                "status":"PASS","tests":matrix,"risk_configuration_id":ident,
                "official_export_fixture":str(out1),"evidence_type":"SYNTHETIC_TEST_AND_HISTORICAL_REAL_DATA_OFFLINE_EXPORT"}
        print(json.dumps(result,sort_keys=True))
    return 0
if __name__=="__main__": raise SystemExit(main())
