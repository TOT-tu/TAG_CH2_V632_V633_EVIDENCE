#!/usr/bin/env python3
"""Verify accepted historical evidence and create immutable D0-EVAL inputs."""
from __future__ import annotations
import argparse,csv,hashlib,json,sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'scripts/c2'),str(ROOT/'scripts/c4'),str(ROOT/'scripts/verification')]
from c1_problem_reader import plain, read_c1_problem
from c4_3_assemble_cases import load_trusted_catalog,verify_evidence
from validate_c3_l3_qualification import validate_package

def require(v,m):
    if not v: raise ValueError(m)
def digest(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,v):
    Path(p).write_text(json.dumps(v,indent=2,sort_keys=True,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
def rows(p):
    with Path(p).open(newline='',encoding='utf-8') as f:return list(csv.DictReader(f))
def legal(m):
    return {(0,j) for j in range(1,m+1)}|{(i,j) for i in range(1,m+1) for j in range(1,m+1) if i!=j}
def source_inventory(paths): return {str(Path(p).resolve()):digest(p) for p in paths}

def write_input(path,problem_id,m,k,robot,candidates,relations,reference,risks,values):
    lines=['# tag_ch2_d0_eval_input_v1','# strategy_input: nodes, heuristic, risk',
           '# evaluator_reference: reference (not exposed to strategy selection)',
           f'problem_id\t{problem_id}',f'candidate_count\t{m}',f'horizon\t{k}',
           'cost\t{}\t{}\t{}\t{}\t{}\t{}'.format(values['distance_weight'],values['sensor_range_m'],values['gain_exponent'],values['start_tolerance_m'],values['goal_tolerance_m'],values['cost_epsilon']),
           f"node\t0\t{robot['robot_x']:.17g}\t{robot['robot_y']:.17g}\t1"]
    for c in sorted(candidates,key=lambda x:int(x['candidate_id'])):
        lines.append('node\t{}\t{:.17g}\t{:.17g}\t{}'.format(int(c['candidate_id']),float(c['representative_position_x']),float(c['representative_position_y']),int(c['frontier_size'])))
    for r in sorted(relations,key=lambda x:(int(x['source_node_id']),int(x['target_node_id']))):
        lines.append('heuristic\t{}\t{}\t{:.17g}'.format(int(r['source_node_id']),int(r['target_node_id']),float(r['heuristic_cost'])))
    for e,cost in sorted(reference.items()): lines.append(f'reference\t{e[0]}\t{e[1]}\t{cost:.17g}')
    for e,score in sorted(risks.items()): lines.append(f'risk\t{e[0]}\t{e[1]}\t{score:.17g}')
    Path(path).write_text('\n'.join(lines)+'\n',encoding='utf-8')

def prepare(catalog_path,out, case_manifest=None, case_id=None, dataset_manifest=None):
    out=Path(out);require(not out.exists(),'OUTPUT_ALREADY_EXISTS');out.mkdir(parents=True)
    if case_manifest is not None:
        require(dataset_manifest is not None,'DATASET_MANIFEST_REQUIRED')
        dataset_manifest=Path(dataset_manifest); dataset_root=dataset_manifest.parent
        dataset_obj=json.loads(dataset_manifest.read_text(encoding='utf-8'))
        require(dataset_obj.get('schema') in ('tag_ch2_dataset_manifest_v1','tag_ch2_dataset_manifest_v1_1'),'DATASET_MANIFEST_SCHEMA_INVALID')
        require(dataset_obj.get('status')=='ELIGIBLE_PENDING_GPT_REVIEW' and
                dataset_obj.get('dataset_admission')=='NOT_GRANTED','DATASET_STATUS_INVALID')
        for name,expected in dataset_obj.get('file_sha256',{}).items():
            require(digest(dataset_root/name)==expected,'DATASET_FILE_SHA_INVALID:'+name)
        rel_case_manifest=Path(case_manifest).resolve().relative_to(dataset_root.resolve()).as_posix()
        require(dataset_obj['file_sha256'].get(rel_case_manifest)==digest(case_manifest),
                'DATASET_CASE_MANIFEST_BINDING_INVALID')
        manifest_obj = json.loads(Path(case_manifest).read_text(encoding='utf-8'))
        require(manifest_obj.get('schema') == 'tag_ch2_d0_eval_case_manifest_v1','CASE_MANIFEST_SCHEMA_INVALID')
        if isinstance(manifest_obj.get('cases'), list):
            matches=[x for x in manifest_obj['cases'] if x.get('case_id')==case_id]
            require(len(matches)==1,'CASE_ID_NOT_FOUND')
            case=matches[0]
        else:
            case=manifest_obj
        pdir=Path(case['problem_source']); problem=read_c1_problem(pdir)
        require(digest(pdir/'problem_manifest.json') == case.get('problem_manifest_sha256'),'PROBLEM_MANIFEST_SHA_INVALID')
        require(problem.problem_id == case['problem_id'],'PROBLEM_ID_BINDING_INVALID')
        loaded=plain(problem.loaded); manifest=plain(problem.manifest)
        candidates=loaded['candidates']['candidates']; relations=loaded['relations']; m=len(candidates); k=int(manifest['effective_horizon'])
        require(1 <= k <= m <= 12,'M_K_RANGE_INVALID')
        actual={(int(r['source_node_id']),int(r['target_node_id'])) for r in relations}; require(actual==legal(m),'LEGAL_EDGE_SET_MISMATCH')
        ds=Path(case['reference_dataset']); ref_manifest=json.loads((ds/'reference_manifest.json').read_text(encoding='utf-8'))
        l3=Path(case['l3_qualification'])
        l3_result=validate_package(l3,ds,mode='structure')
        require(l3_result.get('qualification_status')=='REFERENCE_DATA_VALID','REFERENCE_L3_INVALID')
        require(ref_manifest.get('problem_id') == problem.problem_id,'REFERENCE_PROBLEM_ID_INVALID')
        require(ref_manifest.get('reference_context_id') == case.get('reference_context_id'),'REFERENCE_CONTEXT_ID_INVALID')
        require(ref_manifest.get('reference_matrix_id') == case.get('reference_matrix_id'),'REFERENCE_MATRIX_ID_INVALID')
        dr=rows(ds/'edge_reference_costs.csv')
        require(all(r.get('problem_id') == problem.problem_id and r.get('reference_context_id') == case.get('reference_context_id') and (r.get('reference_matrix_id') in (None, '', case.get('reference_matrix_id'))) for r in dr),'REFERENCE_ROW_IDENTITY_INVALID')
        reference={(int(r['source_node_id']),int(r['target_node_id'])):float(r['reference_cost']) for r in dr if r.get('final_status')=='SUCCESS' and r.get('l2_query_validity')=='L2_QUERY_VALID'}
        require(set(reference)==actual,'REFERENCE_EDGE_SET_MISMATCH')
        risk_export=Path(case['risk_export']); risk_qualification=Path(case['risk_qualification'])
        rq=json.loads(risk_qualification.read_text(encoding='utf-8'))
        require(rq.get('status')=='PASS' and rq.get('risk_A_qualification')=='C4_RISK_READY_A' and
                rq.get('risk_B_qualification')=='C4_RISK_READY_B','RISK_QUALIFICATION_INVALID')
        risk_sets={}; risk_status={}
        for policy,name in [('ORIGINAL_FROZEN_INPUT','risk_features_A.csv'),('CONTROLLED_INPUT_VARIANT','risk_features_B.csv')]:
            risk_file=risk_export/name
            require(rq.get('input_file_sha256',{}).get(name)==digest(risk_file),'RISK_CERT_SHA_INVALID:'+name)
            rs=rows(risk_file)
            require(len(rs)==m*m and {(int(r['source_node_id']),int(r['target_node_id'])) for r in rs}==actual,
                    'RISK_EDGE_SET_MISMATCH:'+policy)
            require(all(r.get('problem_id') == problem.problem_id and r.get('reference_context_id') == case.get('reference_context_id') and r.get('reference_matrix_id') == case.get('reference_matrix_id') and r.get('risk_input_policy')==policy for r in rs),'RISK_ROW_IDENTITY_INVALID')
            valid={(int(r['source_node_id']),int(r['target_node_id'])):float(r['risk_score']) for r in rs if r.get('feature_status')=='VALID'}
            risk_sets[policy]=valid; risk_status[policy]={'row_count':len(rs),'valid_count':len(valid),'status':'COMPLETE' if len(valid)==m*m else 'PARTIAL_RISK_DIAGNOSTIC_INPUT'}
            require(len(valid)==m*m,'FORMAL_D2_RISK_NOT_COMPLETE:'+policy)
        values=plain(loaded['configuration'])['values']
        source_files=[pdir/n for n in manifest['file_sha256']] + [ds/n for n in ('edge_reference_costs.csv','reference_matrix.csv','reference_manifest.json')]
        source_files += [risk_export/n for n in ('risk_features_A.csv','risk_features_B.csv')]
        source_files += [l3/'l3_qualification.json',risk_qualification,dataset_manifest,Path(case_manifest)]
        before=source_inventory(source_files)
        for label,policy in [('A','ORIGINAL_FROZEN_INPUT'),('B','CONTROLLED_INPUT_VARIANT')]:
            write_input(out/f'{case["case_id"]}_{label}.input',problem.problem_id,m,k,loaded['candidates']['robot_pose'],candidates,relations,reference,risk_sets[policy],values)
        after=source_inventory(source_files); require(before==after,'SOURCE_CHANGED_DURING_PREPARATION')
        validation={'schema':'tag_ch2_d0_eval_case_input_validation_v1','status':'PASS','evidence_type':'TECHNICAL_VERIFICATION','dataset_id':dataset_obj.get('dataset_id'),'dataset_manifest_sha256':digest(dataset_manifest),'dataset_admission':'NOT_GRANTED','formal_thesis_statistics':'NOT_AUTHORIZED','case_id':case['case_id'],'problem_id':problem.problem_id,'reference_context_id':case.get('reference_context_id'),'reference_matrix_id':case.get('reference_matrix_id'),'candidate_count':m,'planning_horizon':k,'legal_relations':[list(e) for e in sorted(actual)],'risk_status':risk_status,'l3_qualification_status':'REFERENCE_DATA_VALID','risk_qualification_status':'PASS','source_sha256':after,'prepared_inputs':{f'{case["case_id"]}_{x}.input':digest(out/f'{case["case_id"]}_{x}.input') for x in ('A','B')}}
        save(out/f'{case["case_id"]}_input_validation.json',validation); return validation
    catalog=load_trusted_catalog(catalog_path); verified=verify_evidence(catalog_path)
    problem=verified['problem']; loaded=plain(problem.loaded); manifest=plain(problem.manifest)
    candidates=loaded['candidates']['candidates']; relations=loaded['relations'];m=len(candidates);k=int(manifest['effective_horizon'])
    require(1 <= k <= m <= 12,'M_K_RANGE_INVALID')
    actual={(int(r['source_node_id']),int(r['target_node_id'])) for r in relations}
    require(actual==legal(m),'LEGAL_EDGE_SET_MISMATCH')
    reference_rows=rows(Path(catalog['dataset']['path'])/'edge_reference_costs.csv')
    reference={(int(r['source_node_id']),int(r['target_node_id'])):float(r['reference_cost']) for r in reference_rows if r['final_status']=='SUCCESS' and r['l2_query_validity']=='L2_QUERY_VALID'}
    require(set(reference)==actual,'REFERENCE_EDGE_SET_MISMATCH')
    risk_sets={}
    for policy,name in [('ORIGINAL_FROZEN_INPUT','risk_features_A.csv'),('CONTROLLED_INPUT_VARIANT','risk_features_B.csv')]:
        rs=rows(Path(catalog['risk_export']['path'])/name)
        require(all(r['problem_id']==problem.problem_id and r['reference_matrix_id']==catalog['dataset']['reference_matrix_id'] and r['risk_input_policy']==policy and r['feature_status']=='VALID' for r in rs),'RISK_IDENTITY_OR_STATUS_INVALID')
        risk_sets[policy]={(int(r['source_node_id']),int(r['target_node_id'])):float(r['risk_score']) for r in rs}
        require(set(risk_sets[policy])==actual,'RISK_EDGE_SET_MISMATCH')
    q=plain(problem.loaded)['configuration']; values=q['values']
    source_files=[Path(catalog['problem']['path'])/n for n in manifest['file_sha256']]
    source_files += [Path(catalog['dataset']['path'])/n for n in ('edge_reference_costs.csv','reference_matrix.csv','reference_manifest.json')]
    source_files += [Path(catalog['risk_export']['path'])/n for n in ('risk_features_A.csv','risk_features_B.csv')]
    before=source_inventory(source_files)
    for label,policy in [('A','ORIGINAL_FROZEN_INPUT'),('B','CONTROLLED_INPUT_VARIANT')]:
        write_input(out/f'historical_{label}.input',problem.problem_id,m,k,loaded['candidates']['robot_pose'],candidates,relations,reference,risk_sets[policy],values)
    after=source_inventory(source_files);require(before==after,'SOURCE_CHANGED_DURING_PREPARATION')
    validation={'schema':'tag_ch2_d0_eval_historical_input_validation_v1','status':'PASS','evidence_type':'HISTORICAL_REAL_INPUT_TECHNICAL_EVAL','capture_metadata_status':'UNRESOLVED','dataset_admission':'NOT_GRANTED','formal_thesis_statistics':'NOT_AUTHORIZED','current_full_evidence_recheck':'STRUCTURE_VERIFIED','problem_id':problem.problem_id,'reference_context_id':catalog['context']['reference_context_id'],'reference_matrix_id':catalog['dataset']['reference_matrix_id'],'candidate_count':m,'planning_horizon':k,'legal_relations':[list(e) for e in sorted(actual)],'risk_policies':sorted(risk_sets),'source_sha256':after,'prepared_inputs':{f'historical_{x}.input':digest(out/f'historical_{x}.input') for x in ('A','B')}}
    save(out/'historical_input_validation.json',validation);return validation

def main():
    p=argparse.ArgumentParser();p.add_argument('--accepted-evidence',type=Path,default=ROOT/'TAG_CH2_C4_3_ACCEPTED_EVIDENCE_V1.json');p.add_argument('--case-manifest',type=Path);p.add_argument('--dataset-manifest',type=Path);p.add_argument('--case-id');p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    print(json.dumps(prepare(a.accepted_evidence,a.output,a.case_manifest,a.case_id,a.dataset_manifest),sort_keys=True));return 0
if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as e:print(json.dumps({'status':'FAIL','error':str(e)},sort_keys=True),file=sys.stderr);raise SystemExit(1)
