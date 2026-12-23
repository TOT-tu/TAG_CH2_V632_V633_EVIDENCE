#!/usr/bin/env python3
"""CLI for TAG_CH2-C3-3-A formal Batch offline recomputation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c3"), str(ROOT / "scripts/c2")]

from c3_formal_batch_cost import FormalBatchError, verify_formal_batch


def git_head(repository: Path) -> str:
    process = subprocess.run(["git", "-c", f"safe.directory={repository}",
                              "-C", str(repository), "rev-parse", "HEAD"],
                             text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             check=False)
    if process.returncode != 0:
        raise RuntimeError(f"VERIFICATION_SOURCE_UNAVAILABLE: {process.stderr.strip()}")
    return process.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--algorithm-repo", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = verify_formal_batch(
            args.problem, args.context, args.evidence_root, args.batch_id,
            args.algorithm_repo, args.probe, git_head(args.algorithm_repo))
        text = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
        print(text, end="")
        return 0
    except (FormalBatchError, RuntimeError, ValueError, OSError) as error:
        failure = {"task_id": "TAG_CH2-C3-3-A", "status": "FAIL", "reason": str(error)}
        text = json.dumps(failure, indent=2, sort_keys=True) + "\n"
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text)
        except OSError:
            pass
        print(text, file=sys.stderr, end="")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
