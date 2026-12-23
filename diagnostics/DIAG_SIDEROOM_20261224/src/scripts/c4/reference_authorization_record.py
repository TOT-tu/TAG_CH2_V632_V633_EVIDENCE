#!/usr/bin/env python3
"""Create the ledger record from the already-frozen formal authorization."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path


def build_record(authorization_path: Path, budget: int, deadline_s: float) -> dict:
    path = Path(authorization_path).resolve()
    authorization = json.loads(path.read_text(encoding="utf-8"))
    required = ("task_id", "problem_id", "problem_manifest_sha256", "episode_id",
                "run_id", "batch_id", "max_action_submissions", "query_loop_deadline_s")
    if any(key not in authorization for key in required):
        raise RuntimeError("FROZEN_AUTHORIZATION_FIELD_MISSING")
    if (not isinstance(budget, int) or budget <= 0 or
            int(authorization["max_action_submissions"]) != budget):
        raise RuntimeError("FROZEN_AUTHORIZATION_BUDGET_MISMATCH")
    if (not math.isfinite(deadline_s) or deadline_s <= 0 or
            float(authorization["query_loop_deadline_s"]) != deadline_s):
        raise RuntimeError("FROZEN_AUTHORIZATION_DEADLINE_MISMATCH")
    return {
        "task_id": authorization["task_id"],
        "problem_id": authorization["problem_id"],
        "problem_manifest_sha256": authorization["problem_manifest_sha256"],
        "max_action_submissions": budget,
        "episode_id": authorization["episode_id"],
        "run_id": authorization["run_id"],
        "batch_id": authorization["batch_id"],
        "query_loop_deadline_s": deadline_s,
        "authorization_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--authorization", type=Path, required=True)
    parser.add_argument("--budget", type=int, required=True)
    parser.add_argument("--deadline-s", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        record = build_record(args.authorization, args.budget, args.deadline_s)
        args.output.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
        return 0
    except Exception as error:
        print(str(error), file=__import__("sys").stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
