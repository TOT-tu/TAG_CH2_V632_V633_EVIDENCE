"""Descriptive statistics plus exact paired two-sided sign randomization on ranks."""
import numpy as np
from scipy.stats import rankdata,binomtest
from itertools import product
import csv,statistics
from pathlib import Path
root=Path(__file__).resolve().parent
def signed(d):
    a=np.round(d,9);a=a[a!=0]
    if not len(a):return 1.,0.,0.
    ranks=rankdata(np.abs(a));score=abs(np.sign(a)@ranks)
    p=sum(abs(np.dot(s,ranks))>=score for s in product([-1,1],repeat=len(a)))/2**len(a)
    return p,(np.sum(ranks)-score)/2,(np.sign(a)@ranks)/sum(ranks)
def desc(name,a):
    return {name+'_n':len(a),name+'_mean':statistics.mean(a) if a else '',name+'_sd':statistics.stdev(a) if len(a)>1 else '',name+'_median':statistics.median(a) if a else ''}
def report(rows):
    result=[]
    for st in ('ALL','SR_LL','SR_UR'):
        data={(r['start'],r['seed'],r['method']):r for r in rows if st=='ALL' or r['start']==st}
        blocks=sorted({k[:2] for k in data})
        for field in ('endpoint','exited_room','returned_to_room','reentered_after_exit','first_return','reg20','reg15','roi','explore_distance_m','explore_time_s','return_time_s','total_time_s','nav_goals_total','explore_goals','return_retries','large90','reverse120','no_progress_cancels','nav2_recoveries','nav2_progress_failures'):
            binary=field in ('endpoint','exited_room','returned_to_room','reentered_after_exit','first_return','reg20','reg15')
            def val(b,m):
                x=data[b+(m,)]
                if binary:return int(x[field] in (True,'PASS','True','1'))
                if x[field] in ('',None):return None
                if field in ('explore_distance_m','explore_time_s','return_time_s','total_time_s','large90','reverse120') and x['endpoint']!='PASS':return None
                return float(x[field])
            a,j=([val(b,m) for b in blocks] for m in ('O12','JDA'))
            d=[y-x for x,y in zip(a,j) if x!=None and y!=None]
            if binary:
                n=sum(bool(v) for v in d);p=binomtest(sum(v>0 for v in d),n).pvalue if n else 1.;w=rb=''
            elif d:p,w,rb=signed(d)
            else:p=w=rb=''
            result.append(dict(start=st,metric=field,**desc('O12',[x for x in a if x!=None]),**desc('JDA',[x for x in j if x!=None]),**desc('delta',d),positive=sum(x>0 for x in d),negative=sum(x<0 for x in d),test='exact_McNemar' if binary else 'exact_Wilcoxon',W=w,rank_biserial=rb,p_two_sided=p))
    return result
if __name__=='__main__':
    assert signed([0,0])[0]==1 and signed([1,1,2,3])[0]==.125 and signed([-1,1])[0]==1
    rows=list(csv.DictReader((root/'runs_v657_16.csv').open()))
    assert len(rows)==16
    stats=report(rows)
    with (root/'summary_v657.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=stats[0]);w.writeheader();w.writerows(stats)
