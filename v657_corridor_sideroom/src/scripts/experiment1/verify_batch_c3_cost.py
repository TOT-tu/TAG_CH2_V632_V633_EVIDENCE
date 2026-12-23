#!/usr/bin/env python3
"""Run the existing C3 formal batch-cost verifier for one saved batch."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3"), str(ROOT / "scripts/verification")]

from c3_formal_batch_cost import verify_formal_batch  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--algorithm-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    contexts = sorted((evidence / "run/environment/contexts").glob("reference_context_*"))
    batches = sorted((evidence / "run/batches").glob("batch_*"))
    if len(contexts) != 1 or len(batches) != 1:
        raise SystemExit("C3_SAVED_EVIDENCE_CONTEXT_OR_BATCH_COUNT_INVALID")
    result = verify_formal_batch(
        args.problem.resolve(), contexts[0], evidence,
        batches[0].name.removeprefix("batch_"), ROOT,
        args.probe.resolve(), args.algorithm_sha)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "status": result["status"],
        "problem_id": result["problem_id"],
        "batch_id": result["batch_id"],
        "legal_relation_count": result["legal_relation_count"],
        "independent_cost_status": result["independent_cost_status"],
        "l3_granted": result["l3_granted"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
