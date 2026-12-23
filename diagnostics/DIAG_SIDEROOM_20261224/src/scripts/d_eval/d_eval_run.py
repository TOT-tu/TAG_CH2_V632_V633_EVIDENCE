#!/usr/bin/env python3
"""Run and independently validate the D0-EVAL historical technical matrix."""
from __future__ import annotations
import argparse,csv,hashlib,json,subprocess,time,sys
from pathlib import Path

STRATEGIES=['HEURISTIC_DP','RANDOM','RISK_ONLY','SENSITIVITY_ONLY','ONE_STAGE_ADAPTIVE','TWO_STAGE_OURS','FULL_QUERY_REFERENCE']
FIELDS=['run_id','problem_id','input_evidence_type','risk_input_policy','strategy_id','random_seed','candidate_count','planning_horizon','query_budget','dp_budget','phase1_alpha','selected_first_target','selected_sequence','reference_optimal_first_targets','first_target_consistent','reference_optimal_cost','selected_first_reference_cost','decision_loss','relative_decision_loss','sequence_reference_cost','queries_used','unique_queried_relations','successful_admissions','rejected_admissions','phase1_queries','phase2_queries','query_saving_ratio','baseline_dp_count','baseline_dp_compute_count','working_dp_compute_count','additional_dp_budget_units','sensitivity_evaluation_count','sensitivity_compute_count','dp_cache_hit_count','first_target_cache_hit_count','sensitivity_cache_hit_count','dp_measurement_call_count','oracle_measurement_call_count','strategy_wall_time_ms','evaluator_process_wall_time_ms','process_end_to_end_time_ms','strategy_total_wall_time_ms','baseline_dp_compute_time_ms','working_dp_compute_time_ms','sensitivity_compute_time_ms','dp_compute_time_ms','oracle_replay_time_ms','strategy_non_dp_non_oracle_time_ms','reference_evaluation_time_ms','decision_mode','selection_basis','risk_valid','risk_mode_downgraded','sensitivity_partial','selection_status','stop_reason']
def require(v,m):
    if not v: raise ValueError(m)
def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,v):Path(p).write_text(json.dumps(v,indent=2,sort_keys=True,allow_nan=False)+'\n',encoding='utf-8')
def call(binary,input_file,strategy,bq,bdp,alpha,seed,tie_epsilon):
    cmd=[str(binary),'--input',str(input_file),'--strategy',strategy,'--query-budget',str(bq),'--dp-budget',str(bdp),'--phase1-alpha',str(alpha),'--seed',str(seed),'--tie-epsilon',str(tie_epsilon)]
    start=time.perf_counter();p=subprocess.run(cmd,text=True,capture_output=True);elapsed=(time.perf_counter()-start)*1000
    require(p.returncode==0,'EVALUATOR_FAILED:'+p.stderr.strip());obj=json.loads(p.stdout);return obj,cmd,elapsed
