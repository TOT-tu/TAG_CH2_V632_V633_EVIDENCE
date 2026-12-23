"""Validate the recovery of the sole permitted read-only lifecycle timeout."""
import json
from pathlib import Path
from readiness_responses import ERROR,READ,NODES,SAMPLES,fresh,check


def lifecycle(root, *, stability_s=10):
    lines = (root/'benchmark.log').read_text(errors='replace').splitlines()
    errors = [s for s in lines if ERROR.search(s)]
    check(lines and len(errors)<=1,'MULTIPLE_RPC_FAILURES')
    first,stable = [json.loads((root/(name+'.json')).read_bytes())
                    for name in ('environment_readiness','environment_readiness_stable')]
    check(first['guard_pid']==stable['guard_pid']>0 and
          stable['phase_started_ns']-first['checked_ns']>=stability_s*1e9,'PHASE_CONTINUITY')
    for r in (first,stable):
        check(r['status']=='PASS' and r['lifecycle_states']==dict.fromkeys(NODES,3)
              and r['compute_path_to_pose_ready'] and r['navigate_to_pose_ready']
              and len(r['transforms'])==3 and all(r['transforms'].values())
              and set(r['active_request_wall_ns'])==NODES,'NOT_ACTIVE')
        check(r['clock_advancing'] and set(r['samples'])==SAMPLES and
              all(x['received']>=r['phase_started_ns'] and fresh(x,r['checked_ns'],r['clock_last_ns'])
                  for x in r['samples'].values()),'STALE_SAMPLE')
    check(all(stable['active_request_wall_ns'][n]>first['active_request_wall_ns'][n]
              for n in NODES),'REUSED_RESPONSE')
    if errors:
        m = READ.search(errors[0])
        check(m and m[2] in NODES and 'change_state' not in errors[0],'NON_READ_RPC_ERROR')
        check(min(stable['active_request_wall_ns'].values())>int(float(m[1])*1e9),'NO_RECOVERY')
    return errors
