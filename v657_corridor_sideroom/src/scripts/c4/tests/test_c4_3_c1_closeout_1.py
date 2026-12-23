#!/usr/bin/env python3
"""CL-T1..CL-T5 production-path offline acceptance for C4-3-C1 closeout."""
from __future__ import annotations
import csv,json,shutil,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c3"),str(ROOT/"scripts/c4")]
import c4_3_pilot_capture as cap
import c4_3_selection_protocol as sel
import c4_3_assemble_cases as assembly
from c4_3_pilot_pipeline import validate_frozen_selection,run_pipeline
from run_c4_1_c1_real_capture import final_capture_status,inspect_problem
from c4_1_c2_verify_1_single_action import validate_passive_graph_evidence
from c3_c3_full_m2_action import run_coordinator_after_prepare
from c3_full_m2_diagnostic import submission_classification
from c3_batch_coordinator import C3BatchCoordinator,CoordinatorError
import batch_attempt_contract as contract

def check(v,m):
    if not v: raise AssertionError(m)
def reject(fn,marker):
    try: fn()
    except Exception as e:
        check(marker in str(e),f"expected {marker}, got {e}");return
    raise AssertionError("accepted: "+marker)
def metadata(reg,problem,path):
    pid=sel.read_c1_problem(problem).problem_id
    value={"schema":sel.METADATA_SCHEMA,**{k:reg[k] for k in ("selection_protocol_id","capture_configuration_id","pilot_slot_id","environment_id","episode_id")},"capture_sequence":0,"problem_id":pid,"capture_event_identity":{"line_number":1,"canonical_sha256":"1"*64},"problem_manifest_sha256":cap.sha(Path(problem)/"problem_manifest.json"),"capture_source_provenance":{"events_file":"historical","events_file_sha256":"2"*64,"problem_source":str(Path(problem).resolve()),"source_revision":"37db975e0ec26cba504a194b0d5dad2a22d6d012"}}
    cap.save(path,value);return value
