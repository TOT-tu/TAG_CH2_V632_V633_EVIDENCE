#!/usr/bin/env python3
"""Expand the frozen two-scene block order into a non-executable plan preview."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2.multistart_contract import make_plan_key, resolve_scene_start

BLOCKS = (
    ("B0", 1, ("P", "A", "D", "J", "O")),
    ("C0", 1, ("A", "D", "J", "O", "P")),
    ("B1", 1, ("D", "J", "O", "P", "A")),
    ("C1", 1, ("J", "O", "P", "A", "D")),
    ("B2", 1, ("O", "P", "A", "D", "J")),
    ("C2", 1, ("P", "D", "O", "A", "J")),
    ("B0", 2, ("O", "J", "D", "A", "P")),
    ("C0", 2, ("P", "O", "J", "D", "A")),
    ("B1", 2, ("A", "P", "O", "J", "D")),
    ("C1", 2, ("D", "A", "P", "O", "J")),
    ("B2", 2, ("J", "D", "A", "P", "O")),
    ("C2", 2, ("J", "A", "O", "D", "P")),
)
METHODS = {
    "P": ("full_plancost_dp", "FULL_PLANCOST_DP_V1", "FULL_PLANCOST_DP_V1"),
    "A": ("full_plancost_da", "FULL_PLANCOST_DA_V1", "FULL_PLANCOST_DA_V1"),
    "D": ("full_plancost_direction", "FULL_PLANCOST_DIRECTION_V1", "FULL_PLANCOST_DIRECTION_V1"),
    "J": ("full_plancost", "FULL_PLANCOST_DA_DIRECTION_V1", "FULL_PLANCOST_DA_DIRECTION_V1"),
    "O": ("original", "ORIGINAL_MRTSP", "original_mrtsp"),
}
SEED_POLICY = "Preview-only sequential seeds; the ledger specifies within-block equality and between-block distinction but no numeric seed values."


def build_preview(repo: Path, evidence_dir: Path, seed_start: int = 6901) -> list[dict[str, Any]]:
    if seed_start < 0 or seed_start + len(BLOCKS) - 1 > 2**32 - 1:
        raise ValueError("SEED_RANGE_INVALID")
    rows = []
    for block_index, (alias, repetition, sequence) in enumerate(BLOCKS):
        scene = "bookstore" if alias.startswith("B") else "corridor"
        selector = alias
        start = resolve_scene_start(repo, scene, selector)
        seed = seed_start + block_index
        block_id = f"{alias}-R{repetition}"
        if len(sequence) != 5 or set(sequence) != set(METHODS):
            raise ValueError("BLOCK_METHOD_SET_INVALID:" + block_id)
        for order, method in enumerate(sequence, start=1):
            cli, algorithm_id, strategy = METHODS[method]
            key = make_plan_key(start, algorithm_id, repetition, seed)
            rows.append({
                "plan_index": len(rows) + 1,
                "block_id": block_id,
                "scene_id": scene,
                "start_alias": alias,
                "start_name": start["start_name"],
                "start_pose_world": start["start_pose_world"],
                "start_pose_sha256": start["start_pose_sha256"],
                "world_sha256": start["world_sha256"],
                "start_config_sha256": start["start_config_sha256"],
                "roi_definition_sha256": start["roi_definition_sha256"],
                "repetition": repetition,
                "within_block_order": order,
                "method": method,
                "algorithm_cli": cli,
                "algorithm_id": algorithm_id,
                "strategy": strategy,
                "candidate_gain_exponent": 0.0,
                "endgame": "NOT_APPLICABLE" if method == "O" else "off",
                "seed": seed,
                "seed_policy": SEED_POLICY,
                "seed_applied_to_simulator": "NOT_VERIFIED",
                "plan_key": key,
                "evidence_path": str((evidence_dir / "plan_only" / block_id / method).resolve()),
                "execution_status": "PLAN_ONLY",
                "formal_run_id": None,
            })
    if len(rows) != 60 or len({row["plan_key"] for row in rows}) != 60:
        raise ValueError("PLAN_ROW_COUNT_OR_KEY_DUPLICATE")
    by_block: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_block.setdefault(row["block_id"], []).append(row)
    if len(by_block) != 12:
        raise ValueError("PLAN_BLOCK_COUNT_INVALID")
    for block_id, block_rows in by_block.items():
        if len(block_rows) != 5 or len({row["method"] for row in block_rows}) != 5:
            raise ValueError("PLAN_BLOCK_METHOD_DUPLICATE:" + block_id)
        if len({row["seed"] for row in block_rows}) != 1:
            raise ValueError("PLAN_BLOCK_SEED_MISMATCH:" + block_id)
    if len({block_rows[0]["seed"] for block_rows in by_block.values()}) != len(by_block):
        raise ValueError("PLAN_BLOCK_SEED_NOT_UNIQUE")
    return rows


def write_preview(rows: list[dict[str, Any]], jsonl_path: Path, csv_path: Path) -> None:
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    jsonl_path.write_text("".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n"
                                  for row in rows), encoding="utf-8")
    columns = list(rows[0])
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--seed-start", type=int, default=6901)
    parser.add_argument("--jsonl", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()
    rows = build_preview(args.repo, args.evidence_dir, args.seed_start)
    write_preview(rows, args.jsonl, args.csv)
    print(json.dumps({"rows": len(rows), "blocks": len(BLOCKS),
                      "unique_plan_keys": len({row["plan_key"] for row in rows}),
                      "execution_status": "PLAN_ONLY",
                      "seed_applied_to_simulator": "NOT_VERIFIED"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
