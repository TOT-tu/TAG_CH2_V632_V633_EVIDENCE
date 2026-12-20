"""Review V6.33C gate, request and endpoint observations from one closed pilot."""
import collections
import hashlib
import json
from pathlib import Path
import re
import sys

if not __debug__:
    raise RuntimeError("Assertions required")

p = Path(sys.argv[1]).resolve()
e = p / "episode"
def read(path):
    return json.loads(path.read_bytes())

identity = read(p.with_suffix(".identity.json"))["entry"]
registry = read(Path.home() / "TAG_CH2_RUN_ID_REGISTRY.json")["reservations"]
assert [r for r in registry if r.get("plan_key") == identity["plan_key"]] == [identity]
assert identity["output"] == str(p) and identity["run_id"] == int(p.name.split("_")[1])
expected = {"B2O": "ORIGINAL_MRTSP", "B1J": "FULL_PLANCOST_DA_DIRECTION_V1", "C1J": "FULL_PLANCOST_DA_DIRECTION_V1"}[p.name[:3]]
request = read(e / "episode_request.json")
assert request["algorithm_id"] == expected
assert request["formal_episode_admission"] == "NOT_ADMITTED" and request["engineering_pilot"]
core = "/validation/install/frontier_exploration_ros2/lib/libfrontier_exploration_ros2_core.so"
assert core in read(e / "explorer_process_identity.json")["mapped_project_files"]
deploy = p.parents[1] / "deploy"
print("mapped core SHA256", hashlib.sha256((deploy / core.split("/validation/")[1]).read_bytes()).hexdigest())
params = read(e / "prestart_parameter_readback.json")["parameter_results"]
f = {row["name"]: row["actual_value"] for row in params["/frontier_explorer"]}
assert f["goal_skip_on_blocked_goal"] and f["occ_threshold"] == 65
native = expected == "ORIGINAL_MRTSP"
if native:
    assert (f["mrtsp_solver"], f["dp_solver_candidate_limit"], f["dp_planning_horizon"]) == ("dp", 12, 8)
log = (e / "frontier_explorer.log").read_text()
mode = read(p.parents[1] / (p.name[:3]+".mode.json"))
assert mode["tag_ch2_decision_mode"] == f["tag_ch2_decision_mode"]
assert mode["tag_ch2_candidate_export_enabled"] == f["tag_ch2_candidate_export_enabled"]
assert not mode["tag_ch2_baseline_fallback_enabled"] and not mode["tag_ch2_legacy_decision_path_enabled"]
strategy = mode["tag_ch2_selection_strategy"]
if native:
    assert "Sending frontier goal (mrtsp)" in log and "Sending TAG_CH2 unified" not in log
    assert not (e / "tag_ch2_process_identity.json").exists()
    assert strategy == f["tag_ch2_selection_strategy"] == "original_mrtsp" and "FULL_ENDPOINTS" not in log
else:
    assert strategy == expected
prefix = "MRTSP_ENDPOINTS" if strategy == "original_mrtsp" else "FULL_ENDPOINTS"
print("mode", mode["tag_ch2_decision_mode"], "strategy", strategy, "label", prefix)
print("strategy_alignment", "FAIL" if native and strategy != "original_mrtsp" else "PASS")
audits = re.findall(prefix + r" map=(\d+) global=(\d+) invalid=(\d+) clusters=(\d+) excluded=(\d+) raw_rejections=(\d+) global_rejections=(\d+)", log)
assert audits
print("audit_rows", len(audits), "sum_over_logged_searches",
      dict(zip(["invalid", "clusters", "excluded", "raw_rejections", "global_rejections"],
               [sum(map(int, col)) for col in list(zip(*audits))[2:]])))
checks = collections.Counter()
for line in log.splitlines():
    if "FRONTIER_GRID_CHECK " not in line:
        continue
    d = dict(t.split("=",1) for t in line.split() if "=" in t)
    checks[d["phase"], d["result"]] += 1
    if d["phase"] == "dispatch" and d["result"] == "PASS":
        assert 0 <= int(d["global_cost"]) < 65
        assert int(d["threshold"]) == 65
        assert (int(d["decision"]) == 0) == native
print("grid_checks", checks)
assert checks["dispatch", "PASS"] > 0
print("wait_summaries", log.count("ENDPOINT_WAIT reason="), "log_bytes", len(log.encode()))
assert "ENDPOINT_WAIT_EXHAUSTED" not in log
a,b = [read(e / ("environment_readiness" + suffix + ".json")) for suffix in ("", "_stable")]
print("stable_gap_s", (b["checked_ns"] - a["checked_ns"])/1e9)
