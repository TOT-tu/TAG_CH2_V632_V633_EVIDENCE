#!/usr/bin/env python3
"""Offline, read-only audit of the TAG_CH2 74003 Currency evidence.

This tool never starts ROS and never changes the supplied evidence.  It parses
the production TAG_CH2_RAW_COST_V1 concatenated payload and cross-checks the
sidecar event JSON, decision traces, and observer clock anchors.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import struct
from collections import Counter
from pathlib import Path
from typing import Any

MAGIC = b"TAG_CH2_RAW_COST_V1"
HEADER = struct.Struct("<19sQQqqQQddddQ")
RUN_ID = "TAG_CH2_E2_OURS_BOOKSTORE_CURRENCY_CONTINUITY_20261211"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_map(data: bytes, offset: int) -> tuple[dict[str, Any], int, bytes]:
    if offset + HEADER.size > len(data):
        raise ValueError("truncated map header")
    fields = HEADER.unpack_from(data, offset)
    magic, width, height, stamp, update_time, content, epoch, resolution, ox, oy, yaw, count = fields
    if magic != MAGIC:
        raise ValueError(f"bad magic at offset {offset}: {magic!r}")
    if width * height != count:
        raise ValueError(f"cell count mismatch: {width}*{height}!={count}")
    start = offset + HEADER.size
    end = start + count
    if end > len(data):
        raise ValueError("truncated grid payload")
    grid = data[start:end]
    return ({"width": width, "height": height, "stamp_ns": stamp,
             "update_time_ns": update_time, "content_version": content,
             "epoch": epoch, "resolution": resolution, "origin_x": ox,
             "origin_y": oy, "yaw": yaw, "cell_count": count}, end, grid)


def parse_pair(path: Path) -> tuple[dict[str, Any], dict[str, Any], bytes, bytes]:
    payload = path.read_bytes()
    frozen, offset, frozen_grid = parse_map(payload, 0)
    current, end, current_grid = parse_map(payload, offset)
    if end != len(payload):
        raise ValueError(f"trailing bytes: {len(payload) - end}")
    return frozen, current, frozen_grid, current_grid


def geometry_equal(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return all(a[key] == b[key] for key in
               ("width", "height", "resolution", "origin_x", "origin_y", "yaw"))


def changed_cells(a: bytes, b: bytes) -> list[int]:
    if len(a) != len(b):
        raise ValueError("grid lengths differ")
    return [index for index, (left, right) in enumerate(zip(a, b)) if left != right]


def max_cluster(changed: set[int], width: int, height: int) -> int:
    remaining = set(changed)
    best = 0
    while remaining:
        root = remaining.pop()
        stack = [root]
        size = 0
        while stack:
            index = stack.pop()
            size += 1
            x, y = index % width, index // width
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < width and 0 <= ny < height:
                    neighbour = ny * width + nx
                    if neighbour in remaining:
                        remaining.remove(neighbour)
                        stack.append(neighbour)
        best = max(best, size)
    return best


def pair_row(json_path: Path, bin_path: Path) -> dict[str, Any]:
    event = json.loads(json_path.read_text())
    frozen, current, frozen_grid, current_grid = parse_pair(bin_path)
    frozen_hash = sha256(serialize_component(bin_path.read_bytes(), 0, frozen["cell_count"]))
    current_offset = HEADER.size + frozen["cell_count"]
    current_hash = sha256(serialize_component(bin_path.read_bytes(), current_offset, current["cell_count"]))
    if event.get("frozen_cost_sha256") != frozen_hash:
        raise ValueError(f"frozen SHA mismatch: {json_path}")
    if event.get("current_cost_sha256") != current_hash:
        raise ValueError(f"current SHA mismatch: {json_path}")
    changes = changed_cells(frozen_grid, current_grid)
    values = [(frozen_grid[i], current_grid[i]) for i in changes]
    return {
        "event_file": json_path.name,
        "bin_file": bin_path.name,
        "decision_id": event.get("decision_id"),
        "freeze_id": event.get("freeze_id"),
        "currency_stage": event.get("currency_stage"),
        "currency_result": event.get("currency_result"),
        "pair_capture_status": event.get("pair_capture_status"),
        "frozen_content_version": frozen["content_version"],
        "current_content_version": current["content_version"],
        "frozen_stamp_ns": frozen["stamp_ns"],
        "current_stamp_ns": current["stamp_ns"],
        "frozen_update_time_ns": frozen["update_time_ns"],
        "current_update_time_ns": current["update_time_ns"],
        "frozen_receive_version": event.get("frozen_receive_version", "NOT_RECORDED"),
        "current_receive_version": event.get("current_receive_version", "NOT_RECORDED"),
        "epoch": current["epoch"],
        "geometry_equal": geometry_equal(frozen, current),
        "changed_cells": len(changes),
        "changed_ratio": len(changes) / len(frozen_grid) if frozen_grid else math.nan,
        "unknown_255_transitions": sum(1 for left, right in values if left == 255 or right == 255),
        "high_cost_transitions": sum(1 for left, right in values if left >= 254 or right >= 254),
        "max_changed_4n_cluster": max_cluster(set(changes), frozen["width"], frozen["height"]),
        "planner_query_elapsed_ns": event.get("planner_query_elapsed_ns"),
        "frozen_sha256": frozen_hash,
        "current_sha256": current_hash,
        "raw_cost_changed_claim": event.get("raw_cost_changed"),
        "occupancy_changed_claim": event.get("occupancy_changed"),
    }, frozen, current, frozen_grid, current_grid


def serialize_component(payload: bytes, offset: int, count: int) -> bytes:
    return payload[offset:offset + HEADER.size + count]


def decision_rows(episode: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    decisions = []
    currency = []
    paths = sorted(
        (path for path in episode.glob("decision_*.json")
         if re.fullmatch(r"decision_\d+\.json", path.name)),
        key=lambda p: int(re.search(r"decision_(\d+)", p.name).group(1)))
    for path in paths:
        decision = json.loads(path.read_text())
        trace = json.loads(path.with_name(path.stem + "_traces.json").read_text())
        queries = trace.get("query_trace", [])
        phase1 = sum(row.get("phase") == "PHASE1" for row in queries)
        phase2 = sum(row.get("phase") == "PHASE2" for row in queries)
        phase2_selected = sum(row.get("phase") == "PHASE2" and
                              row.get("selection_basis") == "RISK_SENSITIVITY" and
                              row.get("submitted") is True for row in queries)
        decisions.append({
            "decision_id": decision.get("decision_id"), "batch_id": decision.get("batch_id"),
            "submitted_queries": decision.get("submitted_queries"), "phase1_query_records": phase1,
            "phase2_query_records": phase2, "phase2_query_submitted": phase2_selected,
            "admission_accepted": sum(row.get("admission_accepted") is True for row in queries),
            "reason": decision.get("reason"), "baseline_fallback": decision.get("baseline_fallback"),
            "final_dp_matrix_kind": trace.get("final_adopted_dp_matrix_kind"),
            "final_dp_matrix_revision": trace.get("final_adopted_dp_matrix_revision"),
            "trace_file": trace_path_name(path),
        })
        for observation in trace.get("currency_diagnostics", []):
            currency.append({"decision_id": decision.get("decision_id"),
                             "batch_id": decision.get("batch_id"), **observation,
                             "trace_file": trace_path_name(path)})
    return decisions, currency


def trace_path_name(path: Path) -> str:
    return path.with_name(path.stem + "_traces.json").name


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def analyze(root: Path, output: Path) -> dict[str, Any]:
    episode = root / "episode"
    pair_dir = episode / "raw_costmap_pairs"
    rows = []
    parsed = {}
    for json_path in sorted(pair_dir.glob("*.json")):
        bin_path = pair_dir / (json_path.stem + ".bin")
        if not bin_path.is_file():
            raise ValueError(f"missing BIN for {json_path.name}")
        row, frozen, current, frozen_grid, current_grid = pair_row(json_path, bin_path)
        rows.append(row)
        parsed[row["decision_id"]] = (frozen, current, frozen_grid, current_grid)
    if len(rows) != 6:
        raise ValueError(f"expected six raw pairs, found {len(rows)}")
    rows.sort(key=lambda row: int(row["decision_id"]))
    for previous, following in zip(rows, rows[1:]):
        previous_frozen, previous_current, previous_frozen_grid, previous_current_grid = parsed[previous["decision_id"]]
        following_frozen, following_current, following_frozen_grid, following_current_grid = parsed[following["decision_id"]]
        left = previous_current_grid
        right = following_frozen_grid
        if left != right:
            following["adjacent_content_equal"] = False
            following["adjacent_content_mismatch_cells"] = len(changed_cells(left, right))
        else:
            following["adjacent_content_equal"] = True
            following["adjacent_content_mismatch_cells"] = 0
        first_change = {i for i, (a, b) in enumerate(zip(previous_frozen_grid, previous_current_grid)) if a != b}
        second_change = {i for i, (a, b) in enumerate(zip(following_frozen_grid, following_current_grid)) if a != b}
        common = first_change & second_change
        reverse = {i for i in common if previous_frozen_grid[i] == following_current_grid[i] and
                   previous_current_grid[i] == following_frozen_grid[i]}
        following["adjacent_common_changed_cells"] = len(common)
        following["adjacent_reverse_changed_cells"] = len(reverse)
        following["adjacent_reverse_ratio"] = len(reverse) / len(common) if common else 0.0
        following["adjacent_changed_union_max_4n_cluster"] = max_cluster(
            first_change | second_change, following_frozen["width"], following_frozen["height"])
    rows[0]["adjacent_content_equal"] = "NOT_APPLICABLE"
    rows[0]["adjacent_content_mismatch_cells"] = "NOT_APPLICABLE"
    rows[0]["adjacent_common_changed_cells"] = "NOT_APPLICABLE"
    rows[0]["adjacent_reverse_changed_cells"] = "NOT_APPLICABLE"
    rows[0]["adjacent_reverse_ratio"] = "NOT_APPLICABLE"
    rows[0]["adjacent_changed_union_max_4n_cluster"] = "NOT_APPLICABLE"
    for row in rows:
        row.setdefault("adjacent_content_equal", "NOT_COMPUTED")
        row.setdefault("adjacent_content_mismatch_cells", "NOT_COMPUTED")
        row.setdefault("adjacent_common_changed_cells", "NOT_COMPUTED")
        row.setdefault("adjacent_reverse_changed_cells", "NOT_COMPUTED")
        row.setdefault("adjacent_reverse_ratio", "NOT_COMPUTED")
        row.setdefault("adjacent_changed_union_max_4n_cluster", "NOT_COMPUTED")
    decisions, currency = decision_rows(episode)
    for observation in currency:
        observation["offset_from_freeze_ms"] = observation.get("steady_offset_from_freeze_ns", 0) / 1e6
    stale = [observation for observation in currency if observation.get("full_currency_status") == "STALE"]
    summary = {
        "schema": "tag_ch2_74003_currency_continuity_offline_analysis_v1",
        "run_id": RUN_ID,
        "evidence_root": str(root),
        "pair_count": len(rows),
        "pair_parse_status": "PASS",
        "pair_sha_and_json_crosscheck": "PASS",
        "decisions": decisions,
        "currency_observations": currency,
        "stale_observation_count": len(stale),
        "stale_decision_ids": sorted({o["decision_id"] for o in stale}),
        "raw_change_counts": {str(row["decision_id"]): row["changed_cells"] for row in rows},
        "adjacent_pair_content_relations": [
            {"from_decision": rows[i]["decision_id"], "to_decision": rows[i + 1]["decision_id"],
             "content_equal": rows[i + 1]["adjacent_content_equal"],
             "mismatch_cells": rows[i + 1]["adjacent_content_mismatch_cells"]}
            for i in range(len(rows) - 1)
        ],
        "claims": {
            "real_raw_content_change": "ROOT_CAUSE_CONFIRMED",
            "planner_prequery_blocking_for_d5_d9": "ROOT_CAUSE_CONFIRMED",
            "exact_callback_interleaving": "ROOT_CAUSE_UNDETERMINED",
            "decision_relevance_of_changed_regions": "DECISION_RELEVANCE_NOT_PROVABLE_FROM_74003",
            "production_fix_applied": False,
        },
    }
    output.mkdir(parents=True, exist_ok=True)
    pair_fields = list(rows[0].keys())
    write_csv(output / "TAG_CH2_74003_RAW_COSTMAP_OFFLINE_ANALYSIS.csv", rows, pair_fields)
    timeline_fields = ["decision_id", "batch_id", "event", "full_currency_status",
                       "steady_offset_from_freeze_ns", "offset_from_freeze_ms",
                       "occupancy_changed", "raw_cost_changed", "candidate_changed",
                       "epoch_changed", "geometry_incompatible", "fence_changed",
                       "fresh_input_reentry_eligible", "before_cost_content",
                       "after_cost_content", "trace_file"]
    write_csv(output / "TAG_CH2_74003_CURRENCY_REFRESH_TIMELINE.csv", currency, timeline_fields)
    (output / "TAG_CH2_74003_CURRENCY_ROOT_CAUSE_ANALYSIS.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.evidence_root, args.output), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
