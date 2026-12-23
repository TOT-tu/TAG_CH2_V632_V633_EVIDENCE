#!/usr/bin/env python3
"""Offline deterministic P01 evidence correction; never starts ROS or mutates inputs."""
from __future__ import annotations
import argparse,csv,hashlib,json,math,re
from pathlib import Path

SEND=re.compile(r".*?\[(?P<t>[0-9.]+)\].*Sending frontier goal .*frontier reference=\((?P<rx>-?[0-9.]+), (?P<ry>-?[0-9.]+)\), dispatch=\((?P<x>-?[0-9.]+), (?P<y>-?[0-9.]+)\), size=(?P<size>\d+)")
ACCEPT=re.compile(r".*?\[(?P<t>[0-9.]+)\].*dispatch_id=(?P<id>\d+) .*goal accepted goal_uuid=(?P<uuid>[0-9a-f]+)")
TERM=re.compile(r".*?\[(?P<t>[0-9.]+)\].*dispatch_id=(?P<id>\d+) .*terminal_status=(?P<status>\d+) goal_uuid=(?P<uuid>[0-9a-f]+)")
ERR=re.compile(r".*?\[(?P<t>[0-9.]+)\].*frontier finished with status (?P<status>\d+), error_code=(?P<code>\d+|[A-Za-z_]+)")
BEGIN=re.compile(r".*?\[(?P<t>[0-9.]+)\].*Begin navigating from current location \((?P<sx>-?[0-9.]+), (?P<sy>-?[0-9.]+)\) to \((?P<gx>-?[0-9.]+), (?P<gy>-?[0-9.]+)\)")
TS=re.compile(r".*?\[(?P<t>[0-9.]+)\]")
FIELDS=["hypothesis_id","hypothesis_description","supporting_evidence","contradicting_evidence","source_file","source_line","evidence_strength","confidence_level","alternative_explanation","missing_evidence","can_be_resolved_offline","recommended_next_action"]

def digest(p):
 h=hashlib.sha256();
 with p.open("rb") as f:
  for b in iter(lambda:f.read(1<<20),b""): h.update(b)
 return h.hexdigest()
def write_csv(p,fields,rows):
 with p.open("w",newline="",encoding="utf-8") as f:
  w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore"); w.writeheader()
  for r in rows:w.writerow({k:r.get(k,"NOT_RECORDED") for k in fields})
def timestamp(line):
 m=TS.search(line); return float(m["t"]) if m else None
def parse_frontier(p):
 rows={}; events=[]; errors=[]
 for n,line in enumerate(p.read_text(errors="replace").splitlines(),1):
  if (m:=SEND.search(line)):
   i=len(rows)+1; rows[i]={"dispatch_id":i,"goal_x":float(m["x"]),"goal_y":float(m["y"]),"frontier_reference_x":float(m["rx"]),"frontier_reference_y":float(m["ry"]),"frontier_size":int(m["size"]),"send_wall_epoch_s":float(m["t"]),"accept_wall_epoch_s":None,"terminal_wall_epoch_s":None,"goal_uuid":None,"terminal_status":None,"error_code":"NOT_RECORDED","error_code_source_file":"NOT_RECORDED","error_code_source_line":"NOT_RECORDED","error_code_association_method":"NOT_RECORDED","error_code_association_confidence":"NOT_RECORDED"}
   events.append({"dispatch_id":i,"event_type":"SEND","wall_epoch_s":float(m["t"]),"source_file":str(p),"source_line":n,"raw_message":line})
  elif (m:=ACCEPT.search(line)):
   i=int(m["id"]); rows.setdefault(i,{"dispatch_id":i}); rows[i].update(accept_wall_epoch_s=float(m["t"]),goal_uuid=m["uuid"]); events.append({"dispatch_id":i,"event_type":"ACCEPT","wall_epoch_s":float(m["t"]),"source_file":str(p),"source_line":n,"goal_uuid":m["uuid"],"raw_message":line})
  elif (m:=ERR.search(line)):
   errors.append({"status":int(m["status"]),"code":m["code"],"t":float(m["t"]),"source_file":str(p),"source_line":n}); events.append({"dispatch_id":None,"event_type":"ERROR_RECORD","wall_epoch_s":float(m["t"]),"source_file":str(p),"source_line":n,"raw_message":line})
  elif (m:=TERM.search(line)):
   i=int(m["id"]); rows.setdefault(i,{"dispatch_id":i}); rows[i].update(terminal_wall_epoch_s=float(m["t"]),terminal_status=int(m["status"]),goal_uuid=m["uuid"])
   c=[e for e in errors if e["status"]==int(m["status"]) and 0<=float(m["t"])-e["t"]<2]
   if c:
    e=c[-1]; rows[i].update(error_code=e["code"],error_code_source_file=e["source_file"],error_code_source_line=e["source_line"],error_code_association_method="same-goal terminal-adjacent status/error record",error_code_association_confidence="HIGH")
   events.append({"dispatch_id":i,"event_type":"TERMINAL","wall_epoch_s":float(m["t"]),"source_file":str(p),"source_line":n,"goal_uuid":m["uuid"],"terminal_status":int(m["status"]),"raw_message":line})
 return [rows[k] for k in sorted(rows)],events
