#!/usr/bin/env python3
"""Atomically publish the C3-3-B formal Batch candidate dataset."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "c3"))

from c3_formal_matrix_model import (
    FormalMatrixError, build_formal_model, build_formal_provenance,
    format_csv_value, serialize_edge_csv, serialize_matrix_csv,
)
from reference_data import sha_bytes
from build_reference_dataset import fsync_directory, rename_noreplace
from validate_c3_formal_candidate import validate, CandidateError


def write_text(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write(text); stream.flush(); os.fsync(stream.fileno())


def write_json(path: Path, value: dict) -> None:
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True,
                                allow_nan=False) + "\n")


def source_sha(repo: Path) -> str:
    result = subprocess.run(["git", "-c", f"safe.directory={repo}", "-C", str(repo), "rev-parse", "HEAD"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"BUILDER_SOURCE_IDENTITY_UNAVAILABLE: {result.stderr.strip()}")
    return result.stdout.strip()


def publish(args) -> dict:
    builder_sha = source_sha(args.algorithm_repo)
    model = build_formal_model(args.problem, args.context, args.evidence_root, args.batch_id,
                               args.algorithm_repo, args.probe, builder_sha)
    target = args.output.resolve()
    expected_name = f"reference_dataset_{model['matrix_id']}"
    if target.name != expected_name:
        raise FormalMatrixError("OUTPUT_IDENTITY_MISMATCH", f"expected directory name {expected_name}")
    parent = target.parent; parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".formal_candidate_", dir=parent))
    try:
        edge_text = serialize_edge_csv(model["edges"])
        value_text = serialize_matrix_csv(model["matrix_values"])
        status_text = serialize_matrix_csv(model["matrix_statuses"])
        provenance = build_formal_provenance(model, args.evidence_root, args.context, builder_sha)
        files = {
            "edge_reference_costs.csv": edge_text,
            "reference_matrix.csv": value_text,
            "reference_status_matrix.csv": status_text,
            "provenance.json": json.dumps(provenance, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        }
        for name, text in files.items(): write_text(stage / name, text)
        manifest = {
            "schema_version": 1, "dataset_status": "FORMAL_C3_BATCH_PENDING_L3",
            "problem_id": model["problem_id"], "reference_context_id": model["reference_context_id"],
            "batch_id": model["batch_id"], "execution_source_sha": model["verified"]["execution_source_sha"],
            "builder_source_sha": builder_sha, "node_count": model["node_count"],
            "legal_relation_count": model["legal_relation_count"], "reference_matrix_id": model["matrix_id"],
            "identity_payload": model["identity"],
            "file_sha256": {name: sha_bytes((stage / name).read_bytes()) for name in files},
            "relation_accounting_complete": True, "query_coverage_complete": True,
            "all_reference_costs_valid": True, "l3_qualification": "NOT_GRANTED_PENDING_C3_3_C",
        }
        write_json(stage / "reference_manifest.json", manifest)
        report = {
            "task_id": "TAG_CH2-C3-3-B", "dataset_status": manifest["dataset_status"],
            "reference_matrix_id": model["matrix_id"], "structure_status": "PASS",
            "builder_source_recomputation_status": "PASS", "source_evidence_type": "REAL_ROS_VERIFIED",
            "relation_accounting_complete": True, "query_coverage_complete": True,
            "all_reference_costs_valid": True, "l3_qualification": "NOT_GRANTED_PENDING_C3_3_C",
            "formal_candidate_published": True, "batch_id": args.batch_id,
            "execution_source_sha": model["verified"]["execution_source_sha"], "builder_source_sha": builder_sha,
        }
        write_json(stage / "validation_report.json", report)
        try:
            validate(stage)
        except Exception as error:
            raise FormalMatrixError("PRE_PUBLISH_STRUCTURE_INVALID", str(error)) from error
        for path in stage.iterdir():
            with path.open("rb") as stream: os.fsync(stream.fileno())
        fsync_directory(stage)
        rename_noreplace(stage, target)
        fsync_directory(parent)
        try:
            validate(target)
        except Exception as error:
            raise FormalMatrixError("POST_PUBLISH_STRUCTURE_INVALID", str(error)) from error
        return report
    finally:
        if stage.exists():
            for path in stage.iterdir(): path.unlink()
            stage.rmdir()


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
        report = publish(args); print(json.dumps(report, sort_keys=True)); return 0
    except (FormalMatrixError, RuntimeError, ValueError, OSError) as error:
        print(json.dumps({"status": "FAIL", "error": str(error)}, sort_keys=True)); return 1


if __name__ == "__main__": raise SystemExit(main())
