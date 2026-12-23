import csv
from pathlib import Path
from itertools import product
seeds=(20264802,20264808,20264814,20264820)
starts=('SR_LL','SR_UR')
rows=[]
for j,start in enumerate(starts):
 for i,seed in enumerate(seeds):
  methods=['O12','JDA'] if (i+j)%2==0 else ['JDA','O12']
  for k,method in enumerate(methods,1):
   n='CH2_V657_SR_'+str(657001+len(rows))
   rows.append(dict(run_id=n,slot=n,episode_id=n,scene='corridor',block=f'{start}-N{i+1}',start=start,seed=seed,method=method,order=str(k),status='V657_CORRIDOR_SIDEROOM'))
assert len(rows)==len(set(x['run_id'] for x in rows))==16
assert set(product(starts,seeds,['O12','JDA']))=={(r['start'],r['seed'],r['method']) for r in rows}
with Path(__file__).with_name('schedule.csv').open('x') as out:
 w=csv.DictWriter(out,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