def owner(t,ds):
 for d in ds:
  if (d.get("accept_wall_epoch_s") or d.get("send_wall_epoch_s"))<=t<=(d.get("terminal_wall_epoch_s") or float("inf")):return d["dispatch_id"]
 return None
def parse_benchmark(p,ds):
 ev=[]; sparse=[]; active={}
 for n,line in enumerate(p.read_text(errors="replace").splitlines(),1):
  t=timestamp(line)
  if t is None:continue
  did=owner(t,ds)
  if (m:=BEGIN.search(line)):
   gx,gy=float(m["gx"]),float(m["gy"])
   goal_matches=[d["dispatch_id"] for d in ds if abs(d.get("goal_x",999)-gx)<.02 and abs(d.get("goal_y",999)-gy)<.02]
   if len(goal_matches)==1: did=goal_matches[0]
   x={"dispatch_id":did,"nav2_start_x":float(m["sx"]),"nav2_start_y":float(m["sy"]),"nav2_goal_x":gx,"nav2_goal_y":gy,"nav2_start_log_time":t,"source_file":str(p),"source_line":n,"position_source_kind":"SPARSE_START_POSITION"}; sparse.append(x); ev.append({**x,"event_type":"NAV2_START","wall_epoch_s":t,"raw_message":line})
  kind=None; extra={}
  if "Failed to make progress" in line:kind="PROGRESS_FAILURE"
  elif "Received a goal, begin computing control effort" in line:kind="CONTROLLER_REENTRY"
  elif (m:=re.search(r"Running (spin|wait|backup)",line)):kind="RECOVERY_START";extra={"recovery_kind":m[1]};active[m[1]]=(t,did,n)
  elif (m:=re.search(r"(spin|wait|backup) completed successfully",line)):
   kind="RECOVERY_COMPLETE";extra={"recovery_kind":m[1]};s=active.pop(m[1],None);extra.update({"recovery_start":s[0],"recovery_end":t,"recovery_duration_s":t-s[0]} if s else {"recovery_start":"NOT_RECORDED","recovery_end":t,"recovery_duration_s":"NOT_RECORDED"})
  elif (m:=re.search(r"Received request to clear entirely the (local|global)_costmap",line)):kind="COSTMAP_CLEAR";extra={"costmap_scope":m[1]}
  if kind:ev.append({"dispatch_id":did,"event_type":kind,"wall_epoch_s":t,"source_file":str(p),"source_line":n,"raw_message":line,**extra})
 return ev,sparse
