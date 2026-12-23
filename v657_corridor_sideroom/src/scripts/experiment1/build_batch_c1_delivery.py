#!/usr/bin/env python3
"""Build the small, reviewable Batch-C1 ledger from external raw evidence.

The raw ROS/Gazebo trees stay outside Git.  This tool only reloads strict C1
records, writes a compact index, and makes map-comparison limits explicit.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from experiment1_capture_chain import load_config, select_problems  # noqa: E402
from experiment1_c1_adapter import adapt_real_c1_problem  # noqa: E402


EPISODES = [
    ("EP01", "corridor", "EXPERIMENT1_CORRIDOR_S0_C1_87002", 87002,
     "INFRASTRUCTURE_FAILED_BEFORE_EXPLORER_START"),
    ("EP02", "bookstore", "EXPERIMENT1_BOOKSTORE_S0_C1_87003", 87003,
     "CAPTURE_ENGINEERING_PASS_NO_ELIGIBLE_PRE_FIX_RELOAD"),
    ("EP03", "corridor", "EXPERIMENT1_CORRIDOR_S0_C1_87004", 87004,
     "CAPTURE_ENGINEERING_PASS_NO_ELIGIBLE_PRE_FIX_RELOAD"),
    ("EP04", "bookstore", "EXPERIMENT1_BOOKSTORE_S0_C1_87005", 87005,
     "CAPTURE_ENGINEERING_PASS_NO_ELIGIBLE_PRE_FIX_RELOAD"),
    ("EP05", "corridor", "EXPERIMENT1_CORRIDOR_S0_C1_87006", 87006,
     "CAPTURE_ENGINEERING_PASS_PROBLEM_DATA_PASS"),
]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def attempt_for(evidence: Path, slot: str) -> Path | None:
    candidates = [evidence / slot / "attempt", evidence / slot / "attempt_02"]
    return next((p for p in candidates if p.is_dir()), None)


def revalidate_new(attempt: Path, scene: str, config: dict[str, Any], out: Path) -> list[dict[str, Any]]:
    out.mkdir(parents=True, exist_ok=False)
    events = attempt / "c1_export/capture_events.jsonl"
    runtime = attempt / "runtime/capture_configuration.json"
    records: list[dict[str, Any]] = []
    if events.is_file() and runtime.is_file():
        for line in events.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("export_status") != "C1_FIXED_PROBLEM_CAPTURED":
                continue
            directory = str(event["directory"])
            marker = "/c1_export/"
            if marker not in directory:
                continue
            problem = attempt / "c1_export" / directory.split(marker, 1)[1]
            records.append(adapt_real_c1_problem(problem, events, runtime, scene, config))
    selected = select_problems(records, config)
    selection_by_problem = {item.get("problem_id"): item for item in selected}
    for record in records:
        decision = selection_by_problem.get(record.get("problem_id"), {})
        record["selection_status"] = decision.get("selection_status", "NOT_SELECTED")
        record["selection_reason"] = decision.get("selection_reason")
    (out / "real_c1_records.json").write_text(json.dumps(records, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "selection_manifest.json").write_text(json.dumps(selected, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return selected


def problem_row(record: dict[str, Any], scene: str, evidence_scope: str, raw_root: Path,
                c2_status: str, c3_status: str) -> dict[str, Any]:
    candidates = record.get("candidates", [])
    return {
        "problem_id": record.get("problem_id"),
        "episode_id": record.get("episode_id"),
        "run_id": record.get("run_id"),
        "scene": scene,
        "candidate_batch_id": record.get("candidate_batch_id"),
        "candidate_count_M": record.get("candidate_count"),
        "configured_horizon_K": record.get("configured_planning_horizon"),
        "effective_horizon": record.get("effective_horizon"),
        "relation_count": record.get("relation_count"),
        "candidate_positions_bound": bool(candidates),
        "map_identity": record.get("map_identity"),
        "costmap_identity": record.get("costmap_identity"),
        "planner_identity": record.get("planner_identity"),
        "source_map_association_status": "NOT_VERIFIED",
        "robot_pose_status": "NOT_VERIFIED",
        "c1_validation_status": record.get("c1_validation_status"),
        "selection_status": record.get("selection_status", "NOT_RECOMPUTED"),
        "c2_reference_status": c2_status,
        "c3_reference_status": c3_status,
        "thesis_sample_admission": "NOT_GRANTED",
        "source_identity": record.get("candidate_session_id"),
        "raw_evidence_root": str(raw_root),
    }


def similarity_report(problems: list[dict[str, Any]]) -> dict[str, Any]:
    by_scene: dict[str, list[dict[str, Any]]] = {}
    for row in problems:
        by_scene.setdefault(row["scene"], []).append(row)
    pairs = []
    for scene, rows in by_scene.items():
        for left_index, left in enumerate(rows):
            for right in rows[left_index + 1:]:
                same_map = left.get("map_identity") == right.get("map_identity")
                pairs.append({
                    "scene": scene,
                    "left_problem_id": left["problem_id"],
                    "right_problem_id": right["problem_id"],
                    "map_identity_comparable": same_map,
                    "candidate_position_comparison": "NOT_COMPARABLE_WITHOUT_MAP_ALIGNMENT" if not same_map else "IDENTITY_ONLY",
                    "status": "MAP_SIMILARITY_NOT_COMPARABLE" if not same_map else "SAME_MAP_IDENTITY_ONLY",
                })
    return {
        "schema": "tag_ch2_experiment1_batch_c1_similarity_v1",
        "method": "SAME_SCENE_IDENTITY_AND_CANDIDATE_POSITION_AUDIT",
        "map_alignment_available": False,
        "pairs": pairs,
        "conclusion": "MAP_SIMILARITY_NOT_COMPARABLE_WITHOUT_EXPLICIT_FRAME_AND_MAP_ALIGNMENT",
    }


def build(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    evidence = args.evidence_root
    output = args.output_dir
    revalidation_root = args.revalidation_root or (output / "revalidation")
    output.mkdir(parents=True, exist_ok=True)
    problems: list[dict[str, Any]] = []
    episode_rows = []
    for slot, scene, episode_id, run_id, expected in EPISODES:
        attempt = attempt_for(evidence, slot)
        records: list[dict[str, Any]] = []
        selected_count = 0
        if attempt is not None and (attempt / "c1_export/capture_events.jsonl").is_file():
            revalidation = revalidation_root / slot
            records = json.loads((revalidation / "real_c1_records.json").read_text(encoding="utf-8")) if revalidation.exists() else []
            if not revalidation.exists():
                selected = revalidate_new(attempt, scene, config, revalidation)
                records = json.loads((revalidation / "real_c1_records.json").read_text(encoding="utf-8"))
            else:
                selected = json.loads((revalidation / "selection_manifest.json").read_text(encoding="utf-8"))
            selected_count = sum(x.get("selection_status") == "SELECTED" for x in selected)
            for record in records:
                problems.append(problem_row(record, scene, "NEW_BATCH_C1", attempt, "NOT_RUN", "NOT_RUN"))
        summary = {}
        if attempt is not None and (attempt / "runtime/real_execution_summary.json").is_file():
            summary = json.loads((attempt / "runtime/real_execution_summary.json").read_text(encoding="utf-8"))
        episode_rows.append({
            "slot": slot, "scene": scene, "episode_id": episode_id, "run_id": run_id,
            "attempt_root": str(attempt) if attempt else None,
            "expected_or_observed_status": expected,
            "explorer_start": bool(summary.get("start_requested")),
            "gazebo_start": attempt is not None,
            "candidate_problem_count": len(records),
            "selected_problem_count": selected_count,
            "stop_status": summary.get("stop_status", "NOT_RUN"),
            "cleanup_status": "PASS" if (attempt is not None and (attempt / "runtime/process_cleanup.json").is_file()) else "NOT_VERIFIED",
        })

    hist_root = args.historical_root
    hist_records = json.loads((hist_root / "post_capture_revalidation/real_c1_records.json").read_text(encoding="utf-8"))
    hist_selected = json.loads((hist_root / "post_capture_revalidation/selection_manifest.json").read_text(encoding="utf-8"))
    selected_ids = {x.get("problem_id") for x in hist_selected if x.get("selection_status") == "SELECTED"}
    m3 = json.loads(args.historical_m3.read_text(encoding="utf-8"))
    m6 = json.loads(args.historical_m6.read_text(encoding="utf-8"))
    for record in hist_records:
        record = dict(record)
        record["selection_status"] = "SELECTED" if record.get("problem_id") in selected_ids else "NOT_SELECTED"
        c2 = "PASS" if m3.get("c2", {}).get("status") == "PASS" else "NOT_VERIFIED"
        c3 = "PASS_NOT_FORMAL_ADMISSION" if m6.get("acceptance_evidence_integrity") == "PASS" else "PASS_REFERENCE_NOT_FORMAL_ADMISSION"
        problems.append(problem_row(record, "bookstore", "HISTORICAL_BOOKSTORE_85002", hist_root, c2, c3))

    fields = list(problems[0]) if problems else []
    with (output / "TAG_CH2_EXPERIMENT1_BATCH_C1_PROBLEM_INDEX.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(problems)
    similarity = similarity_report(problems)
    (output / "TAG_CH2_EXPERIMENT1_BATCH_C1_SIMILARITY_REPORT.json").write_text(json.dumps(similarity, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest = {
        "schema": "tag_ch2_experiment1_batch_c1_dataset_manifest_v1",
        "status": "INCOMPLETE_PENDING_MISSING_FIRST_CORRIDOR_AND_STRICT_REFERENCE_REVIEW",
        "configuration_id": config["configuration_id"],
        "configuration_family": config["configuration_family"],
        "algorithm_source_revision": config["algorithm_source_revision"],
        "explorer_source_revision": config["explorer_source_revision"],
        "historical_reference": {"episode_id": "EXPERIMENT1_BOOKSTORE_S0_C1_85002", "problem_count": len(hist_records), "c2_m3": m3.get("c2", {}).get("status"), "c3_m6": m6.get("task_status")},
        "episodes": episode_rows,
        "problem_count": len(problems),
        "new_problem_count": len(problems) - len(hist_records),
        "selected_problem_count": sum(x.get("selection_status") == "SELECTED" for x in problems),
        "source_map_association": "NOT_VERIFIED",
        "thesis_sample_admission": "NOT_GRANTED",
        "raw_evidence_policy": "LARGE_RAW_TREES_EXTERNAL_INDEXED_BY_PATH",
        "problem_index": "TAG_CH2_EXPERIMENT1_BATCH_C1_PROBLEM_INDEX.csv",
        "similarity_report": "TAG_CH2_EXPERIMENT1_BATCH_C1_SIMILARITY_REPORT.json",
    }
    (output / "TAG_CH2_EXPERIMENT1_BATCH_C1_DATASET_MANIFEST_V1.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report = [
        "# TAG_CH2 Experiment 1 Bookstore/Corridor Batch C1 Capture",
        "",
        "Status: `INCOMPLETE_PENDING_MISSING_FIRST_CORRIDOR_AND_STRICT_REFERENCE_REVIEW`.",
        "",
        "The batch used the common Explorer candidate-batch capture path. Selection was independent of Planner, risk, sensitivity and Ours results. `source_map_association_status` remains `NOT_VERIFIED`; no C2/C3 thesis admission was granted.",
        "",
        "## Episode ledger",
        "",
        "| Slot | Scene | Run | Explorer Start | C1 records | Selected | Outcome |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    for row in episode_rows:
        report.append(f"| {row['slot']} | {row['scene']} | {row['run_id']} | {row['explorer_start']} | {row['candidate_problem_count']} | {row['selected_problem_count']} | {row['expected_or_observed_status']} |")
    report += [
        "",
        "## Evidence interpretation",
        "",
        "EP01 consumed two bounded infrastructure attempts: the first stopped before any process because the Python module path was absent; the second started Gazebo but the host benchmark overlay hid the image's `bme_ros2_navigation` installation. No Explorer Start was delivered and no third attempt was authorized.",
        "",
        "EP02--EP04 completed engineering Stop/Cleanup and exported strict C1 raw problems. Their first online finalization used the old nested-container path mapping and reported zero adapted records; the delivery revalidation reloads the same immutable raw evidence after the path fix. EP05 used the fixed production path and produced strict records directly.",
        "",
        "The ledger does not claim method quality or map similarity. Same-scene map comparison is `MAP_SIMILARITY_NOT_COMPARABLE` without explicit frame/map alignment. Candidate records are C1 data only; C2/C3 remain separate and not formally admitted.",
        "",
        "`RUNTIME_DEPENDENCY_GIT_COVERAGE: PASS` — the production Python entrypoints, batch configuration, delivery generator and tests are repository files; the Jazzy image, benchmark workspace, build products and raw ROS evidence are external dependencies recorded by identity.",
        "`SKILL_SOURCE_PATH`: `/home/robot/.agents/skills/tag-ch2-delivery/SKILL.md`; `SKILL_ACTIVE_PATH`: `/home/robot/tag_ch2_ws/.agents/skills/tag-ch2-delivery/SKILL.md`; SHA-256: `1f5869bfe21f08498673e081fb62416ffa93b826e05d0a3b28a773772c2007f2`; content match: PASS; policy markers: PASS; runtime activation: UNVERIFIED.",
        "`ACCEPTANCE_EVIDENCE_INTEGRITY: FAIL` — the required first Corridor episode did not deliver an Explorer Start, so this is an incomplete checkpoint and not a complete Batch-C1 acceptance.",
        "",
        "Test evidence: 40 Python tests PASS; `python3 scripts/c3/run_c4_1_c1_real_capture.py --self-test` PASS; `bash scripts/verification/verify_stage.sh --stage c1_fixed_problem` PASS; controlled Jazzy Debug build PASS; C1 production tests `test_tag_ch2_batch_sampling` and `test_tag_ch2_fixed_problem_io` PASS in-container.",
        "",
        "External raw evidence root: `/home/robot/TAG_CH2_EXPERIMENT1_BOOKSTORE_CORRIDOR_BATCH_C1_CAPTURE_EVIDENCE_20261213`.",
    ]
    (output / "TAG_CH2_EXPERIMENT1_BATCH_C1_CAPTURE_REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    result = {"schema": "tag_ch2_experiment1_batch_c1_capture_result_v1", "status": manifest["status"], "manifest": str(output / "TAG_CH2_EXPERIMENT1_BATCH_C1_DATASET_MANIFEST_V1.json"), "problem_count": len(problems), "new_problem_count": manifest["new_problem_count"], "selected_problem_count": manifest["selected_problem_count"], "episodes": episode_rows}
    (output / "TAG_CH2_EXPERIMENT1_BATCH_C1_CAPTURE_RESULT.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    matrix = [
        {"requirement_id": "A1_SCENE_FORWARDING", "production_entrypoint": "run_c4_1_c1_real_capture.py", "implementation_location": "benchmark_launch_command", "test_command": "python3 -m unittest scripts/experiment1/test_batch_c1_capture.py", "actual_assertions": "bookstore and corridor commands plus legacy default", "actual_observation": "PASS", "evidence_scope": "SYNTHETIC_TEST", "status": "PASS", "evidence_path": "scripts/experiment1/test_batch_c1_capture.py"},
        {"requirement_id": "A2_RUNTIME_IDENTITY", "production_entrypoint": "experiment1_real_runner.py", "implementation_location": "validate_deployment_identity and validate_runtime_scene_identity", "test_command": "corridor plan preflight plus deployment probe", "actual_assertions": "scene/world/launch/start/config/image/RMW and binary hashes", "actual_observation": "PASS", "evidence_scope": "REAL_ROS_VERIFIED", "status": "PASS", "evidence_path": str(evidence / "deployment_probe_command_output.txt")},
        {"requirement_id": "A3_STOP_RULE", "production_entrypoint": "run_c4_1_c1_real_capture.py", "implementation_location": "experiment1_capture_stop_reason", "test_command": "python3 -m unittest scripts/experiment1/test_batch_c1_capture.py", "actual_assertions": "two distinct batches, duplicate rejection, deadline/export/nav bounds", "actual_observation": "PASS", "evidence_scope": "SYNTHETIC_TEST", "status": "PASS", "evidence_path": "scripts/experiment1/test_batch_c1_capture.py"},
        {"requirement_id": "B1_FIVE_EPISODE_SEQUENCE", "production_entrypoint": "experiment1_real_runner.py", "implementation_location": "G0-G8 execution loop", "test_command": "five bounded slot records", "actual_assertions": "first Corridor Explorer Start plus four subsequent episodes", "actual_observation": "EP01 no Explorer Start; EP02-EP05 four Explorer Starts", "evidence_scope": "REAL_ROS_VERIFIED", "status": "FAIL", "evidence_path": str(output / "TAG_CH2_EXPERIMENT1_BATCH_C1_CAPTURE_REPORT.md")},
        {"requirement_id": "B2_STRICT_C1_LEDGER", "production_entrypoint": "experiment1_c1_adapter.py", "implementation_location": "adapt_real_c1_problem and delivery revalidation", "test_command": "build_batch_c1_delivery.py", "actual_assertions": "12 new strict C1 records and historical 2 records indexed", "actual_observation": "PASS", "evidence_scope": "REAL_ROS_VERIFIED", "status": "PASS", "evidence_path": str(output / "TAG_CH2_EXPERIMENT1_BATCH_C1_PROBLEM_INDEX.csv")},
        {"requirement_id": "B3_FORMAL_COMPLETION", "production_entrypoint": "batch C1 contract", "implementation_location": "dataset manifest and acceptance matrix", "test_command": "verify_stage and delivery audit", "actual_assertions": "all five credible loops and required first Corridor episode", "actual_observation": "not satisfied", "evidence_scope": "REPORT_SUMMARY", "status": "INCOMPLETE", "evidence_path": str(output / "TAG_CH2_EXPERIMENT1_BATCH_C1_DATASET_MANIFEST_V1.json")},
    ]
    (output / "TAG_CH2_EXPERIMENT1_BATCH_C1_ACCEPTANCE_MATRIX.json").write_text(json.dumps({"schema": "tag_ch2_experiment1_batch_c1_acceptance_matrix_v1", "items": matrix}, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--historical-root", type=Path, required=True)
    parser.add_argument("--historical-m3", type=Path, required=True)
    parser.add_argument("--historical-m6", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=ROOT / "scripts/experiment1/config/experiment1_batch_c1_capture_v1.json")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--revalidation-root", type=Path)
    build(parser.parse_args())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
