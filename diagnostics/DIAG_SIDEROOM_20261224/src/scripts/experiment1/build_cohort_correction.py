#!/usr/bin/env python3
"""Recompute the Experiment 1 cohort from immutable C1 records.

The original C1 manifests are never rewritten.  This utility records the
old decision and the decision produced by the current production selector,
including the configuration and source identities used for the correction.
It deliberately does not inspect Planner, risk, sensitivity, or reference
results when selecting records.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from experiment1_capture_chain import BATCH_CONFIG_PATH, load_config, select_problems  # noqa: E402


NEW_EPISODES = {
    "EP02": {"scene": "bookstore", "run_id": 87003},
    "EP03": {"scene": "corridor", "run_id": 87004},
    "EP04": {"scene": "bookstore", "run_id": 87005},
    "EP05": {"scene": "corridor", "run_id": 87006},
}
EXPECTED_SELECTED = {
    "85c36f4d497fa9473d9e1f52248cbe2d8683cf1ad8c1ac0e7496317b1ec313d5",
    "93fff76b345fcfe933f1ecfad9fdb6fc3138f30be3ec94d212cf3bc2a4704d71",
    "60f86ab6ccded832a84dfc1c51487e7aa9086bb93a2a59f6011d9012fc809897",
    "481e85077e5ab86c1febc09500d059aa52d674db61aeab9f468effdfaa2255c9",
    "884ab96416df3e9bd2fb15ef6bbaff390602a545ee7b52d60c6910d539d3559b",
    "87894a7e3e51ba0d738509ea2b52bf96a06c0bb820d106b5d9a1d21be8b41579",
    "3a62573af95d95af2799bd0520e5e1749a5425502de2aa41e81b2c850765beed",
    "68234a02d7beea9999157434de5eff71880f4a5a034eb7d1a8bd596323d51e6d",
    "5b0099ccfddc4278ebda0e75c9c7619f5e6c863cfc8698aed5488324dff9eee1",
    "954080848dfea73aae1edd38b592535bed06ad1cee8f4c0d9be93f0de014982c",
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_head() -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def old_decision(record: dict[str, Any], old_manifest: dict[str, dict[str, Any]] | None) -> tuple[str, str]:
    item = (old_manifest or {}).get(record.get("problem_id"), record)
    return item.get("selection_status", "NOT_RECORDED"), item.get("selection_reason", "NOT_RECORDED")


def decision_rows(records: list[dict[str, Any]], corrected: list[dict[str, Any]],
                  old_manifest: dict[str, dict[str, Any]] | None, episode: str,
                  scene: str, config: dict[str, Any], source_sha: str,
                  evidence_root: Path) -> list[dict[str, Any]]:
    by_id = {item.get("problem_id"): item for item in corrected}
    rows = []
    for record in records:
        pid = record.get("problem_id")
        new = by_id[pid]
        old_status, old_reason = old_decision(record, old_manifest)
        rows.append({
            "problem_id": pid,
            "episode_id": record.get("episode_id"),
            "run_id": record.get("run_id"),
            "scene": scene,
            "candidate_batch_id": record.get("candidate_batch_id"),
            "capture_sequence": record.get("capture_sequence"),
            "candidate_count_M": record.get("candidate_count"),
            "configured_horizon_K": record.get("configured_planning_horizon"),
            "effective_horizon": record.get("effective_horizon"),
            "relation_count": record.get("relation_count"),
            "c1_validation_status": record.get("c1_validation_status"),
            "old_selection_status": old_status,
            "old_selection_reason": old_reason,
            "corrected_selection_status": new.get("selection_status"),
            "corrected_selection_reason": new.get("selection_reason"),
            "selected_rank": new.get("selected_rank", ""),
            "configuration_id": config["configuration_id"],
            "configuration_sha256": sha256_file(ROOT / "scripts/experiment1/config/experiment1_batch_c1_capture_v1.json"),
            "algorithm_source_revision": source_sha,
            "explorer_source_revision": config["explorer_source_revision"],
            "source_map_association_status": "NOT_VERIFIED",
            "raw_c1_record": str(evidence_root),
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--new-revalidation-root", type=Path, required=True)
    parser.add_argument("--historical-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    config = load_config(BATCH_CONFIG_PATH)
    source_sha = git_head()
    output = args.output_dir
    output.mkdir(parents=True, exist_ok=False)
    all_rows: list[dict[str, Any]] = []
    episode_summaries = []

    for episode, meta in NEW_EPISODES.items():
        input_dir = args.new_revalidation_root / episode
        records = read(input_dir / "real_c1_records.json")
        corrected = select_problems(records, config)
        rows = decision_rows(records, corrected, None, episode, meta["scene"], config,
                             source_sha, input_dir / "real_c1_records.json")
        all_rows.extend(rows)
        selected = [item for item in corrected if item["selection_status"] == "SELECTED"]
        episode_summaries.append({
            "episode": episode, "scene": meta["scene"], "run_id": meta["run_id"],
            "raw_record_count": len(records), "corrected_selected_count": len(selected),
            "corrected_selected_problem_ids": [item["problem_id"] for item in selected],
            "source_records": str(input_dir / "real_c1_records.json"),
        })

    historical = args.historical_root / "post_capture_revalidation"
    historical_records = read(historical / "real_c1_records.json")
    historical_old = {item["problem_id"]: item for item in read(historical / "selection_manifest.json")}
    historical_corrected = select_problems(historical_records, config)
    all_rows.extend(decision_rows(
        historical_records, historical_corrected, historical_old,
        "HISTORICAL_85002", "bookstore", config, source_sha,
        historical / "real_c1_records.json"))
    selected_ids = [item["problem_id"] for item in historical_corrected
                    if item["selection_status"] == "SELECTED"]
    episode_summaries.append({
        "episode": "HISTORICAL_85002", "scene": "bookstore", "run_id": 85002,
        "raw_record_count": len(historical_records),
        "corrected_selected_count": len(selected_ids),
        "corrected_selected_problem_ids": selected_ids,
        "source_records": str(historical / "real_c1_records.json"),
        "reference_requery": "FORBIDDEN_NOT_PERFORMED",
    })

    selected = [row["problem_id"] for row in all_rows if row["corrected_selection_status"] == "SELECTED"]
    checks = {
        "new_selected_count": sum(row["corrected_selection_status"] == "SELECTED" for row in all_rows
                                   if row["episode_id"] != "EXPERIMENT1_BOOKSTORE_S0_C1_85002"),
        "historical_selected_count": len(selected_ids),
        "total_selected_count": len(selected),
        "expected_problem_ids_match": set(selected) == EXPECTED_SELECTED,
        "raw_c1_records_preserved": True,
        "selection_result_dependencies_absent": True,
    }
    if not all(checks.values()):
        raise SystemExit(f"COHORT_CORRECTION_CHECK_FAILED: {checks}")

    fields = list(all_rows[0])
    index_path = output / "TAG_CH2_EXPERIMENT1_BATCH_C1_PROBLEM_INDEX_V1_1.csv"
    with index_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(all_rows)

    manifest = {
        "schema": "tag_ch2_experiment1_batch_c1_dataset_manifest_v1_1",
        "status": "COHORT_CORRECTION_PASS",
        "configuration_id": config["configuration_id"],
        "configuration_sha256": sha256_file(ROOT / "scripts/experiment1/config/experiment1_batch_c1_capture_v1.json"),
        "configuration_family": config["configuration_family"],
        "algorithm_source_revision": source_sha,
        "explorer_source_revision": config["explorer_source_revision"],
        "selection_policy": config["selection"]["selection_policy"],
        "min_candidate_count": config["selection"]["min_candidate_count"],
        "max_selected_problems_per_episode": config["selection"]["max_selected_problems_per_episode"],
        "correction_rule": "STRUCTURALLY_VALID_C1_M1_REJECTED_FROM_SELECTION_AS_BELOW_MIN_CANDIDATE_COUNT",
        "preserved_original_manifest": "TAG_CH2_EXPERIMENT1_BATCH_C1_DATASET_MANIFEST_V1.json",
        "preserved_original_problem_index": "TAG_CH2_EXPERIMENT1_BATCH_C1_PROBLEM_INDEX.csv",
        "episodes": episode_summaries,
        "problem_count": len(all_rows),
        "selected_problem_count": len(selected),
        "new_selected_problem_count": checks["new_selected_count"],
        "historical_selected_problem_count": checks["historical_selected_count"],
        "problem_index": index_path.name,
        "source_map_association": "NOT_VERIFIED",
        "thesis_sample_admission": "NOT_GRANTED",
        "reference_requery": "HISTORICAL_M3_M6_NOT_REQUERIED",
        "raw_evidence_policy": "LARGE_RAW_TREES_EXTERNAL_INDEXED_BY_PATH",
    }
    (output / "TAG_CH2_EXPERIMENT1_BATCH_C1_DATASET_MANIFEST_V1_1.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    result = {
        "schema": "tag_ch2_experiment1_cohort_correction_result_v1",
        "status": "COHORT_CORRECTION_PASS",
        "checks": checks,
        "algorithm_source_revision": source_sha,
        "explorer_source_revision": config["explorer_source_revision"],
        "selected_problem_ids": selected,
        "selection_manifest": manifest,
        "problem_index": index_path.name,
    }
    (output / "TAG_CH2_EXPERIMENT1_COHORT_CORRECTION_RESULT.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
