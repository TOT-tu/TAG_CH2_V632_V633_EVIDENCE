#!/usr/bin/env python3
"""Build a conservative medium-M planning list from the tracked inventory."""
import argparse,csv
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--inventory',type=Path);p.add_argument('--case-inventory',type=Path);p.add_argument('--capture',type=Path);p.add_argument('--relations',type=Path);p.add_argument('--output',type=Path,required=True);a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
 if a.capture:
  rows=list(csv.DictReader(a.capture.open(newline='',encoding='utf-8')))
  rels=list(csv.DictReader(a.relations.open(newline='',encoding='utf-8'))) if a.relations else []
 else: rows=list(csv.DictReader(a.inventory.open(newline='',encoding='utf-8'))); rels=[]
 case_status={}
 if a.case_inventory:
  for x in csv.DictReader(a.case_inventory.open(newline='',encoding='utf-8')):case_status[x.get('problem_id')]=x.get('source_status','NOT_VERIFIED')
 selected=[]
 for r in rows:
  try:m=int(r['M'])
  except (KeyError,ValueError):continue
  if 4<=m<=8:
   rr=[x for x in rels if x.get('problem_id')==r['problem_id']]; finite=sum(x.get('final_status')=='SUCCESS' and x.get('reference_qualification')=='RELATION_EVIDENCE_VALID' for x in rr); no_path=sum(x.get('final_status')=='NO_VALID_PATH' for x in rr); total=m*m; status=case_status.get(r['problem_id'],r.get('source_status','PASS' if str(r.get('complete_risk_input')).lower()=='true' else 'NOT_VERIFIED')); selected.append({'case_id':r.get('case_id',r['problem_id']),'episode_id':r.get('episode_group',r.get('episode_id')),'problem_id':r['problem_id'],'M':m,'K':r['K'],'legal_directed_relations':r.get('relation_count',r.get('expected_relation_count',total)),'existing_finite_reference_count':finite if rr else 'NOT_VERIFIED','trusted_no_valid_path_count':no_path if rr else 'NOT_VERIFIED','missing_reference_count':(total-finite-no_path) if rr else 'NOT_VERIFIED','source_status':status,'selection_status':'CANDIDATE_REQUIRES_REFERENCE_REVIEW' if status=='PASS' else 'EXCLUDED_UNVERIFIED_SOURCE'})
 fields=['case_id','episode_id','problem_id','M','K','legal_directed_relations','existing_finite_reference_count','trusted_no_valid_path_count','missing_reference_count','source_status','selection_status']
 for name in ('medium_problem_inventory.csv','reference_query_supplement_plan.csv'):
  with (a.output/name).open('w',newline='',encoding='utf-8') as h:w=csv.DictWriter(h,fieldnames=fields);w.writeheader();w.writerows(selected)
 print('candidates',len(selected))
if __name__=='__main__':main()
