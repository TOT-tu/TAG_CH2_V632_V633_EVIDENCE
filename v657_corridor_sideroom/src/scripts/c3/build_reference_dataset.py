#!/usr/bin/env python3
"""Build a C2_SAMPLE_DERIVED dataset after strict offline validation.

The default output is a test/diagnostic artifact.  Formal C3 publishing is
explicitly disabled unless --formal is supplied by a later C3-3 task.
"""
from __future__ import annotations

import argparse
import ctypes
import errno
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "c2")); sys.path.insert(0, str(ROOT / "verification"))
from c1_problem_reader import c1
from reference_data import (ValidationError, build_edges, build_provenance, load_inputs,
                            matrix_identity, matrix_rows, require_real_evidence,
                            write_edge_csv, write_csv, sha_bytes)
from validate_c3_reference import validate_dataset, validate_full, validate_validation_report


def write_json(path: Path, value) -> None:
    path.write_bytes(c1.encoded(value) + b"\n")
    with path.open("rb") as stream: os.fsync(stream.fileno())


def fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(descriptor)
    finally: os.close(descriptor)


def rename_noreplace(source: Path, target: Path) -> None:
    """Linux atomic publication with no overwrite and no exists/rename race."""
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = libc.renameat2
    renameat2.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    renameat2.restype = ctypes.c_int
    if renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1) != 0:  # RENAME_NOREPLACE
        code = ctypes.get_errno()
        if code == errno.EEXIST: raise ValidationError(f"output exists; refusing overwrite: {target}")
        raise OSError(code, os.strerror(code), str(target))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--formal", action="store_true", help="reserved for C3-3; rejected in C3-1")
    args = parser.parse_args()
    if args.formal:
        raise SystemExit("formal publishing is reserved for C3-3")
    try:
        inputs = load_inputs(args.problem, args.context, args.evidence)
        require_real_evidence(inputs)
        edges = build_edges(inputs)
        if not all(row["final_status"] == "SUCCESS" and row["l2_query_validity"] == "L2_QUERY_VALID" for row in edges):
            raise ValidationError("REFERENCE_DATA_INCOMPLETE: strict sample publication requires all valid costs")
        m = len(inputs["problem"].loaded["candidates"]["candidates"])
        matrix_id, identity = matrix_identity(edges, m, inputs["problem"].problem_id, inputs["summary"]["reference_context_id"])
        stage_parent = args.output.parent.resolve(); stage_parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".c2_sample_", dir=stage_parent))
        try:
            write_edge_csv(stage / "edge_reference_costs.csv", edges)
            values, statuses = matrix_rows(edges, m)
            write_csv(stage / "reference_matrix.csv", values)
            write_csv(stage / "reference_status_matrix.csv", statuses)
            write_json(stage / "provenance.json", build_provenance(inputs))
            files = ["edge_reference_costs.csv", "reference_matrix.csv", "reference_status_matrix.csv", "provenance.json"]
            manifest = {"schema_version": 1, "dataset_status": "C2_SAMPLE_DERIVED",
                        "problem_id": inputs["problem"].problem_id,
                        "reference_context_id": inputs["summary"]["reference_context_id"],
                        "node_count": m + 1, "legal_relation_count": m * m,
                        "reference_matrix_id": matrix_id, "identity_payload": identity,
                        "file_sha256": {name: sha_bytes((stage / name).read_bytes()) for name in files},
                        "relation_accounting_complete": len(edges) == m * m,
                        "query_coverage_complete": all(row["selected_attempt_id"] for row in edges),
                        "all_reference_costs_valid": all(row["final_status"] == "SUCCESS" for row in edges)}
            write_json(stage / "reference_manifest.json", manifest)
            validate_dataset(stage)
            validation = {**validate_full(stage, args.problem, args.context, args.evidence),
                          "dataset_status": "C2_SAMPLE_DERIVED",
                          "l3_qualification": "NOT_GRANTED_IN_C3_1"}
            write_json(stage / "validation_report.json", validation)
            validate_validation_report(stage)
            for name in (*files, "reference_manifest.json", "validation_report.json"):
                with (stage / name).open("rb") as stream: os.fsync(stream.fileno())
            fsync_directory(stage)
            target = args.output.resolve()
            rename_noreplace(stage, target)
            fsync_directory(stage_parent)
            validate_dataset(target)
            validate_full(target, args.problem, args.context, args.evidence)
            validate_validation_report(target)
            print(json.dumps(validation, sort_keys=True))
        finally:
            if stage.exists(): shutil.rmtree(stage)
        return 0
    except (ValidationError, ValueError, KeyError, OSError) as error:
        print(json.dumps({"status": "FAIL", "error": str(error)}, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
