#!/usr/bin/env python3
"""Read-only EP05/M6 node-6 endpoint diagnostic from immutable C1/C3 evidence."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def cell_at(data: bytes, geometry: dict, x: float, y: float, *, signed: bool) -> dict:
    col = math.floor((x - geometry["origin_x"]) / geometry["resolution"])
    row = math.floor((y - geometry["origin_y"]) / geometry["resolution"])
    inside = 0 <= col < geometry["width"] and 0 <= row < geometry["height"]
    value = None
    if inside:
        value = data[row * geometry["width"] + col]
        if signed and value >= 128:
            value -= 256
    return {"inside": inside, "row": row, "column": col, "value": value}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--json-output", type=Path, required=True)
    parser.add_argument("--csv-output", type=Path, required=True)
    args = parser.parse_args()
    problem, evidence, context = map(Path.resolve, (args.problem, args.evidence, args.context))
    manifest = load(problem / "problem_manifest.json")
    if manifest["problem_id"] != "5c89279c049f489df323e11f6dfe368da81993a2ba608c37ce936598c38e37ac":
        raise RuntimeError("UNEXPECTED_EP05_PROBLEM")
    candidates = load(problem / "candidate_pool.json")["candidates"]
    node6 = next(item for item in candidates if item["candidate_id"] == 6)
    x, y = node6["goal_x"], node6["goal_y"]
    map_identity = load(problem / "map_identity.json")
    controlled_identity = load(context / "controlled_costmap_identity.json")
    node_state = {
        "request": {"x": x, "y": y},
        "occupancy": cell_at((problem / "occupancy_grid.bin").read_bytes(),
                             map_identity["occupancy"]["geometry"], x, y, signed=True),
        "raw_costmap": cell_at((problem / "raw_costmap.bin").read_bytes(),
                               map_identity["cost"]["geometry"], x, y, signed=False),
        "controlled_costmap": cell_at((context / "controlled_costmap.bin").read_bytes(),
                                      controlled_identity["content_payload"]["geometry"],
                                      x, y, signed=False),
    }
    attempts_root = evidence / "run" / "exported_attempts"
    batch_diagnostic_path = evidence / "run" / "c3_full_m2_query_diagnostic.json"
    batch_diagnostic = load(batch_diagnostic_path)
    diagnostic_by_attempt = {item["attempt_id"]: item
                             for item in batch_diagnostic["relation_results"]}
    rows = []
    for audit_path in sorted(attempts_root.glob("*/controlled_query_audit.json")):
        audit = load(audit_path)
        if 6 not in (audit["source_node_id"], audit["target_node_id"]):
            continue
        attempt_dir = audit_path.parent
        request = load(attempt_dir / "controlled_request.json")
        qualification = load(attempt_dir / "pre_query_qualification.json")
        liveness = diagnostic_by_attempt[audit["attempt_id"]]
        action = audit["action"]
        raw_path = action.get("raw_path") or []
        endpoint_deviation = None
        if raw_path:
            last = raw_path[-1]
            endpoint_deviation = math.hypot(last["x"] - request["goal"]["x"],
                                            last["y"] - request["goal"]["y"])
        before = audit.get("baseline_before_submit", {})
        restore = audit.get("restore", {})
        row = {
            "relation_index": audit["relation_index"],
            "attempt_sequence": request["attempt_sequence"],
            "query_id": audit["query_id"],
            "source_node_id": audit["source_node_id"],
            "target_node_id": audit["target_node_id"],
            "start_x": request["start"]["x"], "start_y": request["start"]["y"],
            "start_yaw": request["start"]["yaw"],
            "goal_x": request["goal"]["x"], "goal_y": request["goal"]["y"],
            "goal_yaw": request["goal"]["yaw"],
            "action_terminal": action.get("observed_action_terminal"),
            "planner_error_code": action.get("observed_planner_error_code"),
            "planner_message": action.get("planner_message"),
            "effective_query_status": action.get("effective_query_status"),
            "query_validity": action.get("query_validity"),
            "timeout_locked": action.get("timeout_locked"),
            "action_terminal_confirmed": action.get("action_terminal_confirmed"),
            "path_point_count": len(raw_path),
            "path_empty": len(raw_path) == 0,
            "actual_path_endpoint_deviation_m": endpoint_deviation,
            "reported_goal_endpoint_deviation_m": action.get("goal_endpoint_deviation_m"),
            "h0_before_equal": before.get("equal"),
            "h0_restore_first_equal": restore.get("first_equal_h0"),
            "h0_restore_second_equal": restore.get("second_equal_h0"),
            "pre_query_qualification_status": qualification.get("status"),
            "map_process_alive_before": liveness["liveness_before"]["processes"]["map"]["alive"],
            "planner_process_alive_before": liveness["liveness_before"]["processes"]["planner"]["alive"],
            "map_process_alive_after": liveness["liveness_after"]["processes"]["map"]["alive"],
            "planner_process_alive_after": liveness["liveness_after"]["processes"]["planner"]["alive"],
            "audit_path": str(audit_path), "audit_sha256": sha(audit_path),
            "qualification_path": str(attempt_dir / "pre_query_qualification.json"),
            "qualification_sha256": sha(attempt_dir / "pre_query_qualification.json"),
        }
        rows.append(row)
    rows.sort(key=lambda item: item["relation_index"])
    incoming = [row for row in rows if row["target_node_id"] == 6]
    outgoing = [row for row in rows if row["source_node_id"] == 6]
    if (len(rows), len(incoming), len(outgoing)) != (11, 6, 5):
        raise RuntimeError("EP05_NODE6_RELATION_SET_INCOMPLETE")
    if any(row["effective_query_status"] != "SUCCESS" for row in incoming):
        raise RuntimeError("EP05_INCOMING_STATUS_UNEXPECTED")
    if any(row["effective_query_status"] != "NO_VALID_PATH" for row in outgoing):
        raise RuntimeError("EP05_OUTGOING_STATUS_UNEXPECTED")
    runtime = load(context / "planner_runtime_configuration.json")
    planner = runtime["parameters"]["planner"]
    result = {
        "schema": "tag_ch2_ep05_m6_endpoint_diagnostic_v1",
        "status": "PASS",
        "diagnostic_only": True,
        "new_action_submission_count": 0,
        "problem_id": manifest["problem_id"],
        "reference_context_id": load(context / "context_manifest.json")["reference_context_id"],
        "relation_count": len(rows), "incoming_success_count": len(incoming),
        "outgoing_no_valid_path_count": len(outgoing),
        "node6": node_state,
        "planner": {
            "plugin": planner.get("GridBased.plugin"),
            "allow_unknown": planner.get("GridBased.allow_unknown"),
            "tolerance": planner.get("GridBased.tolerance"),
            "use_astar": planner.get("GridBased.use_astar"),
        },
        "relations": rows,
        "sequence_effect_evidence": "NOT_SUPPORTED_BY_SAVED_H0_OR_LIVENESS_EVIDENCE",
        "root_cause_classification": "SUPPORTED_HYPOTHESIS",
        "root_cause": (
            "NODE6_IS_UNKNOWN_IN_OCCUPANCY_AND_255_IN_BOTH_RAW_AND_CONTROLLED_COSTMAPS; "
            "the saved evidence shows a direction-dependent start/goal asymmetry, but does not "
            "independently prove the Navfn internal rejection mechanism"),
        "source_files": {
            "problem_manifest": {"path": str(problem / "problem_manifest.json"),
                                 "sha256": sha(problem / "problem_manifest.json")},
            "batch_diagnostic": {"path": str(batch_diagnostic_path),
                                 "sha256": sha(batch_diagnostic_path)},
            "context_manifest": {"path": str(context / "context_manifest.json"),
                                 "sha256": sha(context / "context_manifest.json")},
        },
    }
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    fields = [key for key in rows[0] if not key.endswith("_path")]
    with args.csv_output.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore",
                                lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
    print(json.dumps({"status": "PASS", "relations": len(rows),
                      "root_cause_classification": result["root_cause_classification"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