def row(run_id,policy,obj,elapsed,candidate_count,planning_horizon):
 return {'run_id':run_id,'problem_id':obj['problem_id'],'input_evidence_type':'TECHNICAL_VERIFICATION','risk_input_policy':policy,'strategy_id':obj['strategy_id'],'random_seed':obj['random_seed'],'candidate_count':candidate_count,'planning_horizon':planning_horizon,'query_budget':obj['query_budget'],'dp_budget':obj['dp_budget'],'phase1_alpha':obj['phase1_alpha'],'selected_first_target':obj['selected_first_target'],'selected_sequence':json.dumps(obj['selected_sequence'],separators=(',',':')),'reference_optimal_first_targets':json.dumps(obj['reference_optimal_first_targets'],separators=(',',':')),'first_target_consistent':int(obj['first_target_consistent']),'reference_optimal_cost':obj['reference_optimal_cost'],'selected_first_reference_cost':obj['selected_first_reference_cost'],'decision_loss':obj['decision_loss'],'relative_decision_loss':obj['relative_decision_loss'],'sequence_reference_cost':obj['sequence_reference_cost'],'queries_used':obj['queries_used'],'unique_queried_relations':obj['unique_queried_relations'],'successful_admissions':obj['successful_admissions'],'rejected_admissions':obj['rejected_admissions'],'phase1_queries':obj['phase1_queries'],'phase2_queries':obj['phase2_queries'],'query_saving_ratio':'NOT_APPLICABLE' if obj['strategy_id']=='FULL_QUERY_REFERENCE' else 1-obj['queries_used']/(candidate_count*candidate_count),'baseline_dp_count':obj['baseline_dp_count'],'baseline_dp_compute_count':obj['baseline_dp_compute_count'],'working_dp_compute_count':obj['working_dp_compute_count'],'additional_dp_budget_units':obj['additional_dp_budget_units'],'sensitivity_evaluation_count':obj['sensitivity_evaluation_count'],'sensitivity_compute_count':obj['sensitivity_compute_count'],'dp_cache_hit_count':obj['dp_cache_hit_count'],'first_target_cache_hit_count':obj['first_target_cache_hit_count'],'sensitivity_cache_hit_count':obj['sensitivity_cache_hit_count'],'dp_measurement_call_count':obj['dp_measurement_call_count'],'oracle_measurement_call_count':obj['oracle_measurement_call_count'],'strategy_wall_time_ms':obj['strategy_total_wall_time_ms'],'evaluator_process_wall_time_ms':elapsed,'process_end_to_end_time_ms':obj['process_end_to_end_time_ms'],'strategy_total_wall_time_ms':obj['strategy_total_wall_time_ms'],'baseline_dp_compute_time_ms':obj['baseline_dp_compute_time_ms'],'working_dp_compute_time_ms':obj['working_dp_compute_time_ms'],'sensitivity_compute_time_ms':obj['sensitivity_compute_time_ms'],'dp_compute_time_ms':obj['dp_compute_time_ms'],'oracle_replay_time_ms':obj['oracle_replay_time_ms'],'strategy_non_dp_non_oracle_time_ms':obj['strategy_non_dp_non_oracle_time_ms'],'reference_evaluation_time_ms':obj['reference_evaluation_time_ms'],'decision_mode':obj['decision_mode'],'selection_basis':obj['selection_basis'],'risk_valid':obj['risk_valid'],'risk_mode_downgraded':obj['risk_mode_downgraded'],'sensitivity_partial':obj['sensitivity_partial'],'selection_status':obj['selection_status'],'stop_reason':obj['stop_reason']}
