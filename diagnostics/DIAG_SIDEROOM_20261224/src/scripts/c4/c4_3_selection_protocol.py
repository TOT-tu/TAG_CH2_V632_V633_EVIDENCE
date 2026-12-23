#!/usr/bin/env python3
"""Offline C4-3-B pilot selection protocol and deterministic selector."""
from __future__ import annotations
import argparse,json,math,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"scripts/c2"),str(ROOT/"scripts/c4")]
from c1_problem_reader import c1,plain,read_c1_problem
PROTOCOL_SCHEMA="tag_ch2_c4_selection_protocol_v1"
METADATA_SCHEMA="tag_ch2_c4_capture_metadata_v1"
SUPPORTED_PROTOCOL_SCHEMAS={"tag_ch2_c4_selection_protocol_v1","tag_ch2_c4_selection_protocol_v2"}
def require(v,m):
    if not v: raise ValueError(m)
def event_binding_valid(metadata):
    try:
        provenance=metadata["capture_source_provenance"];identity=metadata["capture_event_identity"]
        path=Path(provenance["events_file"]);lines=path.read_text(encoding="utf-8").splitlines();line_number=identity["line_number"]
        if type(line_number)is not int or line_number<1 or line_number>len(lines): return False
        event=json.loads(lines[line_number-1]);canonical=json.dumps(event,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
        return (c1.sha(path.read_bytes())==provenance["events_file_sha256"] and
                c1.sha(canonical)==identity["canonical_sha256"] and
                event.get("problem_id")==metadata.get("problem_id") and
                event.get("export_status")=="C1_FIXED_PROBLEM_CAPTURED" and
                event.get("frozen_roundtrip_verified") is True)
    except (KeyError,IndexError,OSError,ValueError,json.JSONDecodeError): return False
def protocol_payload():
    return {"schema":PROTOCOL_SCHEMA,"data_contract_version":"C4_V1","purpose":"PILOT_OFFLINE_EXPERIMENT_PREPARATION","environment_plan":{"environment_id":"bookstore","scene":"bookstore","source_basis":"C4-1-C1 deployment reports; new episode required"},"episode_plan":[{"pilot_slot_id":f"PILOT-{i:02d}","target_candidate_count":m} for i,m in enumerate((2,3,4,2,3,4,2,3,4),1)],"capture_limits":{"capture_duration_limit_s":90,"max_exported_problems":3,"max_navigate_goals":3,"max_selected_cases":1},"frozen_configuration":{"max_candidates":12,"configured_planning_horizon":4,"effective_horizon_rule":"min(configured_planning_horizon,M)"},"selection_rules":{"name":"FIRST_STRICT_C1_VALID_MATCHING_TARGET_M","order":"capture_sequence_ascending","one_case_per_episode":True,"reference_query_results_allowed":False,"risk_and_reference_outputs_allowed":False},"pre_query_feature_definitions":{"candidate_count":"C1 candidates length","planning_horizon":"min(configured_planning_horizon,candidate_count)","legal_relation_count":"candidate_count squared","candidate_robot_mean_distance_m":"mean Euclidean distance from relation source endpoint","candidate_pair_max_distance_m":"max pairwise candidate distance; null for M<2","gain_min":"min frontier_size","gain_max":"max frontier_size","gain_sum":"sum frontier_size","known_cell_count":"occupancy values != -1","unknown_cell_count":"occupancy values == -1","known_cell_ratio":"known/N","unknown_cell_ratio":"unknown/N","known_map_area_m2":"known_cell_count*resolution^2"},"metadata_schema":METADATA_SCHEMA,"requested_policies":["A","B"]}
def protocol_id(payload):
    p=dict(payload);p.pop("selection_protocol_id",None);return c1.sha(c1.encoded(c1.canonical(p)))
def make_protocol():
    p=protocol_payload();return {"selection_protocol_id":protocol_id(p),"identity_payload":p,"provenance":{"generated_by":"scripts/c4/c4_3_selection_protocol.py","source_contract":"TAG_CH2_C4_DATA_CONTRACT_V1.md"}}
def validate_protocol(path):
    d=json.loads(Path(path).read_text());payload=d["identity_payload"]
    require(d.get("selection_protocol_id")==protocol_id(payload),"SELECTION_PROTOCOL_ID_INVALID")
    require(payload.get("schema") in SUPPORTED_PROTOCOL_SCHEMAS,"SELECTION_PROTOCOL_SCHEMA_INVALID")
    require("dataset_id" not in d and "dataset_id" not in payload,"DATASET_ID_FORBIDDEN");return d
def metadata_status(meta,registration,problem_id):
    if meta is None:return "UNRESOLVED"
    require(meta.get("schema") in {METADATA_SCHEMA,"tag_ch2_c4_capture_metadata_v2"},"CAPTURE_METADATA_SCHEMA_INVALID")
    if any(meta.get(k)!=registration.get(k) for k in ("environment_id","episode_id","capture_sequence","problem_id")):raise ValueError("CAPTURE_METADATA_IDENTITY_MISMATCH")
    require(meta.get("problem_id")==problem_id,"CAPTURE_METADATA_PROBLEM_MISMATCH");return "VERIFIED"
def pre_query_features(problem):
    loaded=plain(problem.loaded);cands=loaded["candidates"]["candidates"];rels=loaded["relations"];m=len(cands);require(m>=1 and len(rels)==m*m,"C1_RELATION_COVERAGE_INVALID");first=rels[0];rx=float(first["source_x"]);ry=float(first["source_y"]);pts=[(float(c.get("representative_position_x",c.get("goal_x"))),float(c.get("representative_position_y",c.get("goal_y")))) for c in cands];d0=[math.hypot(x-rx,y-ry) for x,y in pts];pairs=[math.hypot(pts[i][0]-pts[j][0],pts[i][1]-pts[j][1]) for i in range(m) for j in range(i+1,m)];mid=json.loads((problem.directory/"map_identity.json").read_text());g=mid["occupancy"]["geometry"];raw=problem.occupancy;unknown=sum(v in (-1,255) for v in raw);n=len(raw);known=n-unknown;res=float(g["resolution"]);gains=[float(c["frontier_size"]) for c in cands];return {"candidate_count":m,"planning_horizon":int(plain(problem.manifest)["effective_horizon"]),"legal_relation_count":m*m,"candidate_robot_mean_distance_m":sum(d0)/m,"candidate_pair_max_distance_m":max(pairs) if pairs else None,"gain_min":min(gains),"gain_max":max(gains),"gain_sum":sum(gains),"known_cell_count":known,"unknown_cell_count":unknown,"known_cell_ratio":known/n,"unknown_cell_ratio":unknown/n,"known_map_area_m2":known*res*res}
def select_problems(protocol,records):
    slots={x["pilot_slot_id"]:x["target_candidate_count"] for x in protocol["identity_payload"]["episode_plan"]};selected=set();out=[]
    for r in sorted(records,key=lambda x:x["capture_sequence"]):
        target=slots.get(r["pilot_slot_id"]);require(target is not None,"PILOT_SLOT_UNKNOWN")
        if r.get("episode_qualification_status") is not None and r.get("episode_qualification_status") != "PASS":status="EPISODE_QUALIFICATION_FAILED"
        elif r.get("capture_metadata_status")=="CAPTURE_METADATA_IDENTITY_MISMATCH":status="CAPTURE_METADATA_IDENTITY_MISMATCH"
        elif r.get("capture_metadata_status")!="VERIFIED":status="CAPTURE_METADATA_UNRESOLVED"
        elif r.get("capture_configuration_match") is False:status="CONFIGURATION_MISMATCH"
        elif r.get("c1_valid") is not True:status="C1_VALIDATION_FAILED"
        elif r.get("capture_configuration_match") is not True:status="CONFIGURATION_MISMATCH"
        elif r.get("effective_horizon_match") is not True:status="CONFIGURATION_MISMATCH"
        elif r.get("candidate_count")!=target:status="NOT_SELECTED_TARGET_M_MISMATCH"
        elif r["episode_id"] in selected:status="NOT_SELECTED_AFTER_FIRST_ELIGIBLE"
        else:selected.add(r["episode_id"]);status="SELECTED_PRE_QUERY"
        out.append(dict(r,selection_status=status))
    return out

def validate_capture_record(protocol, record):
    """Bind a selectable record to the actual strict C1 problem on disk.

    Callers may provide a provisional record, but eligibility is derived from
    the manifest, validation report, relation set and capture metadata bytes.
    """
    require(isinstance(record, dict), "CAPTURE_RECORD_INVALID")
    slots={x["pilot_slot_id"]:x["target_candidate_count"] for x in protocol["identity_payload"]["episode_plan"]}
    slot=record.get("pilot_slot_id"); require(slot in slots, "PILOT_SLOT_UNKNOWN")
    require(record.get("environment_id")==protocol["identity_payload"]["environment_plan"]["environment_id"], "ENVIRONMENT_ID_MISMATCH")
    require(isinstance(record.get("episode_id"),str) and record["episode_id"], "EPISODE_ID_INVALID")
    require(type(record.get("capture_sequence")) is int and record["capture_sequence"] >= 0, "CAPTURE_SEQUENCE_INVALID")
    problem=read_c1_problem(record["problem_source"])
    require(problem.problem_id==record.get("problem_id"), "PROBLEM_ID_BINDING_INVALID")
    manifest=plain(problem.manifest)
    report=json.loads((Path(record["problem_source"])/"validation_report.json").read_text())
    m=len(problem.loaded["candidates"]["candidates"])
    edges={(int(x["source_node_id"]),int(x["target_node_id"])) for x in problem.loaded["relations"]}
    expected={(0,j) for j in range(1,m+1)} | {(i,j) for i in range(1,m+1) for j in range(1,m+1) if i!=j}
    strict=(report.get("status")=="PASS" and m >= 1 and len(problem.loaded["relations"]) == m*m and edges == expected and
            int(manifest.get("effective_horizon", -1)) == min(4,m))
    metadata_path=record.get("capture_metadata_path")
    metadata=None
    if metadata_path and Path(metadata_path).is_file():
        metadata=json.loads(Path(metadata_path).read_text())
    required_metadata=("selection_protocol_id","capture_configuration_id","pilot_slot_id",
                       "environment_id","episode_id","capture_sequence","problem_id",
                       "capture_event_identity","problem_manifest_sha256","capture_source_provenance")
    metadata_schema=protocol["identity_payload"].get("metadata_schema",METADATA_SCHEMA)
    metadata_ok=(isinstance(metadata,dict) and metadata.get("schema")==metadata_schema and
                 all(k in metadata for k in required_metadata) and
                 metadata.get("selection_protocol_id")==protocol["selection_protocol_id"] and
                 metadata.get("capture_configuration_id")==record.get("expected_capture_configuration_id") and
                 metadata.get("pilot_slot_id")==slot and
                 all(metadata.get(k)==record.get(k) for k in ("environment_id","episode_id","capture_sequence","problem_id")) and
                 event_binding_valid(metadata) and
                 isinstance(metadata.get("effective_configuration_validation"),dict) and
                 metadata.get("problem_manifest_sha256")==c1.sha((Path(record["problem_source"])/"problem_manifest.json").read_bytes()))
    # Configuration qualification is computed from deployment, episode and
    # Problem facts by records_from_capture; metadata only binds provenance.
    if "capture_configuration_match" in record:
        computed_configuration = record.get("capture_configuration_match") is True
    else:
        # Legacy diagnostic records have no independently computed layer
        # result; retain their historical metadata-only compatibility while
        # formal records are always required to carry the boolean above.
        computed_configuration = bool(
            isinstance(metadata, dict) and
            metadata.get("effective_configuration_validation", {}).get(
                "overall_configuration_match") is True)
    result=dict(record)
    result.update({"candidate_count":m,"actual_effective_horizon":manifest.get("effective_horizon"),
                   "legal_relation_count":len(edges),"c1_valid":strict,
                   "effective_horizon_match":int(manifest.get("effective_horizon",-1))==min(4,m),
                   "capture_configuration_match":computed_configuration,
                   "capture_metadata_status":"VERIFIED" if metadata_ok else "UNRESOLVED",
                   "problem_manifest_sha256":c1.sha((Path(record["problem_source"])/"problem_manifest.json").read_bytes())})
    if metadata_path and not metadata_ok and metadata is not None:
        result["capture_metadata_status"]="CAPTURE_METADATA_IDENTITY_MISMATCH"
    return result

def select_verified_problems(protocol, records):
    verified=[validate_capture_record(protocol, r) for r in records]
    return select_problems(protocol, verified)
def main():
    p=argparse.ArgumentParser();p.add_argument("--validate-protocol",type=Path);p.add_argument("--write-protocol",type=Path);a=p.parse_args()
    if a.write_protocol:d=make_protocol();a.write_protocol.write_text(json.dumps(d,indent=2,sort_keys=True)+"\n");print(json.dumps(d,sort_keys=True));return 0
    if a.validate_protocol:print(json.dumps(validate_protocol(a.validate_protocol),sort_keys=True));return 0
    p.error("one of --validate-protocol or --write-protocol is required")
if __name__=="__main__":
    try:raise SystemExit(main())
    except Exception as e:print(json.dumps({"status":"FAIL","error":str(e)},sort_keys=True),file=sys.stderr);raise SystemExit(1)