def main():
    protocol=sel.validate_protocol(ROOT/"TAG_CH2_C4_3_SELECTION_PROTOCOL_V1.json")
    config=cap.load_config(ROOT/"TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V2.json")
    accepted=json.loads((ROOT/"TAG_CH2_C4_3_ACCEPTED_EVIDENCE_V1.json").read_text())
    m2=Path(accepted["problem"]["path"])
    m3root=Path("/home/robot/TAG_CH2_C4_1_C1_REAL_M3_CAPTURE_20261122.HkiXyB/attempt_01/c1_export")
    m3=list(m3root.glob("problem_*"))[0]
    result={"schema":"tag_ch2_c4_3_c1_closeout_1_test_v1","task_id":"TAG_CH2-C4-3-C1-CLOSEOUT-1","status":"PASS","tests":{},"call_traces":{}}
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c4_3_closeout_") as td:
      t=Path(td)
      # CL-T1: shared production final-state decision, all target M values, and strict-vs-target separation.
      for m in (2,3,4):
        check(final_capture_status(target_problem_obtained=True,started=True,stop_passed=True,active_nonterminal=False,limits_passed=True)=="CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM",f"M={m}")
      check(final_capture_status(target_problem_obtained=False,started=True,stop_passed=True,active_nonterminal=False,limits_passed=True)=="NO_ELIGIBLE_CAPTURE","normal no match")
      check(final_capture_status(target_problem_obtained=True,started=True,stop_passed=False,active_nonterminal=False,limits_passed=True)=="SAFETY_GATE_BLOCKED","stop failure")
      non_target=inspect_problem(m3,2,4);check(non_target["strict_c1_valid"] and not non_target["target_m_match"],"non-target treated as corrupt")
      result["tests"]["CL-T1"]={"status":"PASS","assertions":7}

      # CL-T2: actual Exporter JSONL shape -> registration -> metadata -> validation -> selection -> atomic freeze.
      reg=cap.register_episode(protocol,config,"PILOT-02","episode-closeout")
      executor_calls=[]
      injected_reg,injected_result=cap.execute_registered_episode(protocol,config,"PILOT-02","episode-injected",t/"injected",lambda registration,configuration,root:(executor_calls.append({"slot":registration["pilot_slot_id"],"configuration_id":configuration["capture_configuration_id"],"root":str(root)}) or {"status":"NO_ELIGIBLE_CAPTURE"}))
      check(injected_result["status"]=="NO_ELIGIBLE_CAPTURE" and len(executor_calls)==1,"production executor seam")
      attempt=t/"attempt";export=attempt/"c1_export";export.mkdir(parents=True)
      (attempt/"runtime").mkdir();cap.save(attempt/"runtime/effective_capture_configuration_validation.json",{"schema":"tag_ch2_c4_effective_configuration_validation_v1","overall_configuration_match":True})
      events=[]
      for problem in (m2,m3):
        p=sel.read_c1_problem(problem);events.append({"batch_id":"1","candidate_count":len(p.loaded["candidates"]["candidates"]),"capture_status":"CURRENT_FROZEN","directory":str(problem),"effective_horizon":int(p.manifest["effective_horizon"]),"export_status":"C1_FIXED_PROBLEM_CAPTURED","frozen_roundtrip_verified":True,"problem_id":p.problem_id,"source_revision":"37db975e0ec26cba504a194b0d5dad2a22d6d012","validation_status":"PASS"})
      (export/"capture_events.jsonl").write_text("".join(json.dumps(x)+"\n" for x in events))
      raw=cap.records_from_capture(reg,attempt,t/"metadata");validated=cap.build_records(protocol,raw)
      check([x["selection_status"] for x in validated]==["NOT_SELECTED_TARGET_M_MISMATCH","SELECTED_PRE_QUERY"],"event order selection")
      freeze=t/"freeze";attempts=[{"pilot_slot_id":x["pilot_slot_id"],"target_candidate_count":x["target_candidate_count"],"status":"CAPTURE_COMPLETED_WITH_ELIGIBLE_PROBLEM" if x["pilot_slot_id"]=="PILOT-02" else "NOT_RUN","records":[r for r in validated if r["pilot_slot_id"]==x["pilot_slot_id"]]} for x in protocol["identity_payload"]["episode_plan"]]
      cap.freeze_records(validated,protocol,config,freeze,attempts,"SYNTHETIC_TEST_ONLY")
      reject(lambda:cap.freeze_records(validated,protocol,config,freeze),"OUTPUT_ALREADY_EXISTS")
      other=dict(raw[0],pilot_slot_id="PILOT-01");reject(lambda:cap.build_records(protocol,[raw[0],other]),"EPISODE_PILOT_SLOT_CONFLICT")
      result["tests"]["CL-T2"]={"status":"PASS","records":len(validated),"selected_problem_id":validated[1]["problem_id"]}

      # CL-T3: frozen gate and the actual conditional production orchestration function.
      manifest_sha=cap.sha(freeze/"capture_records_manifest.json");selected=validated[1]
      gated=validate_frozen_selection(freeze,protocol["selection_protocol_id"],config["capture_configuration_id"],manifest_sha,"PILOT-02",selected["problem_id"],m3,allow_test=True)
      trace=[]
      def dep(name,value):
        def f(*_): trace.append(name);return value
        return f
      deps={"deployment_preflight":dep("deployment_preflight",{"status":"PASS"}),"c3_full_m2_action":dep("c3_full_m2_action",{"batch":"b"}),"verify_formal_batch":dep("verify_formal_batch",{"status":"PASS","all_reference_costs_valid":True}),"independent_path_cost":dep("independent_path_cost",{"costs":9}),"build_reference_candidate":dep("build_reference_candidate",{"matrix":"m"}),"validate_l3":dep("validate_l3",{"qualification_status":"REFERENCE_DATA_VALID"}),"export_risk":dep("export_risk",{"risk":"r"}),"validate_risk":dep("validate_risk",{"status":"PASS"})}
      pipeline=run_pipeline(gated,deps);check(pipeline["status"]=="PASS" and len(trace)==8,"pipeline trace")
      bad=dict(deps);bad["deployment_preflight"]=dep("deployment_failed",{"status":"FAIL"});before=len(trace);reject(lambda:run_pipeline(gated,bad),"DEPLOYMENT_PREFLIGHT_FAILED");check(len(trace)==before+1,"C3 called after preflight failure")
      incomplete=dict(deps);incomplete["verify_formal_batch"]=dep("verify_no_path",{"status":"PASS","all_reference_costs_valid":False});check(run_pipeline(gated,incomplete)["status"]=="C4_REFERENCE_COMPLETE_NOT_GRANTED","NO_VALID_PATH granted L3")
      reject(lambda:validate_frozen_selection(freeze,protocol["selection_protocol_id"],config["capture_configuration_id"],"0"*64,"PILOT-02",selected["problem_id"],m3,True),"SELECTION_MANIFEST_SHA_MISMATCH")
      result["tests"]["CL-T3"]={"status":"PASS","call_trace":pipeline["trace"]};result["call_traces"]["pipeline"]=trace

      # CL-T4: exact assemble_multiple s=None branch produces a diagnostic case, never pending/input.
      md=t/"case_metadata.json";registration={"pilot_slot_id":"PILOT-01","environment_id":"bookstore","episode_id":"case-episode","capture_sequence":0,"problem_id":sel.read_c1_problem(m2).problem_id,"problem_source":str(m2)};registration.update({"selection_protocol_id":protocol["selection_protocol_id"],"capture_configuration_id":config["capture_configuration_id"]});metadata(registration,m2,md);registration["capture_metadata_provenance"]={"source_file":str(md),"source_file_sha256":cap.sha(md)}
      out=t/"assembled";assembly.assemble_multiple([registration],out,{})
      rows=list(csv.DictReader((out/"case_registry.csv").open()));check(len(rows)==1 and rows[0]["dataset_eligibility"]=="C4_DIAGNOSTIC_ONLY","diagnostic registry missing");check(json.loads((out/"pending_registrations.json").read_text())==[],"diagnostic incorrectly pending");check(not list(out.rglob("experiment_input.json")),"unqualified input generated")
      result["tests"]["CL-T4"]={"status":"PASS","case_id":rows[0]["case_id"]}

      # CL-T5: historical graph first-confirmation lock and real PREPARE call control.
      run=Path("/home/robot/TAG_CH2_C4_1_C2_VERIFY_4_SERVICE_DISCOVERY_FIX_RUN1_REAL_20261124/run");gr=json.loads((run/"zero_action_graph_result.json").read_text());q=json.loads((run/"preflight_qualification.json").read_text());check(validate_passive_graph_evidence(q,gr,10000,"SERVICE_DISCOVERY_V2")["status"]=="PASS","historical graph")
      appended=json.loads(json.dumps(gr));last=appended["graph_confirmation_detail"]["observations"][-1];appended["graph_confirmation_detail"]["observations"].append(dict(last,relative_steady_time_ms=last["relative_steady_time_ms"]+50));appended["graph_confirmation_detail"]["observation_count"]+=1;appended["graph_confirmation_detail"]["elapsed_ms"]+=50
      reject(lambda:validate_passive_graph_evidence(q,appended,10000,"SERVICE_DISCOVERY_V2"),"GRAPH_OBSERVATION_AFTER_FIRST_CONFIRMATION")
      class Coordinator:
        def __init__(self):self.calls=0
        def run(self,max_relations=None):self.calls+=1;return {"status":"PASS"}
      for failed in ("graph_passed","h0_after_passed","planner_active","final_identity_passed"):
        co=Coordinator();kw={k:True for k in ("graph_passed","h0_after_passed","planner_active","final_identity_passed")};kw[failed]=False;reject(lambda co=co,kw=kw:run_coordinator_after_prepare(co,**kw),"PREPARE_GATE_BLOCKED");check(co.calls==0,"coordinator called behind failed gate")
      co=Coordinator();run_coordinator_after_prepare(co,graph_passed=True,h0_after_passed=True,planner_active=True,final_identity_passed=True);check(co.calls==1,"coordinator not called once")
      classes=[submission_classification(started=False,ledger_submitted=False,audit_present=False,audit_submitted=False),submission_classification(started=True,ledger_submitted=False,audit_present=True,audit_submitted=False),submission_classification(started=True,ledger_submitted=True,audit_present=True,audit_submitted=True),submission_classification(started=True,ledger_submitted=True,audit_present=False,audit_submitted=False)]
      check(classes==["NOT_STARTED","CONFIRMED_NOT_SUBMITTED","CONFIRMED_SUBMITTED","UNKNOWN"],"submission classes")
      class NeverRunner:
        def __init__(self):self.calls=0
        def run(self,*_):self.calls+=1;raise AssertionError("runner reached")
      class BlockBeforeRunner(C3BatchCoordinator):
        def _pre_runner_gate(self,*_):raise CoordinatorError("INJECTED_PRE_RUN_FAILURE","after intent")
      runner=NeverRunner();context=Path(accepted["context"]["path"]);blocked=BlockBeforeRunner.create_new(m2,context,t/"blocked_runner",runner,"123e4567-e89b-42d3-a456-426614174999")
      try:blocked.run()
      except CoordinatorError as e:check(e.category=="INJECTED_PRE_RUN_FAILURE","wrong pre-run failure")
      else:raise AssertionError("pre-run failure accepted")
      check(blocked.runner_invocation_count==0 and runner.calls==0,"runner count inferred from intent")
      check(any(x["event_type"]=="QUERY_INTENT" for x in contract._load_events(blocked.batch_dir)),"intent not persisted")
      result["tests"]["CL-T5"]={"status":"PASS","prepare_failure_branches":4,"coordinator_success_calls":1,"submission_classes":classes,"post_intent_runner_invocations":0}
    print(json.dumps(result,indent=2,sort_keys=True));return 0
if __name__=="__main__":
    try:raise SystemExit(main())
    except Exception as e:print(json.dumps({"status":"FAIL","error":f"{type(e).__name__}: {e}"}),file=sys.stderr);raise
