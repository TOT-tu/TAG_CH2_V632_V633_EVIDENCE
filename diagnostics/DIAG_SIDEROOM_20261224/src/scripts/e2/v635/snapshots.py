"""Check effective limits, activation coverage and shutdown from archived files."""
from pathlib import Path
import json, re, sys
if not __debug__:
    raise RuntimeError("assertions disabled")
e = Path(sys.argv[1]) / "episode"
d = e / "nav_diagnostic"
def load(path):
    return json.loads(path.read_bytes())
limit = load(e / "nav_stall_observer_effective_config.json")["limits"]
assert limit["max_costmap_snapshots_per_episode"] == 128
assert limit["max_costmap_bytes_per_episode"] == 40 * 1024**2
status = load(d / "observer_status.json")
assert status["output_complete"] and status["flush_complete"] and status["shutdown_observed"]
assert not status["truncated"] and not status["truncation_reasons"]
goals = re.findall(r"NavigateToPose goal accepted goal_uuid=(\w+)", (e / "frontier_explorer.log").read_text())
snap = d / "costmap_snapshots/snapshot.jsonl"
rows = [json.loads(s) for s in snap.read_text().splitlines()]
assert 0 < len(rows) <= 128 and len(rows) == status["record_counts"]["costmap_snapshots/snapshot.jsonl"]
assert snap.stat().st_size == status["category_bytes"]["costmap"] <= limit["max_costmap_bytes_per_episode"]
active = [r["goal_uuid"] for r in rows if r["snapshot_reason"] == "GOAL_ACTIVE"]
stall = [r["goal_uuid"] for r in rows if r["snapshot_reason"] == "FIRST_STALL_PROXY"]
assert goals and active == goals, (active, goals)
assert len(stall) == len(set(stall)) and set(stall) <= set(goals)
assert len(rows) == len(active) + len(stall)
assert (None if len(sys.argv)>2 else active[-1]) == load(e / "metrics/episode_metric_admission.json")["collector_return_goal_uuid"]
print("active",len(active),"stall",len(stall),"bytes",snap.stat().st_size,"last",active[-1])
