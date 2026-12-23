#!/usr/bin/env python3
"""Assemble compact, reviewable metadata from the eight saved C3 batches."""
from __future__ import annotations

import argparse
import csv
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

ORDER = [
    ("01_EP02_M2_attempt_02", "EP02", "85c36f4d497fa9473d9e1f52248cbe2d8683cf1ad8c1ac0e7496317b1ec313d5", 2),
    ("02_EP05_M2", "EP05", "3a62573af95d95af2799bd0520e5e1749a5425502de2aa41e81b2c850765beed", 2),
    ("03_EP02_M4", "EP02", "93fff76b345fcfe933f1ecfad9fdb6fc3138f30be3ec94d212cf3bc2a4704d71", 4),
    ("04_EP04_M5_A", "EP04", "884ab96416df3e9bd2fb15ef6bbaff390602a545ee7b52d60c6910d539d3559b", 5),
    ("05_EP04_M5_B", "EP04", "87894a7e3e51ba0d738509ea2b52bf96a06c0bb820d106b5d9a1d21be8b41579", 5),
    ("06_EP05_M6", "EP05", "68234a02d7beea9999157434de5eff71880f4a5a034eb7d1a8bd596323d51e6d", 6),
    ("07_EP03_M6", "EP03", "481e85077e5ab86c1febc09500d059aa52d674db61aeab9f468effdfaa2255c9", 6),
    ("08_EP03_M7", "EP03", "60f86ab6ccded832a84dfc1c51487e7aa9086bb93a2a59f6011d9012fc809897", 7),
]


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--cohort-index", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    evidence_root = args.evidence_root.resolve()
    output = args.output_dir
    output.mkdir(parents=True, exist_ok=False)
    plan = load(args.plan)
    index = {row["problem_id"]: row for row in csv.DictReader(args.cohort_index.open(encoding="utf-8", newline=""))}
    problems = []
    relation_rows = []
    summary_rows = []
    total_actions = 0
    total_relations = 0
    for sequence, (label, episode, problem_id, m) in enumerate(ORDER, 1):
        root = evidence_root / label
        formal = load(root / "formal_cost_result.json")
        run = load(root / "run/run_result.json")
        context = next((root / "run/environment/contexts").glob("reference_context_*"))
        context_manifest = load(context / "context_manifest.json")
        cost_identity = load(context / "controlled_costmap_identity.json")
        map_comparison = load(context / "map_comparison.json")
        if formal["problem_id"] != problem_id or formal["legal_relation_count"] != m * m:
            raise SystemExit(f"DATASET_BINDING_FAILED:{label}")
        if formal["status"] != "C3_3_A_FORMAL_BATCH_COST_RECOMPUTED" or formal["l3_granted"]:
            raise SystemExit(f"DATASET_QUALIFICATION_FAILED:{label}")
        statuses = Counter(item["effective_query_status"] for item in formal["relations"])
        actions = formal["legal_relation_count"]
        total_actions += actions
        total_relations += len(formal["relations"])
        cohort = index[problem_id]
        problem = {
            "sequence": sequence,
            "evidence_label": label,
            "episode_id": episode,
            "problem_id": problem_id,
            "candidate_count_M": m,
            "candidate_batch_id": cohort["candidate_batch_id"],
            "capture_sequence": int(cohort["capture_sequence"]),
            "selection_status": cohort["corrected_selection_status"],
            "selection_reason": cohort["corrected_selection_reason"],
            "reference_context_id": run["reference_context_id"],
            "batch_id": formal["batch_id"],
            "legal_relation_count": m * m,
            "submitted_action_count": run["action_submission_count"],
            "committed_relation_count": formal["committed_relation_count"],
            "effective_query_status_counts": dict(sorted(statuses.items())),
            "query_wall_time_s": run["query_wall_time_s"],
            "c2_context_validation": run["context_validation"]["status"],
            "planner_configuration_identity": run["planner_configuration_identity"],
            "planner_implementation_identity": run["planner_implementation_identity"],
            "c2_costmap_content_id": cost_identity["content_id"],
            "c2_map_comparison_status": map_comparison["costmap_comparison_status"],
            "source_map_association": "NOT_VERIFIED",
            "cleanup_status": run["cleanup"]["status"],
            "independent_cost_status": formal["independent_cost_status"],
            "formal_reference_matrix": False,
            "l3_granted": False,
            "evidence_root": str(root),
        }
        problems.append(problem)
        for relation in formal["relations"]:
            relation_rows.append({
                "sequence": sequence, "evidence_label": label, "episode_id": episode,
                "problem_id": problem_id, "candidate_count_M": m,
                "reference_context_id": run["reference_context_id"], "batch_id": formal["batch_id"],
                "relation_index": relation["relation_index"],
                "source_node_id": relation["source_node_id"], "target_node_id": relation["target_node_id"],
                "query_id": relation["query_id"], "effective_query_status": relation["effective_query_status"],
                "query_validity": relation["query_validity"],
                "independent_reference_cost": relation["independent_reference_cost"],
                "reported_reference_cost": relation["reported_reference_cost"],
                "absolute_cost_difference": relation["absolute_cost_difference"],
                "path_point_count": relation["path_point_count"],
                "independent_path_polyline_length_m": relation["independent_path_polyline_length_m"],
                "attempt_id": relation["attempt_id"], "audit_sha256": relation["audit_sha256"],
                "execution_proof_sha256": relation["execution_proof_sha256"],
            })
        summary_rows.append({
            "sequence": sequence, "evidence_label": label, "episode_id": episode,
            "problem_id": problem_id, "M": m, "planned_actions": m * m,
            "observed_actions": run["action_submission_count"], "committed_relations": formal["committed_relation_count"],
            "success_count": statuses.get("SUCCESS", 0), "no_valid_path_count": statuses.get("NO_VALID_PATH", 0),
            "timeout_count": statuses.get("TIMEOUT", 0), "unknown_count": statuses.get("UNKNOWN", 0),
            "query_wall_time_s": run["query_wall_time_s"], "cleanup_status": run["cleanup"]["status"],
            "independent_cost_status": formal["independent_cost_status"],
            "formal_reference_matrix": "false", "l3_granted": "false", "source_map_association": "NOT_VERIFIED",
        })

    if total_actions != 195 or total_relations != 195:
        raise SystemExit(f"TOTAL_ACTION_BUDGET_FAILED:{total_actions}:{total_relations}")
    relation_fields = list(relation_rows[0])
    with (output / "TAG_CH2_EXPERIMENT1_BATCH_REFERENCE_RELATIONS.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=relation_fields, lineterminator="\n")
        writer.writeheader(); writer.writerows(relation_rows)
    summary_fields = list(summary_rows[0])
    with (output / "TAG_CH2_EXPERIMENT1_BATCH_REFERENCE_SUMMARY.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=summary_fields, lineterminator="\n")
        writer.writeheader(); writer.writerows(summary_rows)
    dataset = {
        "schema": "tag_ch2_experiment1_batch_reference_dataset_v1",
        "status": "BATCH_CONTROLLED_REFERENCE_COMPLETE_PENDING_GPT_REVIEW",
        "algorithm_source_revision": subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
        "explorer_source_revision": "11bf6c2a542d05c924d1902e1e72588f9932ece2",
        "selection_policy": "FIRST_TWO_DISTINCT_ELIGIBLE_DECISION_STATES",
        "selected_problem_count": len(problems), "total_relation_count": total_relations,
        "formal_action_budget": 195, "observed_action_count": total_actions,
        "historical_m3_m6_requery": "FORBIDDEN_NOT_PERFORMED",
        "all_problem_batches_complete": all(item["committed_relation_count"] == item["legal_relation_count"] for item in problems),
        "all_cleanup_pass": all(item["cleanup_status"] == "PASS" for item in problems),
        "all_independent_costs_pass": all(item["independent_cost_status"] == "PASS" for item in problems),
        "effective_query_status_totals": dict(sorted(Counter(row["effective_query_status"] for row in relation_rows).items())),
        "source_map_association": "NOT_VERIFIED", "formal_reference_matrix": False, "l3_granted": False,
        "decision_quality": "REFERENCE_COST_EVIDENCE_ONLY; NO_OURS_DECISION_QUALITY_CLAIM",
        "dataset_boundaries": ["C2 controlled costmap is not asserted source-identical to C1 raw costmap", "NO strategy superiority claim", "NO formal reference matrix admission"],
        "relations_csv": "TAG_CH2_EXPERIMENT1_BATCH_REFERENCE_RELATIONS.csv",
        "summary_csv": "TAG_CH2_EXPERIMENT1_BATCH_REFERENCE_SUMMARY.csv",
        "problems": problems,
        "evidence_root": str(evidence_root),
    }
    (output / "TAG_CH2_EXPERIMENT1_BATCH_REFERENCE_DATASET_V1.json").write_text(
        json.dumps(dataset, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": dataset["status"], "selected_problem_count": len(problems),
                      "relation_count": total_relations, "action_count": total_actions,
                      "status_totals": dataset["effective_query_status_totals"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
