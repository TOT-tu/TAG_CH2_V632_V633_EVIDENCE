"""Compare movement from /odom with TF, without interpreting odometry as map pose."""
import csv, json, math, sys
from pathlib import Path
p=Path(sys.argv[1])/'episode'
records=[json.loads(l) for l in (p/'nav_diagnostic/odom_pose.jsonl').read_text().splitlines()]
events=[json.loads(l) for l in (p/'metrics/episode_boundary_events.jsonl').read_text().splitlines()]
origin=events[0]['sim_time_ns']
assert events[0]['event']=='EXPLORATION_STARTED'
samples=[(v['header_stamp_ns'],v['payload']['position']['x'],v['payload']['position']['y'])
         for v in records if v['record_validity']=='VALID' and v['header_stamp_ns']>=origin]
t0,x,y=samples[0]
assert t0-origin<500000000
tmove=next(t for t,a,b in samples if math.hypot(x-a,y-b)>=.30)
last=next(t for t,a,b in reversed(samples) if math.dist((a,b),samples[-1][1:])>.02)
print('odom',len(samples),'first_30cm_s',round((tmove-origin)/1e9,4),'last_2cm_window_s',round((samples[-1][0]-last)/1e9,4))
with (p/'metrics/episode_timeseries.csv').open() as f:
    rows=list(csv.DictReader(f))
print('series_end',rows[-1]['sim_time_s'],rows[-1]['distance_m'])
print('end_odom_xy',samples[-1][1:])
