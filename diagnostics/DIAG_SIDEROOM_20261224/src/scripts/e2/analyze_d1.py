#!/usr/bin/env python3
"""D1 pilot analysis split by file partition and A/B risk input policy."""
from __future__ import annotations
import argparse,csv,json,math
from pathlib import Path

POLICIES=('ORIGINAL_FROZEN_INPUT','CONTROLLED_INPUT_VARIANT')
def rank(values):
 order=sorted(range(len(values)),key=lambda i:values[i]); out=[0.0]*len(values); i=0
 while i<len(values):
  j=i
  while j+1<len(values) and values[order[j+1]]==values[order[i]]: j+=1
  v=(i+j)/2+1
  for k in range(i,j+1):out[order[k]]=v
  i=j+1
 return out
def spearman(a,b):
 if len(a)<2:return None
 ra,rb=rank(a),rank(b); ma=sum(ra)/len(ra); mb=sum(rb)/len(rb)
 num=sum((x-ma)*(y-mb) for x,y in zip(ra,rb)); den=math.sqrt(sum((x-ma)**2 for x in ra)*sum((y-mb)**2 for y in rb))
 return None if den==0 else num/den
def read_rows(path):
 with path.open(newline='',encoding='utf-8') as h: source=list(csv.DictReader(h))
 out=[]
 for row in source:
  if row.get('d1_eligibility')!='PASS' or row.get('final_status')!='SUCCESS' or row.get('risk_input_policy') not in POLICIES:continue
  try:r={k:float(row[k]) for k in ('risk_score','occupied_ratio','unknown_ratio','cost_exposure','lower_cost','reference_cost','relative_length_distortion')}
  except (KeyError,ValueError):continue
  r.update({'case_id':row['case_id'],'episode_group':row['episode_group'],'risk_input_policy':row['risk_input_policy'],'relation_identity':row['relation_identity'],'undirected_corridor_group':row.get('undirected_corridor_group','')});r['absolute_cost_error']=abs(r['reference_cost']-r['lower_cost']);out.append(r)
 return out
def analyze(rows):
 groups={k:[] for k in ('[0,1/3)','[1/3,2/3)','[2/3,1]')}
 for r in rows:
  if 0<=r['risk_score']<1/3:groups['[0,1/3)'].append(r)
  elif r['risk_score']<2/3:groups['[1/3,2/3)'].append(r)
  elif r['risk_score']<=1:groups['[2/3,1]'].append(r)
 features=('risk_score','occupied_ratio','unknown_ratio','cost_exposure')
 return {'rows':len(rows),'episodes':len({r['episode_group'] for r in rows}),'problems':len({r['case_id'] for r in rows}),'directed_relations':len(rows),'undirected_corridor_groups':len({r['undirected_corridor_group'] for r in rows if r['undirected_corridor_group']}),'correlations_spearman_absolute_cost_error':{f:spearman([r[f] for r in rows],[r['absolute_cost_error'] for r in rows]) for f in features},'risk_bins':{k:{'count':len(v),'mean_absolute_cost_error':sum(r['absolute_cost_error'] for r in v)/len(v) if v else None} for k,v in groups.items()},'classification':'PILOT_DESCRIPTIVE_ANALYSIS','formal_thesis_statistics':'NOT_AUTHORIZED'}
def main():
 p=argparse.ArgumentParser();p.add_argument('--core',type=Path,required=True);p.add_argument('--extended',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True);reports={}
 for partition,path in (('core',a.core),('extended',a.extended)):
  rows=read_rows(path);reports[partition]={}
  for policy in POLICIES:
   chosen=[r for r in rows if r['risk_input_policy']==policy];reports[partition][policy]=analyze(chosen);fields=['case_id','episode_group','risk_input_policy','relation_identity','risk_score','absolute_cost_error','relative_length_distortion']
   with (a.output/f'd1_{partition}_{"A" if policy==POLICIES[0] else "B"}_rows.csv').open('w',newline='',encoding='utf-8') as h:w=csv.DictWriter(h,fieldnames=fields);w.writeheader();w.writerows({k:r.get(k) for k in fields} for r in chosen)
   try:
    import matplotlib.pyplot as plt
    for y,label,suffix in (('absolute_cost_error','absolute unified-cost error','cost'),('relative_length_distortion','relative length distortion','length')):
     plt.figure();plt.scatter([r['risk_score'] for r in chosen],[r[y] for r in chosen],s=8);plt.xlabel('risk_score');plt.ylabel(label);plt.title(f'D1 {partition} {policy} PILOT_DESCRIPTIVE_ANALYSIS');plt.savefig(a.output/f'd1_{partition}_{"A" if policy==POLICIES[0] else "B"}_{suffix}.png',dpi=140);plt.savefig(a.output/f'd1_{partition}_{"A" if policy==POLICIES[0] else "B"}_{suffix}.svg');plt.close()
   except Exception as exc:(a.output/'plot_status.txt').write_text('PLOT_NOT_AVAILABLE:'+str(exc)+'\n')
 with (a.output/'d1_risk_correlation.csv').open('w',newline='',encoding='utf-8') as h:
  w=csv.DictWriter(h,fieldnames=['partition','risk_input_policy','feature','spearman_absolute_cost_error','rows']);w.writeheader()
  for part,pols in reports.items():
   for pol,s in pols.items():
    for feature,value in s['correlations_spearman_absolute_cost_error'].items():w.writerow({'partition':part,'risk_input_policy':pol,'feature':feature,'spearman_absolute_cost_error':value,'rows':s['rows']})
 with (a.output/'d1_risk_descriptive_summary.json').open('w',encoding='utf-8') as h:json.dump(reports,h,indent=2,sort_keys=True);h.write('\n')
 print(json.dumps(reports,sort_keys=True))
if __name__=='__main__':main()