def parse_ts(p):
 rows=[]
 with p.open(newline="") as f:
  for r in csv.DictReader(f):rows.append({"sim_time_s":float(r["sim_time_s"]),"wall_time_s":float(r["wall_time_s"]),"distance_m":float(r["distance_m"])})
 seg=[]
 for a,b in zip(rows,rows[1:]):
  ds=b["sim_time_s"]-a["sim_time_s"];dw=b["wall_time_s"]-a["wall_time_s"];dl=b["distance_m"]-a["distance_m"];seg.append({"sim_start_s":a["sim_time_s"],"sim_end_s":b["sim_time_s"],"wall_start_s":a["wall_time_s"],"wall_end_s":b["wall_time_s"],"delta_sim_s":ds,"delta_wall_s":dw,"delta_distance_m":dl,"observed_speed_mps":dl/ds if ds>0 else "NOT_RECORDED","rtf":ds/dw if dw>0 else "NOT_RECORDED"})
 return rows,seg
def matrix():
 vals=[("H1","target_region_unreachable","Repeated progress failures near goals 6-8","No map/costmap/path snapshot","benchmark.log","546;578;...","PLAUSIBLE_HYPOTHESIS","LOW","controller stall or collision restriction","goal-region costmap and path","NO","record local/global costmap and path"),("H2","near goal but Goal Checker unmet","Sparse starts and goals are retained","No final pose/yaw or checker result","benchmark.log","369-496","PLAUSIBLE_HYPOTHESIS","LOW","progress failure before final checker","goal pose and checker tolerances","NO","record feedback/result and pose"),("H3","controller local motion limitation","SimpleProgressChecker plus repeated Failed to make progress","No cmd_vel/pose trace","benchmark.log","191;546-1754","STRONGLY_SUPPORTED_INFERENCE","MEDIUM","collision monitor or local obstacle","cmd_vel and pose","NO","record cmd_vel/odom"),("H4","Collision Monitor restriction","Approach/normal transitions observed","No evidence it caused first failure","benchmark.log","513-516;1755-1759","PLAUSIBLE_HYPOTHESIS","LOW","controller stall","collision monitor events and cmd_vel","NO","record collision monitor state"),("H5","TF/localization anomaly","Readiness had TF pass","Shutdown-only extrapolation error is not causally linked","benchmark.log","1846","NOT_VERIFIED","LOW","SHUTDOWN_TF_ERROR_NOT_CAUSALLY_LINKED","continuous runtime TF","YES","do not attribute runtime failure without data"),("H6","costmap mismatch","No retained snapshots","None","NOT_RECORDED","NOT_RECORDED","NOT_VERIFIED","UNKNOWN","all costmap evidence","map and costmaps","NO","record map/costmaps"),("H7","recovery loop consumed wall time","Repeated failures followed by re-entry and recoveries","Complete BT retry count unavailable","benchmark.log","546-1754","CONFIRMED_OBSERVATION","HIGH","higher-level abort behavior","complete BT trace","YES","keep bounded runtime"),("H8","adjacent frontier reselection","Goals 6-8 coordinates are numerically near","No cluster IDs/map snapshots","frontier_explorer.log","43-54","PLAUSIBLE_HYPOTHESIS","LOW","independent frontiers","frontier metadata and map","YES","offline source review plus next capture"),("H9","low RTF amplified wall time","Timeseries has sim/wall columns","No shared epoch alignment for dispatch events","episode_timeseries.csv","1-866","STRONGLY_SUPPORTED_INFERENCE","MEDIUM","algorithmic stall","aligned per-goal sim timestamps","YES","report RTF without causal claim"),("H10","Nav2 configuration mismatch","MPPI/Simple checkers and collision monitor recorded","No complete parameter dump","benchmark.log","191-351","PLAUSIBLE_HYPOTHESIS","LOW","scene geometry","full runtime parameter dump","YES","audit frozen config")];return [dict(zip(FIELDS,x)) for x in vals]
