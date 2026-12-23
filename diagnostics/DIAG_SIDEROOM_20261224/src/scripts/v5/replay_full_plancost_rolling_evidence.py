#!/usr/bin/env python3
"""Read-only replay/audit of the V4 FULL_PLANCOST evidence used by V5.

This is an evidence replay, not a Planner replay: it never starts ROS, edits
the raw files, or reconstructs a path cost.  It verifies that the saved JSON
decision/trace chain is parseable and exposes the exact pre-submit failure
that motivated the V5 rolling-content entry point.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load(path: Path) -> Any:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def replay(root: Path, run_id: str) -> dict[str, Any]:
    decision_dir = root / "episode"
    decisions: list[dict[str, Any]] = []
    trace_count = 0
    parse_errors: list[str] = []
    for decision_path in sorted(decision_dir.glob("decision_[0-9]*.json")):
        if decision_path.name.endswith("_traces.json"):
            continue
        trace_path = decision_path.with_name(decision_path.stem + "_traces.json")
        try:
            decision = load(decision_path)
            trace = load(trace_path)
            trace_count += 1
        except (OSError, json.JSONDecodeError) as exc:
            parse_errors.append(f"{decision_path.name}: {exc}")
            continue
        query_trace = trace.get("query_trace", [])
        pre_submit = [
            item.get("stop_or_failure_reason", "") for item in query_trace
            if item.get("admission_kind") == "NO_RESULT" or not item.get("submitted", False)
        ]
        decisions.append({
            "decision_id": decision.get("decision_id"),
            "batch_id": decision.get("batch_id"),
            "submitted_queries": decision.get("submitted_queries"),
            "matrix_query_status": trace.get("matrix_query_status"),
            "expected_relation_count": trace.get("expected_relation_count"),
            "resolved_relation_count": trace.get("resolved_relation_count"),
            "selected_sequence": trace.get("selected_sequence", []),
            "selection_status": decision.get("status"),
            "reason": decision.get("reason"),
            "pre_submit_rejection_reasons": pre_submit,
            "admission_kinds": sorted({
                item.get("admission_kind") for item in query_trace
                if item.get("admission_kind")
            }),
        })

    closure_path = decision_dir / "decision_navigation_closure_summary.json"
    closure = load(closure_path) if closure_path.exists() else {}
    trigger_path = decision_dir / "runtime_stop_trigger.json"
    trigger = load(trigger_path) if trigger_path.exists() else {}
    result: dict[str, Any] = {
        "run_id": run_id,
        "raw_root": str(root),
        "raw_files_unchanged_sha256": {
            "closure": sha256(closure_path) if closure_path.exists() else None,
            "runtime_stop_trigger": sha256(trigger_path) if trigger_path.exists() else None,
        },
        "trace_count": trace_count,
        "parse_errors": parse_errors,
        "decisions": decisions,
        "episode_complete": closure.get("episode_completion", {}).get("episode_complete"),
        "stop_category": closure.get("episode_completion", {}).get("stop_category"),
        "stop_reason": trigger.get("explorer_stop_reason", trigger.get("reason")),
        "evidence_state": trigger.get("evidence_state"),
        "offline_replay_scope": "READ_ONLY_JSON_EVIDENCE; NO_LIVE_PLANNER_OR_ROS",
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-86204", type=Path, required=True)
    parser.add_argument("--run-86206", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = {
        "schema": "tag_ch2_v5_full_plancost_rolling_evidence_replay_v1",
        "replays": [
            replay(args.run_86204, "86204"),
            replay(args.run_86206, "86206"),
        ],
    }
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if any(item["parse_errors"] for item in output["replays"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