def run(binary,prepared,out,config_path=None,prepared_manifest_path=None):
    binary=Path(binary).resolve();prepared=Path(prepared).resolve();out=Path(out);require(binary.is_file(),'EVALUATOR_BINARY_MISSING');require(not out.exists(),'OUTPUT_ALREADY_EXISTS');out.mkdir(parents=True)
    validation_path=next(prepared.glob('*_input_validation.json'))
    validation=json.loads(validation_path.read_text());require(validation['status']=='PASS','INPUT_NOT_VALIDATED')
    if prepared_manifest_path:
        pm=json.loads(Path(prepared_manifest_path).read_text())
        require(pm.get('status')=='PASS','PREPARED_INPUT_MANIFEST_INVALID')
        require(pm.get('dataset_manifest_sha256')==validation.get('dataset_manifest_sha256'),'PREPARED_DATASET_BINDING_INVALID')
        entry=pm.get('cases',{}).get(validation.get('case_id'),{})
        require(entry.get('validation_sha256')==digest(validation_path),'PREPARED_VALIDATION_BINDING_INVALID')
        require(entry.get('input_sha256',{}).get('A')==digest(prepared / (validation.get('case_id','historical')+'_A.input')),'PREPARED_INPUT_BINDING_INVALID')
        require(entry.get('input_sha256',{}).get('B')==digest(prepared / (validation.get('case_id','historical')+'_B.input')),'PREPARED_INPUT_BINDING_INVALID')
    config=json.loads(Path(config_path).read_text()) if config_path else {}
    if config:
        require(config.get('schema')=='tag_ch2_d0_eval_configuration_v2','EVALUATION_CONFIG_INVALID')
        require(config.get('case_id') in (None, validation.get('case_id','historical')),'EVALUATION_CASE_MISMATCH')
        required_fields=('risk_input_policies','strategies','query_budgets','dp_budget','random_seeds','phase1_alpha','tie_epsilon','evaluation_scope')
        require(all(field in config for field in required_fields),'EVALUATION_CONFIG_INCOMPLETE')
    selected_strategies=config.get('strategies',STRATEGIES)
    require(len(selected_strategies)==len(set(selected_strategies)) and
            set(selected_strategies)<=set(STRATEGIES),'STRATEGY_PLAN_INVALID')
    require('HEURISTIC_DP' in selected_strategies and 'FULL_QUERY_REFERENCE' in selected_strategies,
            'MANDATORY_STRATEGY_MISSING')
    policies=config.get('risk_input_policies',['A','B'])
    require(policies and len(policies)==len(set(policies)) and set(policies)<= {'A','B'},
            'RISK_POLICY_PLAN_INVALID')
    phase1_alpha=float(config.get('phase1_alpha',0.4)); tie_epsilon=float(config.get('tie_epsilon',1e-9))
    require(0.0<=phase1_alpha<=1.0 and tie_epsilon>=0.0,'EVALUATION_NUMERIC_CONFIG_INVALID')
    case_prefix=validation.get('case_id','historical')
    input_a=prepared/f'{case_prefix}_A.input'; input_b=prepared/f'{case_prefix}_B.input'
    if not input_a.exists(): input_a=prepared/'historical_A.input'; input_b=prepared/'historical_B.input'
    candidate_count=int(validation['candidate_count']); planning_horizon=int(validation['planning_horizon'])
    input_hashes={p.name:digest(p) for p in (input_a,input_b,validation_path)}
    expected_prepared=validation.get('prepared_inputs', {})
    require(expected_prepared, 'PREPARED_INPUT_HASHES_MISSING')
    require(expected_prepared.get(input_a.name)==digest(input_a) and expected_prepared.get(input_b.name)==digest(input_b),
            'PREPARED_INPUT_HASH_MISMATCH')
    results=[];commands=[];traces=[];dp=[];run_no=0
    def execute(policy,strategy,bq,seed=0):
        nonlocal run_no
        alpha=0.0 if strategy=='ONE_STAGE_ADAPTIVE' else phase1_alpha
        input_file=input_a if policy=='A' else input_b
        obj,cmd,elapsed=call(binary,input_file,strategy,bq,int(config.get('dp_budget',32)),alpha,seed,tie_epsilon);run_no+=1;rid=f'run-{run_no:04d}'
        results.append(row(rid,policy,obj,elapsed,candidate_count,planning_horizon));commands.append({'run_id':rid,'command':cmd,'exit_code':0})
        for q in obj['query_trace']:traces.append({'run_id':rid,'risk_input_policy':policy,'strategy_id':strategy,**q})
        dp.append({'run_id':rid,'baseline_dp_count':obj['baseline_dp_count'],'additional_dp_budget_units':obj['additional_dp_budget_units'],'sensitivity_evaluation_count':obj['sensitivity_evaluation_count'],'sensitivity_compute_count':obj.get('sensitivity_compute_count'),'dp_cache_hit_count':obj['dp_cache_hit_count'],'dp_budget':int(config.get('dp_budget',32))})
        require(obj['queries_used']<=bq and obj['additional_dp_budget_units']<=int(config.get('dp_budget',32)),'BUDGET_EXCEEDED')
        require(obj['queries_used']==obj['unique_queried_relations'],'DUPLICATE_QUERY')
        if bq==0:require(not obj['query_trace'],'ZERO_BUDGET_REFERENCE_LEAK')
        for i,q in enumerate(obj['query_trace']):
            require(q['query_index']==i and q['cost_after']==q['returned_reference_cost'] and q['query_budget_used']==i+1,'QUERY_TRACE_INVALID')
        return obj
    max_bq=candidate_count*candidate_count
    query_budgets=config.get('query_budgets',sorted(set([0,1,2,4,max_bq])))
    random_seeds=config.get('random_seeds',[0,7])
    partial_risk = any(v.get('status') == 'PARTIAL_RISK_DIAGNOSTIC_INPUT' for v in validation.get('risk_status', {}).values())
    require(not (partial_risk and 'RISK_ONLY' in selected_strategies),
            'RISK_ONLY_REQUIRES_COMPLETE_RISK')
    reference=execute('A','FULL_QUERY_REFERENCE',max_bq);heuristic=execute('A','HEURISTIC_DP',0)
    for bq in sorted(set(query_budgets)):
        if 'RANDOM' in selected_strategies:
            for seed in random_seeds:execute('A','RANDOM',bq,seed)
        for policy in policies:
            strategies=('SENSITIVITY_ONLY','ONE_STAGE_ADAPTIVE','TWO_STAGE_OURS')
            if not partial_risk:
                strategies=('RISK_ONLY',)+strategies
            for strategy in strategies:
                if strategy in selected_strategies: execute(policy,strategy,bq)
    nondeterministic={'strategy_wall_time_ms','process_end_to_end_time_ms','strategy_total_wall_time_ms','baseline_dp_compute_time_ms','working_dp_compute_time_ms','sensitivity_compute_time_ms','dp_compute_time_ms','oracle_replay_time_ms','strategy_non_dp_non_oracle_time_ms','reference_evaluation_time_ms'}
    random_reproducible=True; production_reproducible=True
    if 'RANDOM' in selected_strategies:
        r1,_,_=call(binary,input_a,'RANDOM',min(3,max_bq),int(config.get('dp_budget',32)),phase1_alpha,7,tie_epsilon);r2,_,_=call(binary,input_a,'RANDOM',min(3,max_bq),int(config.get('dp_budget',32)),phase1_alpha,7,tie_epsilon)
        random_reproducible={k:v for k,v in r1.items() if k not in nondeterministic}=={k:v for k,v in r2.items() if k not in nondeterministic}
        require(random_reproducible,'RANDOM_NOT_REPRODUCIBLE')
    if 'TWO_STAGE_OURS' in selected_strategies:
        p1,_,_=call(binary,input_b,'TWO_STAGE_OURS',min(4,max_bq),int(config.get('dp_budget',32)),phase1_alpha,0,tie_epsilon);p2,_,_=call(binary,input_b,'TWO_STAGE_OURS',min(4,max_bq),int(config.get('dp_budget',32)),phase1_alpha,0,tie_epsilon)
        production_reproducible={k:v for k,v in p1.items() if k not in nondeterministic}=={k:v for k,v in p2.items() if k not in nondeterministic}
        require(production_reproducible,'OURS_NOT_REPRODUCIBLE')
    require({p.name:digest(p) for p in (input_a,input_b,validation_path)}==input_hashes,'SOURCE_CHANGED_DURING_EVALUATION')
    with (out/'strategy_runs.csv').open('w',newline='',encoding='utf-8') as f:w=csv.DictWriter(f,FIELDS,lineterminator='\n');w.writeheader();w.writerows(results)
    with (out/'query_trace.jsonl').open('w',encoding='utf-8') as f:
        for x in traces:f.write(json.dumps(x,sort_keys=True,separators=(',',':'))+'\n')
    with (out/'dp_budget_trace.jsonl').open('w',encoding='utf-8') as f:
        for x in dp:f.write(json.dumps(x,sort_keys=True,separators=(',',':'))+'\n')
    save(out/'reference_answer.json',{'schema':'tag_ch2_d0_eval_reference_answer_v1','query_source':'EVALUATOR_REFERENCE_ONLY','problem_id':reference['problem_id'],'reference_optimal_first_targets':reference['reference_optimal_first_targets'],'reference_fixed_first_costs':reference['reference_fixed_first_costs'],'reference_optimal_cost':reference['reference_optimal_cost'],'heuristic_selected_first_target':heuristic['selected_first_target']})
    root=Path(__file__).resolve().parents[2]
    source_files=[root/'src/tag_ch2_path_refinement/include/tag_ch2_path_refinement/tag_ch2_offline_evaluator.hpp',root/'src/tag_ch2_path_refinement/src/tag_ch2_offline_evaluator.cpp',root/'src/tag_ch2_path_refinement/tools/tag_ch2_offline_strategy_evaluator.cpp',Path(__file__).resolve(),root/'scripts/d_eval/d_eval_prepare_input.py']
    try:
        source_git_sha=subprocess.run(['git','-C',str(root),'rev-parse','HEAD'],text=True,capture_output=True,check=True).stdout.strip()
    except Exception:
        source_git_sha='UNAVAILABLE'
    save(out/'evaluation_configuration.json',{'schema':'tag_ch2_d0_eval_configuration_v1','configuration_scope':'DEVELOPMENT_TECHNICAL_VERIFY','candidate_count':candidate_count,'planning_horizon':planning_horizon,'query_budgets':sorted(set(query_budgets)),'dp_budget':int(config.get('dp_budget',32)),'phase1_alpha':float(config.get('phase1_alpha',0.4)),'one_stage_phase1_alpha':0.0,'random_seeds':random_seeds,'risk_input_policies':policies,'strategies':selected_strategies,'query_candidate_scope':'UNQUERIED_EDGES_ON_CURRENT_OPTIMAL_SEQUENCE','tie_epsilon':float(config.get('tie_epsilon',1e-9)),'evaluation_scope':config.get('evaluation_scope','TECHNICAL_VERIFICATION'),'evaluator_binary':str(binary),'evaluator_binary_sha256':digest(binary),'algorithm_source_git_sha':source_git_sha,'evaluator_source_sha256':{str(p.relative_to(root)):digest(p) for p in source_files},'prepared_input_sha256':input_hashes,'real_nav2_query_time':'NOT_MEASURED'})
    counts={s:sum(r['strategy_id']==s for r in results) for s in STRATEGIES}
    def edge_sequence(r):return [(q['source_node_id'],q['target_node_id']) for q in traces if q['run_id']==r['run_id']]
    summary={'schema':'tag_ch2_d0_eval_summary_v1','status':'PASS','classification':['OFFLINE_STRATEGY_EVALUATOR_IMPLEMENTED','TECHNICAL_VERIFICATION'],'technical_evaluation_run_count':len(results),'strategy_run_counts':counts,'reference_optimal_first_targets':reference['reference_optimal_first_targets'],'reference_fixed_first_costs':reference['reference_fixed_first_costs'],'heuristic_selected_first_target':heuristic['selected_first_target'],'risk_input_mode':'PARTIAL_RISK_DIAGNOSTIC_INPUT' if partial_risk else 'COMPLETE_RISK_TECHNICAL_INPUT','risk_A_B_query_process_differs':any(a['strategy_id'] in ('RISK_ONLY','ONE_STAGE_ADAPTIVE','TWO_STAGE_OURS') and a['risk_input_policy']=='A' and any(b['strategy_id']==a['strategy_id'] and b['risk_input_policy']=='B' and b['query_budget']==a['query_budget'] and edge_sequence(a)!=edge_sequence(b) for b in results) for a in results),'dataset_admission':'NOT_GRANTED','formal_thesis_statistics':'NOT_AUTHORIZED','real_ros_environment_starts':0,'real_compute_path_submissions':0,'real_navigate_to_pose_submissions':0,'new_formal_pilot_episodes':0}
    save(out/'evaluation_summary.json',summary)
    required_strategies=list(selected_strategies)
    validate={'schema':'tag_ch2_d0_eval_validation_v1','status':'PASS','checks':{'all_required_strategies_executed':all(counts[s]>0 for s in required_strategies),'risk_only_rejected_for_partial_input':(not partial_risk or counts['RISK_ONLY']==0),'query_budgets_respected':True,'dp_budgets_respected':True,'no_duplicate_queries':True,'zero_budget_reference_isolation':True,'random_reproducibility':random_reproducible,'production_reproducibility':production_reproducible,'source_unchanged':True,'output_reparsed':True},'commands':commands}
    save(out/'evaluation_validation.json',validate)
    manifest={'schema':'tag_ch2_d0_eval_manifest_v1','status':'PASS','files':{p.name:digest(p) for p in sorted(out.iterdir()) if p.is_file()}}
    save(out/'evaluation_manifest.json',manifest)
    # Reparse all structured outputs and CSV as the independent output check.
    for p in out.glob('*.json'):json.loads(p.read_text())
    with (out/'strategy_runs.csv').open(newline='',encoding='utf-8') as f:require(len(list(csv.DictReader(f)))==len(results),'CSV_REPARSE_COUNT_MISMATCH')
    return summary
def main():
    p=argparse.ArgumentParser();p.add_argument('--evaluator',type=Path,required=True);p.add_argument('--prepared-input',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--config',type=Path);p.add_argument('--prepared-input-manifest',type=Path);a=p.parse_args();print(json.dumps(run(a.evaluator,a.prepared_input,a.output,a.config,a.prepared_input_manifest),sort_keys=True));return 0
if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as e:print(json.dumps({'status':'FAIL','error':str(e)},sort_keys=True),file=sys.stderr);raise SystemExit(1)
