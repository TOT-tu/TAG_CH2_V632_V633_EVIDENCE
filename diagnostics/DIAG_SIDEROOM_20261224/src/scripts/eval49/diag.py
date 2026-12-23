import batch as b,sys
from contracts import *
from scripts.e2.scene_start_audit import calibrate
s=plan()
if sys.argv[1]=='check':
 for r in s:
  validate_request(r)
  for k,v in [('seed',1),('method','ME'),('run_id',650001)]:
   try:validate_request(dict(r,**{k:v}))
   except ValueError:continue
   raise RuntimeError(k)
 a=calibrate('corridor')[0];print(a['starts']['C3'],a['cells'],flush=True)
 assert a['cells']==28527 and a['starts']['C3']['straight_30cm_clear']
 b.check(s);print('PREFLIGHT_PASS 2')
else:
 r,=[i for i in s if i['method']==sys.argv[1]]
 if r==s[1]: require(read(b.RUNS/s[0]['run_id']/'receipt.json')['state']=='RECORDED','ORDER')
 require(b.attempt(b.RUNS,r)['state']=='RECORDED','HOLD')
