#!/usr/bin/env bash
set -euo pipefail
usage(){ echo "usage: $0 --selection-dir DIR --configuration FILE --expected-manifest-sha SHA --slot ID --problem-id ID --problem DIR --output DIR [--test-preflight-only | --execute -- RUNNER_ARGS...]" >&2; }
selection_dir= configuration= manifest_sha= slot= problem_id= problem= output= mode=
while (($#)); do case "$1" in
  --selection-dir) selection_dir=$2; shift 2;; --configuration) configuration=$2; shift 2;;
  --expected-manifest-sha) manifest_sha=$2; shift 2;; --slot) slot=$2; shift 2;;
  --problem-id) problem_id=$2; shift 2;; --problem) problem=$2; shift 2;; --output) output=$2; shift 2;;
  --test-preflight-only) mode=test; shift;; --execute) mode=execute; shift; [[ ${1:-} == -- ]] && shift; break;;
  -h|--help) usage; exit 0;; *) usage; exit 2;; esac; done
[[ -d "$selection_dir" && -f "$configuration" && -d "$problem" && -n "$output" && ! -e "$output" && -n "$mode" ]] || { echo INVALID_INPUT >&2; exit 2; }
python3 - "$selection_dir" "$configuration" "$manifest_sha" "$slot" "$problem_id" "$problem" "$output" "$mode" <<'PY'
import hashlib,json,sys
from pathlib import Path
root=Path.cwd();sys.path[:0]=[str(root/'scripts/c4'),str(root/'scripts/c3'),str(root/'scripts/c2')]
from c4_3_pilot_pipeline import validate_frozen_selection
s,c,h,slot,pid,problem,out,mode=sys.argv[1:];cfg=json.loads(Path(c).read_text())
record=validate_frozen_selection(s,cfg['selection_protocol_id'],cfg['capture_configuration_id'],h,slot,pid,problem,allow_test=(mode=='test'))
Path(out).mkdir(parents=True)
payload={'schema':'tag_ch2_c4_reference_entry_preflight_v2','status':'PASS','ros_initialized':False,'compute_path_submissions':0,'selected_record':record,'configuration_sha256':hashlib.sha256(Path(c).read_bytes()).hexdigest(),'execution_authorized':mode=='execute'}
(Path(out)/'reference_entry_preflight.json').write_text(json.dumps(payload,indent=2,sort_keys=True)+'\n')
PY
if [[ $mode == test ]]; then exit 0; fi
python3 scripts/c3/c3_c3_full_m2_action.py --problem "$problem" --output "$output/c3" "$@"