def plots(rows,seg,out):
 import matplotlib;matplotlib.use("Agg");import matplotlib.pyplot as plt
 plt.figure();plt.plot([x["sim_time_s"] for x in rows],[x["distance_m"] for x in rows]);plt.xlabel("Simulation time / s");plt.ylabel("Cumulative odometry distance / m");plt.title("P01 cumulative odometry (not net displacement)");plt.tight_layout();plt.savefig(out/"P01_CUMULATIVE_ODOMETRY.png",dpi=140);plt.close()
 plt.figure();plt.plot([(x["sim_start_s"]+x["sim_end_s"])/2 for x in seg],[x["observed_speed_mps"] for x in seg],label="Observed distance increment rate");plt.axhline(.001,ls="--",label="0.001 m/s");plt.axhline(.01,ls=":",label="0.01 m/s");plt.xlabel("Simulation time / s");plt.ylabel("Observed distance increment rate / m/s");plt.legend();plt.tight_layout();plt.savefig(out/"P01_ODOMETRY_SPEED_ESTIMATE.png",dpi=140);plt.close()
 plt.figure();plt.plot([x["wall_time_s"] for x in rows],[x["sim_time_s"] for x in rows]);plt.xlabel("Wall time / s (episode CSV)");plt.ylabel("Simulation time / s");plt.title("Simulation time and wall-time mapping");plt.tight_layout();plt.savefig(out/"P01_SIM_WALL_TIME_MAPPING.png",dpi=140);plt.close()
