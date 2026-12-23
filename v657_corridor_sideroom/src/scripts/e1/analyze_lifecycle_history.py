#!/usr/bin/env python3
"""Build a reproducible offline timeline from repeatability evidence."""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


STAMP = re.compile(r"\[(\d+\.\d+)\]")


def log_events(path: Path, run_id: str) -> list[dict]:
    events = []
    if not path.is_file():
        return events
    patterns = [
        ("lifecycle_manager_active", "Managed nodes are active"),
        ("planner_change_state_response_timeout", "/planner_server/change_state"),
        ("gazebo_drawable_error", "failed to create drawable"),
        ("rviz_exit_minus_11", "process has died"),
    ]
    for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
        for kind, needle in patterns:
            if needle not in line:
                continue
            match = STAMP.search(line)
            events.append({"run_id": run_id, "event": kind,
                           "source": str(path), "line": number,
                           "sim_or_wall_stamp": float(match.group(1)) if match else None,
                           "raw": line[:1000], "evidence_level": "ORIGINAL_LOG"})
    return events


def analyse_run(root: Path, run_id: str) -> dict:
    episode = root / "episode"
    rows = [json.loads(line) for line in (episode / "nav2_lifecycle_queries.jsonl").read_text().splitlines()]
    summary = json.loads((episode / "nav2_lifecycle_summary.json").read_text())
    by_node = defaultdict(list)
    for row in rows:
        by_node[row["node"]].append(row)
    node_stats = {}
    for node, values in by_node.items():
        durations = sorted(v["duration_ms"] for v in values)
        node_stats[node] = {
            "queries": len(values),
            "classifications": dict(Counter(v["classification"] for v in values)),
            "success_rate": sum(v["classification"] == "ACTIVE_CONFIRMED" for v in values) / len(values),
            "duration_ms": {"min": min(durations), "max": max(durations),
                            "median": durations[len(durations) // 2]},
            "first_query_elapsed_s": values[0]["elapsed_since_benchmark_start_s"],
            "last_query_elapsed_s": values[-1]["elapsed_since_benchmark_start_s"],
        }
    first = summary.get("first_all_active_monotonic_ns")
    started = summary.get("benchmark_started_monotonic_ns")
    return {
        "run_id": run_id,
        "benchmark_started_monotonic_ns": started,
        "first_all_active_monotonic_ns": first,
        "benchmark_to_first_all_active_s": ((first - started) / 1e9 if first and started else None),
        "node_stats": node_stats,
        "classification_counts": dict(Counter(row["classification"] for row in rows)),
        "events": log_events(episode / "benchmark.log", run_id),
        "evidence": {"lifecycle_queries": str(episode / "nav2_lifecycle_queries.jsonl"),
                     "summary": str(episode / "nav2_lifecycle_summary.json"),
                     "benchmark_log": str(episode / "benchmark.log")},
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    runs = []
    for child in sorted(args.evidence_root.iterdir()):
        episode = child / "episode"
        if not child.is_dir() or not (episode / "nav2_lifecycle_queries.jsonl").is_file():
            continue
        runs.append(analyse_run(child, child.name))
    payload = {"schema": "tag_ch2_lifecycle_historical_timeline_v1", "runs": runs}
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"runs": len(runs), "output": str(args.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
