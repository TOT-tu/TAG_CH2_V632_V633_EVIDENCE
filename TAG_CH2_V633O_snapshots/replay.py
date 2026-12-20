"""Diagnose a failed snapshot gate. No reconstruction of missing ROS data."""
from pathlib import Path
import json,re,tempfile
from scripts.e2.nav_stall_observer import PassiveObserver
if not __debug__:raise RuntimeError
e=Path("../TAG_CH2_V633O_endpoint/runs/B1J_87069/episode")
d=e/'nav_diagnostic'
def rows(p):return [json.loads(x) for x in p.read_text().splitlines()]
cfg=json.loads((e/'nav_stall_observer_effective_config.json').read_text())
s=json.loads((d/'observer_status.json').read_text())
assert s['status']=='PARTIAL' and s['truncation_reasons']==['COSTMAP_RECORDING_TRUNCATED']
assert s['dropped_count']==s['invalid_message_count']==0
goals=re.findall(r'NavigateToPose goal accepted goal_uuid=(\w+)',(e/'frontier_explorer.log').read_text())
snap=rows(d/'costmap_snapshots/snapshot.jsonl')
assert len(goals)==17 and [x['goal_uuid'] for x in snap]==goals[:16]
assert all(x['snapshot_reason']=='GOAL_ACTIVE' for x in snap)
assert json.loads((e/'metrics/episode_metric_admission.json').read_text())['collector_return_goal_uuid']==goals[-1]
print('missing GOAL_ACTIVE for return',goals[-1],s['category_bytes'])
status=rows(d/'navigate_status.jsonl')
for cap in (16,128):
    with tempfile.TemporaryDirectory() as tmp:
        assert cfg['limits']['max_costmap_snapshots_per_episode']==16
        config=json.loads(json.dumps(cfg))
        candidate=json.loads(Path("../tag_ch2_ws/scripts/e2/nav_stall_observer_bookstore_velocity_v1.json").read_text())
        if cap==128: config=candidate
        assert config["limits"]["max_costmap_snapshots_per_episode"]==cap
        o=PassiveObserver(tmp,'test','test',config)
        # Reuse the last available payload as synthetic data for every goal.
        o.latest_costmap=snap[-1]['payload']
        for row in status:o.observe_status(row['dispatch_id'],row['event_type'],row['goal_uuid'])
        o.close()
        assert o.snapshot_count==min(cap,17) and o.costmap_truncated==(cap==16)
        print('synthetic fixed raster, real statuses',len(status),'cap',cap,'stored',o.snapshot_count,'truncated',o.costmap_truncated)
