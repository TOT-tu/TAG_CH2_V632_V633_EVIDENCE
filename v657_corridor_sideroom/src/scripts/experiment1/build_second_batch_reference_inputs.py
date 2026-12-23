#!/usr/bin/env python3
"""Freeze and strictly reload the second Experiment 1 C1 cohort.

This builder only reads immutable C1 directories.  It does not create a C2
context, dispatch ROS actions, or grant L3/source-association qualification.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys_path = ROOT / "scripts" / "c2"
import sys
sys.path.insert(0, str(sys_path))
from c1_problem_reader import plain, read_c1_problem  # noqa: E402


CORRIDOR_COHORT = ROOT / "TAG_CH2_BOOKSTORE_S1_FULL_EXPLORATION_AND_COHORT_CLOSEOUT_20261214" / "TAG_CH2_CORRIDOR_S1_COHORT_V2_1.json"
BOOKSTORE_SELECTION = ROOT / "TAG_CH2_BOOKSTORE_START_POSE_CORRECTION_AND_C1_CAPTURE_20261214" / "BOOKSTORE_S1_R1_STAGED_SELECTION.json"
BOOKSTORE_ROOT = Path("/home/robot/TAG_CH2_BOOKSTORE_START_POSE_CORRECTION_C1_RUN96103/bookstore/attempt/c1_export")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory_sha(root: Path) -> str:
    rows = []
    for path in sorted(root.iterdir()):
        if path.is_file() and not path.is_symlink():
            rows.append(f"{path.name}\0{sha256(path)}\n".encode())
    return hashlib.sha256(b"".join(rows)).hexdigest()


def git_head() -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def corridor_rows() -> list[dict[str, Any]]:
    cohort = load_json(CORRIDOR_COHORT)
    return list(cohort["problems"])


def bookstore_rows() -> list[dict[str, Any]]:
    selection = load_json(BOOKSTORE_SELECTION)
    return list(selection["records"])


def build_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in corridor_rows():
        rows.append({
            "scene": "corridor",
            "start_id": "CORRIDOR_S1",
            "problem_id": item["problem_id"],
            "episode_id": item["episode_id"],
            "run_id": int(item["run_id"]),
            "stage": item["stage"],
            "candidate_batch_id": item["candidate_batch_id"],
            "candidate_session_id": item["candidate_session_id"],
            "capture_sequence": int(item["original_event_index"]),
            "candidate_count_M": int(item["candidate_count_M"]),
            "effective_horizon_K": int(item["effective_horizon_K"]),
            "raw_c1_path": item["raw_evidence_path"],
            "historical_exploration_status": item["exploration_completion_qualification"],
            "selection_status": item["selection_status"],
        })
    for item in bookstore_rows():
        pid = item["problem_id"]
        rows.append({
            "scene": "bookstore",
            "start_id": "BOOKSTORE_S1_R1",
            "problem_id": pid,
            "episode_id": "TAG_CH2_BOOKSTORE_S1_R1_C1_96103",
            "run_id": 96103,
            "stage": item["stage"],
            "candidate_batch_id": item["candidate_batch_id"],
            "candidate_session_id": None,
            "capture_sequence": int(item["decision_event_index"]),
            "candidate_count_M": int(item["candidate_count"]),
            "effective_horizon_K": min(8, int(item["candidate_count"])),
            "raw_c1_path": str(BOOKSTORE_ROOT / f"problem_{pid}"),
            "historical_exploration_status": "FULL_EXPLORATION_RETURN_COMPLETED",
            "selection_status": item["selection_status"],
        })
    return rows


def legal_edges(m: int) -> list[dict[str, int]]:
    pairs = [(0, j) for j in range(1, m + 1)]
    pairs.extend((i, j) for i in range(1, m + 1) for j in range(1, m + 1) if i != j)
    return [{"source_node_id": i, "target_node_id": j} for i, j in pairs]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    rows = build_rows()
    if len(rows) != 16 or len({row["problem_id"] for row in rows}) != 16:
        raise SystemExit("SECOND_BATCH_C1_COHORT_COUNT_OR_DUPLICATE_INVALID")

    qualified: list[dict[str, Any]] = []
    for sequence, row in enumerate(rows, 1):
        problem_dir = Path(row["raw_c1_path"]).resolve()
        problem = read_c1_problem(problem_dir)
        manifest = plain(problem.manifest)
        loaded = plain(problem.loaded)
        m = len(loaded["candidates"]["candidates"])
        if problem.problem_id != row["problem_id"] or m != row["candidate_count_M"]:
            raise SystemExit(f"C1_ID_OR_MISMATCH:{row['problem_id']}")
        if len(loaded["relations"]) != m * m or manifest["effective_horizon"] != row["effective_horizon_K"]:
            raise SystemExit(f"C1_RELATION_OR_K_MISMATCH:{row['problem_id']}")
        source = manifest["source_identity"]
        if int(source["run_id"]) != row["run_id"] or source["candidate_batch_id"] != row["candidate_batch_id"]:
            raise SystemExit(f"C1_SOURCE_IDENTITY_MISMATCH:{row['problem_id']}")
        if row["candidate_session_id"] is None:
            row["candidate_session_id"] = source["candidate_session_id"]
        if source["candidate_session_id"] != row["candidate_session_id"]:
            raise SystemExit(f"C1_SESSION_IDENTITY_MISMATCH:{row['problem_id']}")
        row.update({
            "sequence": sequence,
            "problem_manifest_sha256": sha256(problem_dir / "problem_manifest.json"),
            "raw_c1_sha256": inventory_sha(problem_dir),
            "c1_file_sha256": manifest["file_sha256"],
            "source_identity": source,
            "c1_validation_status": "PASS",
            "source_identity_status": "PASS",
            "snapshot_pool_admission_status": "PASS",
            "selection_protocol_status": "PASS",
            "fixed_problem_data_qualification": "ELIGIBLE_FOR_CONTROLLED_OFFLINE_ANALYSIS",
            "source_map_association": "NOT_VERIFIED",
            "formal_l3_qualification": "NOT_GRANTED",
            "planned_relation_count": m * m,
            "legal_relations": legal_edges(m),
            "reference_query_status": "NOT_QUERIED",
        })
        qualified.append(row)

    total = sum(row["planned_relation_count"] for row in qualified)
    if total != 670:
        raise SystemExit(f"SECOND_BATCH_PLANNED_RELATION_COUNT_INVALID:{total}")

    plan = {
        "schema": "tag_ch2_experiment1_second_batch_reference_plan_v1",
        "status": "FROZEN_BEFORE_ACTION",
        "algorithm_source_revision": git_head(),
        "explorer_source_revision": "11bf6c2a542d05c924d1902e1e72588f9932ece2",
        "planner_query_protocol": "C2_CONTROLLED_CONTEXT_C3_SINGLE_INFLIGHT_COMPUTE_PATH_TO_POSE_V1",
        "planner_configuration_source": "scripts/c2/reference_context.py::query_policy(controlled=True)",
        "selection_source": [str(CORRIDOR_COHORT), str(BOOKSTORE_SELECTION)],
        "planned_problem_count": len(qualified),
        "authorized_problem_count": len(qualified),
        "planned_relation_count": total,
        "authorized_relation_count": total,
        "historical_requery": "NONE; ALL_16_ARE_CURRENT_PLAN_INPUTS",
        "query_order": "CORRIDOR_93007_THEN_CORRIDOR_94001_THEN_BOOKSTORE_96103",
        "pilot_a": {"problem_id": qualified[0]["problem_id"], "scene": "corridor", "M": 2, "relations": 4},
        "pilot_b": {"problem_id": next(row["problem_id"] for row in qualified if row["scene"] == "bookstore" and row["candidate_count_M"] == 3), "scene": "bookstore", "M": 3, "relations": 9},
        "large_m": {"problem_id": next(row["problem_id"] for row in qualified if row["scene"] == "bookstore" and row["candidate_count_M"] == 12), "scene": "bookstore", "M": 12, "relations": 144},
        "one_in_flight_action": True,
        "navigate_to_pose_allowed": 0,
        "gazebo_exploration_starts": 0,
        "explorer_starts": 0,
        "problems": qualified,
    }
    cohort = {
        "schema": "tag_ch2_experiment1_second_batch_c1_cohort_v1",
        "status": "SECOND_BATCH_C1_ADMISSION_COMPLETE",
        "algorithm_source_revision": git_head(),
        "explorer_source_revision": "11bf6c2a542d05c924d1902e1e72588f9932ece2",
        "planned_problem_count": len(qualified),
        "qualified_problem_count": len(qualified),
        "planned_relation_count": total,
        "source_map_association": "NOT_VERIFIED",
        "formal_l3_qualification": "NOT_GRANTED",
        "problems": qualified,
        "excluded_planned_problems": [],
    }
    index_fields = ["problem_id", "scene", "start_id", "episode_id", "run_id", "stage", "candidate_count_M", "effective_horizon_K", "selection_status", "data_qualification", "planned_relation_count", "raw_c1_path", "raw_c1_sha256"]
    with (output / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_C1_PROBLEM_INDEX.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=index_fields, lineterminator="\n")
        writer.writeheader()
        for row in qualified:
            writer.writerow({
                "problem_id": row["problem_id"], "scene": row["scene"], "start_id": row["start_id"],
                "episode_id": row["episode_id"], "run_id": row["run_id"], "stage": row["stage"],
                "candidate_count_M": row["candidate_count_M"], "effective_horizon_K": row["effective_horizon_K"],
                "selection_status": row["selection_status"], "data_qualification": row["fixed_problem_data_qualification"],
                "planned_relation_count": row["planned_relation_count"], "raw_c1_path": row["raw_c1_path"],
                "raw_c1_sha256": row["raw_c1_sha256"],
            })
    (output / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_C1_COHORT_V1.json").write_text(json.dumps(cohort, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_PLAN_V1.json").write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": cohort["status"], "problem_count": len(qualified), "relation_count": total, "pilot_a": plan["pilot_a"], "pilot_b": plan["pilot_b"], "large_m": plan["large_m"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
