#!/usr/bin/env python3
"""Inventory possible coverage resources without asserting map truth."""
import argparse,hashlib,json
from pathlib import Path
def sha(p):
 h=hashlib.sha256();
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1<<20),b''):h.update(b)
 return h.hexdigest()
def main():
 p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);a=p.parse_args();
 candidates=[]
 for root in (Path('/home/robot'),Path('/opt/benchmark_ws')):
  if not root.exists():continue
  for pat in ('**/*bookstore*.world','**/*bookstore*.yaml','**/*fixed_map.yaml'):
   for f in root.glob(pat):
    if f.is_file(): candidates.append({'path':str(f),'sha256':sha(f)})
 result={'schema':'tag_ch2_e2_bookstore_resource_check_v1','coverage_reference':'NOT_VERIFIED','reason':'No candidate was independently proven to be a fixed common free-space reference with verified frame alignment.','candidates':candidates[:100],'formal_coverage_stop_allowed':False}
 a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
 print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
