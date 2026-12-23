#!/usr/bin/env python3
"""Freeze the Experiment 1 C2/C3 order and action budget before execution."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]

ORDER = [
    ("EP02", "85c36f4d497fa9473d9e1f52248cbe2d8683cf1ad8c1ac0e7496317b1ec313d5", 2, 4),
    ("EP05", "3a62573af95d95af2799bd0520e5e1749a5425502de2aa41e81b2c850765beed", 2, 4),
    ("EP02", "93fff76b345fcfe933f1ecfad9fdb6fc3138f30be3ec94d212cf3bc2a4704d71", 4, 16),
    ("EP04", "884ab96416df3e9bd2fb15ef6bbaff390602a545ee7b52d60c6910d539d3559b", 5, 25),
    ("EP04", "87894a7e3e51ba0d738509ea2b52bf96a06c0bb820d106b5d9a1d21be8b41579", 5, 25),
    ("EP05", "68234a02d7beea9999157434de5eff71880f4a5a034eb7d1a8bd596323d51e6d", 6, 36),
    ("EP03", "481e85077e5ab86c1febc09500d059aa52d674db61aeab9f468effdfaa2255c9", 6, 36),
    ("EP03", "60f86ab6ccded832a84dfc1c51487e7aa9086bb93a2a59f6011d9012fc809897", 7, 49),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cohort-index", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = list(csv.DictReader(args.cohort_index.open(encoding="utf-8", newline="")))
    by_id = {row["problem_id"]: row for row in rows}
    if len(by_id) != len(rows):
        raise SystemExit("DUPLICATE_COHORT_PROBLEM_ID")
    planned = []
    for sequence, (episode, pid, m, budget) in enumerate(ORDER, 1):
        row = by_id.get(pid)
        if row is None or row["episode_id"] != f"EXPERIMENT1_{'BOOKSTORE' if episode in {'EP02', 'EP04'} else 'CORRIDOR'}_S0_C1_{'87003' if episode == 'EP02' else '87004' if episode == 'EP03' else '87005' if episode == 'EP04' else '87006'}":
            raise SystemExit(f"COHORT_PLAN_BINDING_FAILED:{episode}:{pid}")
        if row["corrected_selection_status"] != "SELECTED" or int(row["candidate_count_M"]) != m:
            raise SystemExit(f"COHORT_PLAN_SELECTION_FAILED:{pid}")
        planned.append({
            "sequence": sequence, "episode": episode, "problem_id": pid,
            "candidate_count_M": m, "legal_action_budget": budget,
            "problem_source": row["raw_c1_record"],
            "candidate_batch_id": row["candidate_batch_id"],
            "capture_sequence": int(row["capture_sequence"]),
            "c2_source_map_association": "NOT_VERIFIED",
            "historical_requery": False,
        })
    total = sum(item["legal_action_budget"] for item in planned)
    if total != 195:
        raise SystemExit(f"ACTION_BUDGET_INVALID:{total}")
    result = {
        "schema": "tag_ch2_experiment1_batch_c2c3_reference_plan_v1",
        "status": "FROZEN_BEFORE_ACTION",
        "algorithm_source_revision": subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
        "explorer_source_revision": "11bf6c2a542d05c924d1902e1e72588f9932ece2",
        "selection_source": str(args.cohort_index),
        "historical_m3_m6_requery": "FORBIDDEN",
        "formal_action_budget": total,
        "planned_problem_count": len(planned),
        "ordered_problems": planned,
        "planner_queries_are_c2c3_reference_only": True,
        "formal_reference_matrix": False,
        "l3_granted": False,
    }
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
