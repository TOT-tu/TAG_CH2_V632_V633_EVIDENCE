"""Separate the TF observation at timeout from the next-goal position proxy."""
import json
import math
import re
import sys
from pathlib import Path
from contracts import read, require
from audit import rows


def check(root):
    e = root/'649033/episode'
    events = rows(e/'timeline.jsonl')
    chosen = [x['xy'] for x in events if x['kind']=='WFD_SELECTION']
    sent = [[x['x'],x['y']] for x in events if x['kind']=='SUBMIT']
    nav = re.findall(r'Begin navigating from current location \(([^)]+)\) to \(([^)]+)\)',
                     (e/'benchmark.log').read_text())
    require(len(nav)==len(sent)==7 and chosen==sent,'SELECTION')
    for (_,target),goal in zip(nav,sent):
        require(max(abs(a-b) for a,b in zip(map(float,target.split(',')),goal))<=.00501,'NAV_COORD')
    tf = read(e/'metrics/full_map_artifacts/numeric_tf_samples.json')['samples']['terminal_failure_last_valid']
    require(tf['status']=='PASS','TF')
    m,o = tf['map_to_odom'],tf['odom_to_base']
    def yaw(t):
        return 2*math.atan2(*t['rotation_xyzw'][2:])
    a = yaw(m)
    x,y,_ = o['translation_xyz']
    nx,ny,_ = m['translation_xyz']
    pose = [nx+math.cos(a)*x-math.sin(a)*y,ny+math.sin(a)*x+math.cos(a)*y]
    proxy = list(map(float,nav[6][0].split(',')))
    cancel = next(x for x in rows(e/'nav_diagnostic/navigate_status.jsonl') if x['event_type']=='CANCELED')
    text = (root/'649004/episode/me.log').read_text()
    targets = re.findall(r'ME_SUBMIT ([-.\d]+) ([-.\d]+)',text)
    return dict(global_costmap='NOT_RECORDED',nav_xy_verified_at_log_precision=len(nav),
                sixth=dict(goal=sent[5],next_start=proxy,proxy_distance_m=math.dist(proxy,sent[5]),
                           terminal_yaw='NOT_RECORDED'),
                seventh=dict(goal=sent[6],near_timeout=pose,distance_m=math.dist(pose,sent[6]),
                             yaw_relative_to_zero_rad=math.remainder(a+yaw(o),2*math.pi),
                             transform_offsets_s=[(t['stamp_ns']-cancel['latest_clock_ns'])/1e9 for t in (m,o)]),
                me_last_two_submissions=targets[-2:],me_exact_blacklist_entry='NOT_LOGGED')


if __name__=='__main__':
    print(json.dumps(check(Path(sys.argv[1])),indent=2))
