#!/usr/bin/env python3
"""Offline E2 readiness report; does not start ROS or alter dataset admission."""
from __future__ import annotations
import argparse, csv, json
from pathlib import Path
from e2_experiment_config import ALGORITHMS, validate_config

def case_review(dataset_root: Path) -> list[dict]:
    with (dataset_root / "inventory/case_inventory.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    result = []
    for row in rows:
        if row.get("d2_candidate", "").lower() == "true": status = "ELIGIBLE_FOR_PILOT"
        elif row["case_id"] in {"EP05_M6", "EP01_M7"}: status = "DIAGNOSTIC_ONLY"
        elif row["case_id"] == "EP04_M7": status = "EXCLUDED"
        elif "partial" in row.get("mode", ""): status = "RISK_INPUT_INCOMPLETE"
        else: status = "SOURCE_EVIDENCE_MISSING"
        result.append({"case_id": row["case_id"], "M": int(row["M"]), "relation_count": int(row["relation_count"]), "status": status, "problem_id": row.get("problem_id"), "source_status": row.get("source_status")})
    return result

def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", type=Path, default=Path("TAG_CH2_DATASET_V1_1"))
    p.add_argument("--configuration", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    cfg = validate_config(json.loads(args.configuration.read_text()))
    cases = case_review(args.dataset)
    result = {"schema":"tag_ch2_e2_readiness_v1", "status":"PASS", "formal_thesis_statistics":"NOT_AUTHORIZED", "dataset_admission":"NOT_GRANTED", "source_map_association":"NOT_VERIFIED", "algorithms":list(ALGORITHMS), "configuration_status":cfg["configuration_status"], "case_review":cases, "medium_problem_candidates":[x for x in cases if x.get("M") is not None and 4 <= int(x["M"]) <= 8], "scene_inventory":[{"scene_id":"bookstore", "launch_entrypoint":"external benchmark", "reference_coverage_status":"COVERAGE_REFERENCE_NOT_VERIFIED", "initial_pose_configurable":"NOT_VERIFIED"}], "real_ros_starts":0, "real_action_submissions":0}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
