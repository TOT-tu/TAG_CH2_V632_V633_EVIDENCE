#!/usr/bin/env python3
"""Compute A/B relation risk without granting L3 or C4_RISK_READY status."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3"),
                str(ROOT / "scripts/c4")]
from c1_problem_reader import c1, plain, read_c1_problem
from reference_context import validate_context
from c4_2_risk_source_preflight import (inventory, map_binding, relation_bindings,
                                        validate_risk_configuration)
from c4_2_export_risk_features import (build_csv_rows, make_request, risk_configuration,
                                       run_worker, status_counts, verify_core, write_csv)
from c4_2_validate_risk_export import audit_request, process_policy, read_csv, run_audit


def require(value: bool, message: str) -> None:
    if not value:
        raise ValueError(message)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False,
                               allow_nan=False) + "\n", encoding="utf-8")


def run(args: argparse.Namespace) -> dict:
    require(not args.output.exists(), "OUTPUT_ALREADY_EXISTS")
    problem = read_c1_problem(args.problem)
    require(problem.problem_id == args.problem_id, "PROBLEM_ID_MISMATCH")
    context_report = validate_context(args.context, problem.directory, controlled=True)
    context_id = context_report["reference_context_id"]
    require(context_id == args.reference_context_id, "REFERENCE_CONTEXT_ID_MISMATCH")
    before = {str(p.resolve()): inventory(p) for p in (args.problem, args.context)}
    maps = plain(problem.loaded["maps"])
    controlled_occ = c1.strict_json(args.context / "controlled_occupancy_identity.json")
    controlled_cost = c1.strict_json(args.context / "controlled_costmap_identity.json")
    controlled_raw = (args.context / "controlled_costmap.bin").read_bytes()
    bindings = {
        "A": map_binding("ORIGINAL_FROZEN_INPUT", args.problem / "occupancy_grid.bin",
                         args.problem / "raw_costmap.bin", maps["occupancy"],
                         problem.occupancy, maps["cost"], problem.raw_costmap),
        "B": map_binding("CONTROLLED_INPUT_VARIANT", args.problem / "occupancy_grid.bin",
                         args.context / "controlled_costmap.bin", controlled_occ["source_metadata"],
                         problem.occupancy, controlled_cost["metadata"], controlled_raw),
    }
    require(bindings["B"]["occupancy_content_id"] == controlled_occ["content_id"] and
            bindings["B"]["costmap_content_id"] == controlled_cost["content_id"],
            "CONTROLLED_MAP_CONTENT_ID_MISMATCH")
    relations = relation_bindings(problem)
    config, config_id = risk_configuration(
        plain(problem.loaded["configuration"])["values"])
    validate_risk_configuration(config)
    implementation = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    core_identity = verify_core(ROOT, implementation)
    diagnostic_payload = {"problem_id": problem.problem_id,
                          "reference_context_id": context_id,
                          "relation_identities": [r["relation_identity"] for r in relations],
                          "risk_configuration_id": config_id}
    diagnostic_id = c1.sha(c1.encoded(c1.canonical(diagnostic_payload)))
    stage = Path(tempfile.mkdtemp(prefix=".relation_risk_", dir=args.output.parent.resolve()))
    try:
        policies = {}
        for label in ("A", "B"):
            binding = bindings[label]
            pf = {"problem_id": problem.problem_id, "reference_context_id": context_id,
                  "reference_matrix_id": "NOT_APPLICABLE_RELATION_DIAGNOSTIC",
                  "legal_relation_count": len(relations),
                  "risk_A": bindings["A"], "risk_B": bindings["B"]}
            request = stage / f"worker_{label}.request"
            make_request(request, binding, config, relations)
            computed, worker_stdout = run_worker(args.worker, request, binding, relations)
            rows = build_csv_rows(pf, binding, relations, computed, config, config_id,
                                  implementation)
            csv_path = stage / f"relation_risk_{label}.csv"
            write_csv(csv_path, rows)
            audited_rows, csv_numeric_maxima = read_csv(
                csv_path, pf, binding, relations, config, config_id, implementation)
            audit_path = stage / f"audit_{label}.request"
            audit_request(audit_path, binding, config, relations)
            audits = run_audit(args.reference_audit, audit_path, binding, relations)
            processed = process_policy(audited_rows, audits, label)
            require(processed["qualification"] in
                    ("C4_RISK_READY_A", "C4_RISK_READY_B", "C4_DIAGNOSTIC_ONLY"),
                    "AUDIT_QUALIFICATION_INVALID")
            policies[label] = {
                "policy": binding["policy"], "row_count": len(rows),
                "status_counts": status_counts(rows), "csv_sha256": sha(csv_path),
                "worker_stdout_sha256": hashlib.sha256(worker_stdout.encode()).hexdigest(),
                "csv_numeric_max_abs_error": csv_numeric_maxima,
                "audit_status": "PASS", "audit_details": processed["reference_details"],
                "source_binding": {k: binding[k] for k in
                    ("occupancy_content_id", "costmap_content_id", "occupancy_raw_sha256",
                     "costmap_raw_sha256")},
            }
            request.unlink(); audit_path.unlink()
        after = {str(p.resolve()): inventory(p) for p in (args.problem, args.context)}
        require(before == after, "SOURCE_CHANGED_DURING_DIAGNOSTIC")
        result = {
            "schema": "tag_ch2_relation_risk_diagnostic_v1",
            "status": "PASS", "qualification": "RELATION_RISK_DIAGNOSTIC_VERIFIED",
            "formal_l3_qualification": "NOT_GRANTED",
            "formal_risk_qualification": "NOT_GRANTED",
            "problem_id": problem.problem_id, "reference_context_id": context_id,
            "diagnostic_id": diagnostic_id, "candidate_count": len(problem.loaded["candidates"]["candidates"]),
            "legal_relation_count": len(relations), "risk_configuration_id": config_id,
            "algorithm_git_sha": implementation, "worker_sha256": sha(args.worker),
            "reference_audit_sha256": sha(args.reference_audit), "policies": policies,
            "risk_core_identity": core_identity,
            "source_unchanged": True, "real_ros_environment_starts": 0,
            "compute_path_submissions": 0, "navigate_to_pose_submissions": 0,
        }
        save(stage / "relation_risk_qualification.json", result)
        shutil.move(str(stage), str(args.output))
        return result
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def main() -> int:
    p = argparse.ArgumentParser()
    for name in ("problem", "context", "worker", "reference-audit", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--problem-id", required=True)
    p.add_argument("--reference-context-id", required=True)
    args = p.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    print(json.dumps(run(args), sort_keys=True)); return 0


if __name__ == "__main__":
    try: raise SystemExit(main())
    except Exception as error:
        print(json.dumps({"status": "FAIL", "error": str(error)}, sort_keys=True), file=sys.stderr)
        raise SystemExit(1)
