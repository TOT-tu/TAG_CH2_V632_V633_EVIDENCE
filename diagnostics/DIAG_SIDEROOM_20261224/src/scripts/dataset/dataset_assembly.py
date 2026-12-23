#!/usr/bin/env python3
"""Assemble TAG_CH2_DATASET_V1 from verified immutable evidence."""
from __future__ import annotations
import argparse, csv, hashlib, json, math, shutil, sys, subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'scripts/c2'),str(ROOT/'scripts/c3'),str(ROOT/'scripts/verification')]
from c1_problem_reader import plain, read_c1_problem
from c3_formal_batch_cost import sha256_bytes, verify_formal_batch
from validate_c3_l3_qualification import validate_package

def require(v,m):
    if not v: raise ValueError(m)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def load(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def rows(p):
    with Path(p).open(newline='',encoding='utf-8') as f:return list(csv.DictReader(f))
def save(p,v): Path(p).write_text(json.dumps(v,indent=2,sort_keys=True,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
def git_head():
    return subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
def write_rows(p,data,fields=None):
    data=list(data); fields=fields or (list(data[0]) if data else [])
    with Path(p).open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fields,extrasaction='ignore',lineterminator='\n');w.writeheader();w.writerows(data)
def legal(m): return {(0,j) for j in range(1,m+1)}|{(i,j) for i in range(1,m+1) for j in range(1,m+1) if i!=j}
def edge(r): return int(r['source_node_id']),int(r['target_node_id'])

def relation_record(case, problem, ref, rel, risk, label, policy, actual_relation_status, risk_status):
    status=ref['final_status']; qv=ref['l2_query_validity']
    source_ok=actual_relation_status=='PASS'
    risk_ok=source_ok and risk.get('feature_status')=='VALID' and risk_status=='PASS'
    attempt_id=ref.get('selected_attempt_id') or ref.get('attempt_id') or 'NOT_AVAILABLE'
    base={'case_id':case['case_id'],'category':case['category'],'episode_group':case['episode_group'],
      'attempt_id':attempt_id,'batch_id':case.get('batch_id','NOT_AVAILABLE'),'problem_id':case['problem_id'],
      'problem_manifest_sha256':case['problem_manifest_sha256'],'reference_context_id':case.get('reference_context_id','NOT_AVAILABLE'),
      'M':case['M'],'K':case['K'],'source_node_id':int(ref['source_node_id']),'target_node_id':int(ref['target_node_id']),
      'relation_identity':ref['relation_identity'],'undirected_corridor_group':f"{case['problem_id']}:{min(edge(ref))}-{max(edge(ref))}",
      'attempt_audit_sha256':ref.get('attempt_audit_sha256','NOT_AVAILABLE'),'path_evidence_sha256':ref.get('path_evidence_sha256','NOT_AVAILABLE'),
      'final_status':status,'query_validity':qv,'data_tier':case['category'],
      'source_verification_status':actual_relation_status,'query_verification_status':'PASS' if qv in ('L2_QUERY_VALID','L2_BASELINE_VERIFIED') and source_ok else 'NOT_VERIFIED',
      'risk_input_policy':policy,'risk_feature_status':risk.get('feature_status','NOT_AVAILABLE'),'risk_verification_status':risk_status,
      'risk_configuration_id':risk.get('risk_configuration_id','NOT_AVAILABLE'),'reference_qualification':'RELATION_EVIDENCE_VALID' if source_ok and status=='SUCCESS' else ('TRUSTED_NO_VALID_PATH' if source_ok and status=='NO_VALID_PATH' else 'NOT_VERIFIED'),
      'risk_qualification':'RELATION_RISK_DIAGNOSTIC_VERIFIED' if risk_ok and case['mode']=='partial' else (f'C4_RISK_READY_{label}' if risk_ok else 'NOT_VERIFIED'),
      'd1_eligibility':'PASS' if risk_ok and status=='SUCCESS' else 'NOT_ELIGIBLE','exclusion_reason':'' if risk_ok and status=='SUCCESS' else ('NO_VALID_PATH' if status=='NO_VALID_PATH' else 'SOURCE_OR_RISK_NOT_VERIFIED')}
    for k in ('corridor_cell_count','occupied_cell_count','unknown_cell_count','valid_cost_sample_count','occupied_ratio','unknown_ratio','cost_exposure','risk_score','cost_sample_coverage'):
        base[k]=risk.get(k)
    if status=='NO_VALID_PATH':
        for k in ('lower_length_m','path_polyline_length_m','start_endpoint_deviation_m','goal_endpoint_deviation_m','reference_length_m','delta_length_m','relative_length_distortion','lower_cost','reference_cost','delta_cost','distance_epsilon'):
            base[k]=None
        return base
    low_length=math.hypot(float(rel['requested_goal_x'])-float(rel['requested_start_x']),float(rel['requested_goal_y'])-float(rel['requested_start_y']))
    ref_length=float(ref.get('refined_length_m',ref.get('independent_refined_length_m'))); low_cost=float(rel['heuristic_cost']); ref_cost=float(ref.get('reference_cost',ref.get('independent_reference_cost'))); eps=float(plain(problem.loaded['configuration'])['values']['cost_epsilon'])
    base.update({'lower_length_m':low_length,'path_polyline_length_m':ref.get('path_polyline_length_m',ref.get('independent_path_polyline_length_m')),'start_endpoint_deviation_m':ref.get('start_endpoint_deviation_m',ref.get('independent_start_deviation_m')),'goal_endpoint_deviation_m':ref.get('goal_endpoint_deviation_m',ref.get('independent_goal_deviation_m')),'reference_length_m':ref_length,'delta_length_m':ref_length-low_length,'relative_length_distortion':None if low_length<=eps else (ref_length-low_length)/max(low_length,eps),'relative_length_boundary':low_length<=eps,'lower_cost':low_cost,'reference_cost':ref_cost,'delta_cost':ref_cost-low_cost,'distance_epsilon':eps})
    return base

def verify_complete(case, allow_partial_risk=False):
    problem=read_c1_problem(Path(case['problem']))
    require(problem.problem_id==case['problem_id'],'PROBLEM_ID_MISMATCH:'+case['case_id'])
    require(sha(Path(case['problem'])/'problem_manifest.json')==case['problem_manifest_sha256'],'PROBLEM_MANIFEST_SHA_MISMATCH')
    full_keys=('context','evidence_root','batch_id','algorithm_repo','probe')
    require(all(case.get(k) for k in full_keys),'COMPLETE_EVIDENCE_INPUT_MISSING:'+case['case_id'])
    report=validate_package(Path(case['qualification']),Path(case['dataset']),mode='full',
        problem=Path(case['problem']),context=Path(case['context']),
        evidence_root=Path(case['evidence_root']),batch_id=case['batch_id'],
        algorithm_repo=Path(case['algorithm_repo']),probe=Path(case['probe']))
    require(report['qualification_status']=='REFERENCE_DATA_VALID','L3_INVALID:'+case['case_id'])
    rr=rows(Path(case['dataset'])/'edge_reference_costs.csv'); m=case['M']
    require(len(rr)==m*m and {edge(r) for r in rr}==legal(m),'REFERENCE_RELATIONS_INVALID')
    require(all(r['final_status']=='SUCCESS' and r['l2_query_validity']=='L2_QUERY_VALID' for r in rr),'REFERENCE_NOT_FINITE_COMPLETE')
    qual=load(case['risk_qualification']); export=Path(case['risk_export'])
    require(qual['status']=='PASS','RISK_QUALIFICATION_INVALID')
    expected_qualification='C4_DIAGNOSTIC_ONLY' if allow_partial_risk else None
    if allow_partial_risk:
        require(qual['risk_A_qualification']==expected_qualification and qual['risk_B_qualification']==expected_qualification,
                'PARTIAL_RISK_QUALIFICATION_INVALID')
    else:
        require(qual['risk_A_qualification']=='C4_RISK_READY_A' and qual['risk_B_qualification']=='C4_RISK_READY_B',
                'RISK_QUALIFICATION_INVALID')
    risks={}
    for label,name,policy in [('A','risk_features_A.csv','ORIGINAL_FROZEN_INPUT'),('B','risk_features_B.csv','CONTROLLED_INPUT_VARIANT')]:
        require(qual['input_file_sha256'][name]==sha(export/name),'RISK_CERT_SHA_MISMATCH')
        data=rows(export/name); require(len(data)==m*m and {edge(r) for r in data}==legal(m),'RISK_RELATIONS_INVALID')
        require(all(r['problem_id']==problem.problem_id and r['reference_context_id']==case['reference_context_id'] and
                    r['reference_matrix_id']==case['reference_matrix_id'] and r['risk_input_policy']==policy for r in data),'RISK_IDENTITY_INVALID')
        risks[label]={edge(r):r for r in data}
    return problem,rr,risks,report

def verify_partial(case):
    problem=read_c1_problem(Path(case['problem'])); require(problem.problem_id==case['problem_id'],'PROBLEM_ID_MISMATCH')
    require(sha(Path(case['problem'])/'problem_manifest.json')==case['problem_manifest_sha256'],'PROBLEM_MANIFEST_SHA_MISMATCH')
    vr=verify_formal_batch(Path(case['problem']),Path(case['context']),Path(case['evidence_root']),
        case['batch_id'],Path(case['algorithm_repo']),Path(case['probe']),
        sha256_bytes((ROOT/'scripts/dataset/verify_relation_evidence.py').read_bytes()))
    saved_vr=load(case['relation_verification'])
    require(vr==saved_vr,'RELATION_VERIFICATION_REPLAY_MISMATCH')
    require(vr['status'] in ('PASS','C3_3_A_FORMAL_BATCH_COST_RECOMPUTED') and vr['source_binding_status']=='PASS' and vr['attempt_evidence_status']=='PASS' and vr['independent_cost_status']=='PASS','RELATION_VERIFICATION_INVALID')
    require(vr['problem_id']==problem.problem_id and len(vr['relations'])==case['M']**2,'PARTIAL_RELATION_SET_INVALID')
    rr=[]
    for r in vr['relations']:
        status=r['effective_query_status']; valid=r['query_validity']
        require((status=='SUCCESS' and valid=='L2_QUERY_VALID' and r['cost_comparison_pass']) or
                (status=='NO_VALID_PATH' and valid=='L2_BASELINE_VERIFIED' and r['independent_reference_cost'] is None),'PARTIAL_RELATION_QUALIFICATION_INVALID')
        rr.append({**r,'final_status':status,'l2_query_validity':valid,'reference_cost':r['independent_reference_cost'],
                   'refined_length_m':r['independent_refined_length_m'],'path_polyline_length_m':r['independent_path_polyline_length_m'],
                   'start_endpoint_deviation_m':r['independent_start_deviation_m'],'goal_endpoint_deviation_m':r['independent_goal_deviation_m']})
    q=load(Path(case['risk_diagnostic'])/'relation_risk_qualification.json')
    require(q['status']=='PASS' and q['qualification']=='RELATION_RISK_DIAGNOSTIC_VERIFIED' and q['formal_l3_qualification']=='NOT_GRANTED','RELATION_RISK_DIAGNOSTIC_INVALID')
    risks={label:{edge(r):r for r in rows(Path(case['risk_diagnostic'])/f'relation_risk_{label}.csv')} for label in ('A','B')}
    require(all(set(x)==legal(case['M']) for x in risks.values()),'PARTIAL_RISK_RELATIONS_INVALID')
    require(q['problem_id']==problem.problem_id and q['reference_context_id']==case['reference_context_id'] and
            q['legal_relation_count']==case['M']**2,'PARTIAL_RISK_IDENTITY_INVALID')
    require(all(all(r['problem_id']==problem.problem_id and r['reference_context_id']==case['reference_context_id'] and
                    r['risk_input_policy']==policy for r in values.values())
                for policy,values in (("ORIGINAL_FROZEN_INPUT",risks['A']),("CONTROLLED_INPUT_VARIANT",risks['B']))),
            'PARTIAL_RISK_ROW_IDENTITY_INVALID')
    require(all(q['policies'][label]['csv_sha256']==sha(Path(case['risk_diagnostic'])/f'relation_risk_{label}.csv') for label in ('A','B')),
            'PARTIAL_RISK_CERT_SHA_MISMATCH')
    return problem,rr,risks,vr

def assemble(config_path,out):
    cfg=load(config_path); out=Path(out); require(not out.exists(),'OUTPUT_ALREADY_EXISTS')
    for d in ('inventory','qualification','d1','d2/prepared_inputs','diagnostics/partial_risk_cases','diagnostics/risk_coverage','diagnostics/directional_no_valid_path','evidence'): (out/d).mkdir(parents=True,exist_ok=True)
    case_rows=[]; relation_rows=[]; finite_core=[]; finite_extended=[]; no_path=[]; no_path_risk=[]; exclusions=[]; evidence={}
    for case in cfg['cases']:
        if case['mode']=='complete': problem,refs,risks,verification=verify_complete(case)
        elif case['mode']=='complete_partial_risk': problem,refs,risks,verification=verify_complete(case,True)
        elif case['mode']=='partial': problem,refs,risks,verification=verify_partial(case)
        else:
            problem=read_c1_problem(Path(case['problem'])); refs=rows(case['reference_csv']); risks={label:{edge(r):r for r in rows(case[f'risk_{label}'])} for label in ('A','B')}; verification={'status':'TECHNICAL_ONLY'}
        m=case['M']; require(len(refs)==m*m and {edge(r) for r in refs}==legal(m),'CASE_RELATION_COVERAGE_INVALID')
        c1rels={edge(plain(r)):plain(r) for r in problem.loaded['relations']}
        actual_relation_status='PASS' if case['mode'] in ('complete','complete_partial_risk','partial') else 'NOT_VERIFIED'
        risk_status='PASS' if case['mode'] in ('complete','complete_partial_risk','partial') else 'NOT_VERIFIED'
        case_rows.append({k:case.get(k,'') for k in ('case_id','category','episode_group','problem_id','problem_manifest_sha256','M','K','mode')}|{'relation_count':m*m,'source_status':actual_relation_status,'d2_candidate':case.get('d2_candidate',False) if actual_relation_status=='PASS' else False})
        evidence[case['case_id']]={'problem':case['problem'],'problem_manifest_sha256':case['problem_manifest_sha256'],'verification_status':verification.get('status',verification.get('qualification_status')),'sources':{k:v for k,v in case.items() if k.endswith(('dataset','qualification','export','diagnostic','verification'))}}
        if case['mode']=='partial':
            diagnostic_dir=out/'diagnostics/partial_risk_cases'/case['case_id']
            diagnostic_dir.mkdir(parents=True,exist_ok=True)
            shutil.copy2(case['relation_verification'],diagnostic_dir/'relation_verification.json')
            for name in ('relation_risk_A.csv','relation_risk_B.csv','relation_risk_qualification.json'):
                shutil.copy2(Path(case['risk_diagnostic'])/name,diagnostic_dir/name)
        for ref in refs:
            e=edge(ref); rel=c1rels[e]; status=ref['final_status']; qv=ref['l2_query_validity']
            if status=='NO_VALID_PATH':
                no_path.append(relation_record(case,problem,ref,rel,risks['A'][e],'A','ORIGINAL_FROZEN_INPUT',actual_relation_status,risk_status)|{'qualification':'TRUSTED_NO_VALID_PATH'})
                for label,policy in [('A','ORIGINAL_FROZEN_INPUT'),('B','CONTROLLED_INPUT_VARIANT')]:
                    rec=relation_record(case,problem,ref,rel,risks[label][e],label,policy,actual_relation_status,risk_status)
                    no_path_risk.append(rec|{'qualification':'TRUSTED_NO_VALID_PATH'})
                relation_rows.append(relation_record(case,problem,ref,rel,risks['A'][e],'A','ORIGINAL_FROZEN_INPUT',actual_relation_status,risk_status)); continue
            require(status=='SUCCESS' and qv=='L2_QUERY_VALID','UNTRUSTED_FAILURE_STATUS')
            relation_rows.append(relation_record(case,problem,ref,rel,risks['A'][e],'A','ORIGINAL_FROZEN_INPUT',actual_relation_status,risk_status))
            for label,policy in [('A','ORIGINAL_FROZEN_INPUT'),('B','CONTROLLED_INPUT_VARIANT')]:
                record=relation_record(case,problem,ref,rel,risks[label][e],label,policy,actual_relation_status,risk_status)
                if record['d1_eligibility']=='PASS' and case['category']=='A': finite_core.append(record)
                if record['d1_eligibility']=='PASS' and case['category'] in ('A','B','C'): finite_extended.append(record)
                if record['d1_eligibility']!='PASS': exclusions.append(record)
    require(len(case_rows)==8 and len(relation_rows)==175,'REFERENCE_INVENTORY_COUNT_INVALID')
    capture=rows(cfg['capture_inventory']); coverage=rows(cfg['risk_coverage_relations'])
    require(len(capture)==21 and len(coverage)==549,'CAPTURE_OR_RISK_INVENTORY_COUNT_INVALID')
    write_rows(out/'inventory/case_inventory.csv',case_rows); write_rows(out/'inventory/relation_inventory.csv',relation_rows)
    shutil.copy2(cfg['capture_inventory'],out/'inventory/capture_inventory.csv')
    fields=list(finite_extended[0]) if finite_extended else list(no_path[0]) if no_path else []
    write_rows(out/'d1/finite_relations_core.csv',finite_core,fields); write_rows(out/'d1/finite_relations_extended.csv',finite_extended,fields); write_rows(out/'d1/trusted_no_valid_path.csv',no_path,fields)
    write_rows(out/'d1/trusted_no_valid_path_risk.csv',no_path_risk,fields)
    write_rows(out/'qualification/exclusion_records.csv',exclusions,['case_id','category','episode_group','problem_id','source_node_id','target_node_id','relation_identity','undirected_corridor_group','final_status','query_validity','data_tier','risk_input_policy','reason'])
    eligibility={'schema':'tag_ch2_dataset_case_eligibility_v1','status':'PASS','cases':case_rows,'d2_core_candidates':[x['case_id'] for x in case_rows if x['d2_candidate'] in (True,'True',1,'1')],'dataset_admission':'NOT_GRANTED'}
    relation_elig={'schema':'tag_ch2_dataset_relation_eligibility_v1','status':'PASS','reference_relation_count':175,'finite_reference_count':164,'trusted_no_valid_path_count':11,'finite_core_relation_policy_records':len(finite_core),'finite_extended_relation_policy_records':len(finite_extended),'policy_counts':{p:sum(r['risk_input_policy']==p for r in finite_extended) for p in ('ORIGINAL_FROZEN_INPUT','CONTROLLED_INPUT_VARIANT')}}
    save(out/'qualification/case_eligibility_report.json',eligibility);save(out/'qualification/relation_eligibility_report.json',relation_elig)
    shutil.copy2(cfg['risk_coverage_relations'],out/'diagnostics/risk_coverage/risk_coverage_relation_details.csv')
    save(out/'evidence/source_evidence_index.json',{'schema':'tag_ch2_dataset_source_evidence_v1','cases':evidence,'capture_inventory_sha256':sha(cfg['capture_inventory']),'risk_coverage_sha256':sha(cfg['risk_coverage_relations'])})
    d2_cases=[]
    for c in cfg['cases']:
        if not c.get('d2_candidate'): continue
        d2_cases.append({
            'case_id':c['case_id'],'problem_id':c['problem_id'],
            'problem_manifest_sha256':c['problem_manifest_sha256'],
            'problem_source':c['problem'],'reference_context_id':c['reference_context_id'],
            'reference_matrix_id':c['reference_matrix_id'],
            'reference_dataset':c['dataset'],'l3_qualification':c['qualification'],
            'risk_export':c['risk_export'],'risk_qualification':c['risk_qualification'],
            'eligibility':'ELIGIBLE_PENDING_GPT_REVIEW'})
    save(out/'d2/case_manifest.json',{'schema':'tag_ch2_d0_eval_case_manifest_v1','status':'ELIGIBLE_PENDING_GPT_REVIEW','cases':d2_cases,'partial_risk_cases':['EP01_M5'],'diagnostic_only_cases':['EP05_M6','EP01_M7'],'dataset_admission':'NOT_GRANTED'})
    shutil.copy2(cfg['evaluator_configuration'],out/'d2/evaluator_configuration.json')
    files={str(p.relative_to(out)):sha(p) for p in sorted(out.rglob('*')) if p.is_file()}
    semantic={'schema':'tag_ch2_dataset_v1',
              'cases':[(r['case_id'],r['problem_id'],r['problem_manifest_sha256'],r['M'],r['K'],r['mode']) for r in case_rows],
              'relations':[(r['case_id'],r['source_node_id'],r['target_node_id'],r['relation_identity'],r['final_status'],r['query_validity']) for r in relation_rows],
              'd1_core':[(r['case_id'],r['relation_identity'],r['risk_input_policy'],r['reference_cost'],r['risk_feature_status'],r['risk_score']) for r in finite_core],
              'd1_extended':[(r['case_id'],r['relation_identity'],r['risk_input_policy'],r['reference_cost'],r['risk_feature_status'],r['risk_score']) for r in finite_extended]}
    dataset_id=hashlib.sha256(json.dumps(semantic,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    build_identity={}
    for name, path in cfg.get('build_identity', {}).items():
        build_identity[name]={'path':path,'sha256':sha(path)}
    source_files={}
    for rel in cfg.get('source_identity_files', []):
        source_files[rel]=sha(ROOT/rel)
    manifest={'schema':'tag_ch2_dataset_manifest_v1_1','dataset_version':'TAG_CH2_DATASET_V1_1','dataset_id':dataset_id,'inherits_dataset_id':'01785b4ac1a8270fbde61332be6d7bc8d17e0955a4f57c8b967deeacc4c260dd','status':'ELIGIBLE_PENDING_GPT_REVIEW','source_map_association':'NOT_VERIFIED','dataset_admission':'NOT_GRANTED','formal_thesis_statistics':'NOT_AUTHORIZED','file_sha256':files,'provenance':{'algorithm_git_sha':git_head(),'generator_script_sha256':sha(ROOT/'scripts/dataset/dataset_assembly.py'),'validator_script_sha256':sha(ROOT/'scripts/dataset/verify_relation_evidence.py'),'source_files_sha256':source_files,'build_identity':build_identity,'configuration_sha256':sha(config_path) if (config_path:=Path(config_path)).exists() else None},'counts':{'cases':8,'reference_relations':175,'finite_reference':164,'trusted_no_valid_path':11,'fixed_problems':21,'risk_coverage_relations':549,'d1_core_relation_policy_records':len(finite_core),'d1_extended_relation_policy_records':len(finite_extended)}}
    save(out/'dataset_manifest.json',manifest); return manifest

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();print(json.dumps(assemble(a.config,a.output),sort_keys=True));return 0
if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as e:print(json.dumps({'status':'FAIL','error':str(e)},sort_keys=True),file=sys.stderr);raise SystemExit(1)