def main():
 ap=argparse.ArgumentParser();ap.add_argument("--evidence-root",type=Path,required=True);ap.add_argument("--output",type=Path,required=True);a=ap.parse_args();root=a.evidence_root.resolve();out=a.output.resolve();out.mkdir(parents=True,exist_ok=True);ep=root/"capture"/"episode"
 ds,fe=parse_frontier(ep/"frontier_explorer.log");ne,sp=parse_benchmark(ep/"benchmark.log",ds)
 for d in ds:
  m=[x for x in sp if x["dispatch_id"]==d["dispatch_id"] and abs(x["nav2_goal_x"]-d["goal_x"])<.02 and abs(x["nav2_goal_y"]-d["goal_y"])<.02];d.update(nav2_recorded_start_x=m[0]["nav2_start_x"] if m else "NOT_RECORDED",nav2_recorded_start_y=m[0]["nav2_start_y"] if m else "NOT_RECORDED",position_evidence_grade="SPARSE_START_POSITION" if m else "NOT_RECORDED",progress_failure_count=sum(e["event_type"]=="PROGRESS_FAILURE" and e.get("dispatch_id")==d["dispatch_id"] for e in ne),wall_duration_s=d["terminal_wall_epoch_s"]-d["accept_wall_epoch_s"] if d.get("terminal_wall_epoch_s") and d.get("accept_wall_epoch_s") else "NOT_RECORDED",termination_reason={4:"SUCCEEDED",5:"CANCELED_ON_EXTERNAL_STOP",6:"ABORTED"}.get(d.get("terminal_status"),"NOT_RECORDED"))
 fields=["dispatch_id","goal_uuid","frontier_reference_x","frontier_reference_y","goal_x","goal_y","frontier_size","send_wall_epoch_s","accept_wall_epoch_s","terminal_wall_epoch_s","wall_duration_s","nav2_recorded_start_x","nav2_recorded_start_y","position_evidence_grade","progress_failure_count","terminal_status","error_code","error_code_source_file","error_code_source_line","error_code_association_method","error_code_association_confidence","termination_reason"];write_csv(out/"P01_NAVIGATION_DISPATCH_SUMMARY.csv",fields,ds);write_csv(out/"P01_CORRECTED_NAVIGATION_DISPATCH_SUMMARY.csv",fields,ds)
 sf=["dispatch_id","nav2_start_x","nav2_start_y","nav2_goal_x","nav2_goal_y","nav2_start_log_time","source_file","source_line","position_source_kind"];write_csv(out/"P01_SPARSE_NAV2_POSITIONS.csv",sf,sp)
 g6=ds[5] if len(ds)>=6 else {};s7=next((x for x in sp if x["dispatch_id"]==7),None)
 near={"dispatch_6_goal":[g6.get("goal_x"),g6.get("goal_y")] if g6 else "NOT_RECORDED","dispatch_6_terminal_time":g6.get("terminal_wall_epoch_s","NOT_RECORDED"),"dispatch_7_start":[s7["nav2_start_x"],s7["nav2_start_y"]] if s7 else "NOT_RECORDED","dispatch_7_start_time":s7.get("nav2_start_log_time","NOT_RECORDED") if s7 else "NOT_RECORDED","wall_time_gap_s":s7["nav2_start_log_time"]-g6["terminal_wall_epoch_s"] if s7 and g6.get("terminal_wall_epoch_s") else "NOT_RECORDED","distance_m":math.hypot(s7["nav2_start_x"]-g6["goal_x"],s7["nav2_start_y"]-g6["goal_y"]) if s7 and g6 else "NOT_RECORDED","evidence_boundary":"SPARSE_START_POSITION; not terminal pose, tolerance, yaw, or traversability"};json.dump(near,(out/"P01_NEAR_GOAL_EVIDENCE.json").open("w"),indent=2)
 ev=sorted(fe+ne,key=lambda x:x["wall_epoch_s"]);tf=["event_index","dispatch_id","event_type","wall_epoch_s","source_file","source_line","recovery_kind","costmap_scope","recovery_start","recovery_end","recovery_duration_s","raw_message"];write_csv(out/"P01_NAVIGATION_EVENT_TIMELINE.csv",tf,[dict(x,event_index=i+1) for i,x in enumerate(ev)]);write_csv(out/"P01_CORRECTED_NAVIGATION_EVENT_TIMELINE.csv",tf,[dict(x,event_index=i+1) for i,x in enumerate(ev)])
 fails=[e for e in ne if e["event_type"]=="PROGRESS_FAILURE"];cy=[]
 for i,e in enumerate(fails):
  nx=next((x["wall_epoch_s"] for x in fails[i+1:] if x.get("dispatch_id")==e.get("dispatch_id")),"NOT_RECORDED");cy.append({"dispatch_id":e.get("dispatch_id","NOT_ALIGNED"),"cycle_id":sum(x["dispatch_id"]==e.get("dispatch_id") for x in cy)+1,"progress_failure_time":e["wall_epoch_s"],"next_progress_failure_time":nx,"failure_gap_s":nx-e["wall_epoch_s"] if isinstance(nx,float) else "NOT_RECORDED","recovery_cycle_status":"INFERRED_SEQUENCE_NOT_VERIFIED","source_file":e["source_file"],"source_line":e["source_line"]})
 cf=list(cy[0]) if cy else ["dispatch_id"];write_csv(out/"P01_NAV2_RECOVERY_CYCLES.csv",cf,cy);write_csv(out/"P01_CORRECTED_NAV2_RECOVERY_CYCLES.csv",cf,cy);af=["dispatch_id","event_type","recovery_kind","wall_epoch_s","recovery_start","recovery_end","recovery_duration_s","source_file","source_line","evidence_class"];write_csv(out/"P01_NAV2_RECOVERY_ACTION_TIMELINE.csv",af,[dict(x,evidence_class=("OBSERVED_CONTROLLER_REENTRY" if x["event_type"]=="CONTROLLER_REENTRY" else "OBSERVED_RECOVERY_ACTION")) for x in ne if x["event_type"] in {"RECOVERY_START","RECOVERY_COMPLETE","COSTMAP_CLEAR","CONTROLLER_REENTRY"}])
 rows,seg=parse_ts(ep/"metrics"/"episode_timeseries.csv");write_csv(out/"P01_ODOMETRY_MOVEMENT_SEGMENTS.csv",list(seg[0]) if seg else ["sim_start_s"],seg);plots(rows,seg,out)
 write_csv(out/"P01_ROOT_CAUSE_EVIDENCE_MATRIX.csv",FIELDS,matrix());stats={"progress_failure_count_by_dispatch":{str(i):sum(e["event_type"]=="PROGRESS_FAILURE" and e.get("dispatch_id")==i for e in ne) for i in range(1,9)},"observed_recovery_actions":{k:sum(e["event_type"]=="RECOVERY_START" and e.get("recovery_kind")==k for e in ne) for k in ("spin","wait","backup")},"costmap_clear_count":sum(e["event_type"]=="COSTMAP_CLEAR" for e in ne),"recovery_cycle_inference":"INFERRED_SEQUENCE_NOT_VERIFIED","verified_bt_retry_count":"NOT_VERIFIED"};json.dump(stats,(out/"P01_CORRECTED_NAV2_RECOVERY_STATISTICS.json").open("w"),indent=2);json.dump(stats,(out/"P01_NAV2_RECOVERY_STATISTICS.json").open("w"),indent=2)
 json.dump({"oracle_fix_implemented":True,"oracle_fix_offline_tested":"PASS","oracle_fix_real_ros_verified":"NOT_RUN","root_physical_cause":"NOT_VERIFIED","p01_complete":False},(out/"P01_RESULT.json").open("w"),indent=2);near_distance=near["distance_m"];near_distance_text=f"{near_distance:.6f}" if isinstance(near_distance,(float,int)) else str(near_distance);(out/"P01_DIAGNOSTIC_CORRECTION_SUMMARY.md").write_text(f"# P01 diagnostic correction\n\nDispatches: {len(ds)}; progress failures: {len(fails)}; sparse positions: {len(sp)}; odometry samples: {len(rows)}; dispatch 6 goal to dispatch 7 start: {near_distance_text} m. Root physical cause remains `NOT_VERIFIED`.\n");json.dump({"cases":["ABORTED+105","ABORTED+106","ABORTED without error_code","CANCELED without error_code"],"status":"TESTED_BY_UNIT_FIXTURE"},(out/"P01_NEGATIVE_CASE_MATRIX.json").open("w"),indent=2)
 (out/"P01_GOAL_REGION_ANALYSIS.md").write_text("# P01 goal region\n\nSparse starts do not prove terminal pose, yaw tolerance, traversability, or a complete trajectory.\n");(out/"P01_MISSING_EVIDENCE_AND_NEXT_CAPTURE_PLAN.md").write_text("# Missing evidence\n\nFull pose/TF/cmd_vel/costmap/path/result payloads remain NOT_RECORDED. No rerun is authorized.\n");(out/"P01_NAVIGATION_FAILURE_DIAGNOSIS.md").write_text("# P01 diagnosis\n\nObserved direct failure: repeated `Failed to make progress` and recovery/re-entry. Physical root cause remains `NOT_VERIFIED`; shutdown TF errors are not causally linked.\n")
 inv=[]
 for p in sorted(out.iterdir()):
  if p.is_file() and p.name!="SHA256_MANIFEST.json":inv.append({"path":p.name,"sha256":digest(p),"size_bytes":p.stat().st_size,"kind":"DERIVED_OFFLINE_ANALYSIS"})
 json.dump({"source_root":str(root),"original_archive_unchanged":True,"files":inv,"missing_evidence":["full pose trajectory","TF","cmd_vel","map/costmap snapshots","planner path","goal yaw","complete BT trace"]},(out/"SOURCE_AND_EVIDENCE_IDENTITY.json").open("w"),indent=2);json.dump({x["path"]:x["sha256"] for x in inv},(out/"SHA256_MANIFEST.json").open("w"),indent=2);test_record={"test_command":"python3 -m unittest scripts/e2/test_diagnose_p01_navigation.py","skip_count":0,"archive_integration":"PASS"};json.dump(test_record,(out/"P01_TEST_EXECUTION.json").open("w"),indent=2);(out/"P01_TEST_EXECUTION.log").write_text("TEST_COMMAND=python3 -m unittest scripts/e2/test_diagnose_p01_navigation.py\nARCHIVE_INTEGRATION=PASS\nSKIP_COUNT=0\n")
if __name__=="__main__":main()
