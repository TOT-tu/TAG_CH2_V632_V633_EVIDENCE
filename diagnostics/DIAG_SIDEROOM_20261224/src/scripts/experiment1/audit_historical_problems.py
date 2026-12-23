#!/usr/bin/env python3
"""Audit the fixed Problem hierarchy for Chapter 2 Experiment 1.

This is deliberately an offline audit.  It consumes the checked-in V1.1
inventories and reads only the external Problem manifests referenced by the
inventory.  It never invokes ROS, Gazebo, Nav2 or a planner action.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CAPTURE = ROOT / "TAG_CH2_DATASET_V1_1/inventory/capture_inventory.csv"
DEFAULT_RELATION = ROOT / "TAG_CH2_DATASET_V1_1/inventory/relation_inventory.csv"
DEFAULT_RISK = ROOT / "TAG_CH2_DATASET_V1_1/diagnostics/risk_coverage/risk_coverage_relation_details.csv"
DEFAULT_OUT = ROOT / "TAG_CH2_EXPERIMENT1_HISTORICAL_PROBLEM_AUDIT.csv"

FIELDS = [
    "episode_id", "attempt_id", "run_id", "problem_id", "problem_manifest_sha256",
    "capture_sequence",
    "scene_id", "scene_evidence", "problem_source", "source_path_exists",
    "source_manifest_exists", "M", "K", "effective_horizon", "legal_relation_count",
    "expected_relation_count",
    "diagnosed_relation_count", "valid_risk_relation_count", "truncated_risk_relation_count",
    "risk_complete_record", "reference_relation_count", "finite_reference_relation_count",
    "trusted_no_valid_path_count", "reference_matrix_complete", "source_verified_relation_count",
    "risk_verified_relation_count", "d1_eligible_relation_count", "c1_status", "source_status",
    "m_main_range_4_to_7",
    "k_target_8", "duplicate_problem_id_count", "episode_problem_count",
    "historical_role", "risk_qualification", "sensitivity_qualification", "sample_eligibility",
    "admission_status", "duplicate_group", "evidence_path", "exclusion_reason",
    "finite_reference_count", "no_valid_path_count", "reference_qualification",
    "risk_valid_count", "risk_truncated_count", "sensitivity_eligibility",
]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def count(rows: Iterable[dict[str, str]], field: str, value: str) -> int:
    return sum(row.get(field, "") == value for row in rows)


def truth(value: bool) -> str:
    return "true" if value else "false"


def audit(capture_path: Path = DEFAULT_CAPTURE, relation_path: Path = DEFAULT_RELATION,
          risk_path: Path = DEFAULT_RISK) -> list[dict[str, str]]:
    captures = read_csv(capture_path)
    relations = read_csv(relation_path)
    risks = read_csv(risk_path)
    if len(captures) != 21:
        raise ValueError(f"expected 21 capture rows, got {len(captures)}")
    ids = [row["problem_id"] for row in captures]
    if len(set(ids)) != 21:
        raise ValueError("capture inventory does not contain 21 unique Problem IDs")

    by_problem_rel: dict[str, list[dict[str, str]]] = defaultdict(list)
    by_problem_risk: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in relations:
        by_problem_rel[row["problem_id"]].append(row)
    for row in risks:
        by_problem_risk[row["problem_id"]].append(row)
    episode_counts = Counter(row["episode_id"] for row in captures)
    duplicate_counts = Counter(ids)

    output: list[dict[str, str]] = []
    for capture in captures:
        pid = capture["problem_id"]
        rel = by_problem_rel.get(pid, [])
        risk = by_problem_risk.get(pid, [])
        source = Path(capture["problem_source"])
        manifest = source / "problem_manifest.json"
        effective_horizon = "NOT_VERIFIED"
        capture_sequence = "NOT_VERIFIED"
        c1_status = "NOT_VERIFIED"
        if manifest.is_file():
            try:
                manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
                effective_horizon = str(manifest_data.get("effective_horizon", "NOT_VERIFIED"))
                capture_sequence = str(manifest_data.get("source_identity", {}).get(
                    "decision_id", "NOT_VERIFIED"))
                validation = source / "validation_report.json"
                if validation.is_file():
                    c1_status = str(json.loads(validation.read_text(encoding="utf-8")).get(
                        "status", "NOT_VERIFIED"))
            except (OSError, json.JSONDecodeError):
                effective_horizon = "UNREADABLE"
        m = int(capture["M"])
        k = int(capture["K"])
        expected = int(capture["expected_relation_count"])
        diagnosed = int(capture["diagnosed_relation_count"])
        valid = count(risk, "actual_cpp_feature_status", "VALID")
        truncated = count(risk, "actual_cpp_feature_status", "TRUNCATED")
        finite = count(rel, "reference_qualification", "RELATION_EVIDENCE_VALID")
        no_path = count(rel, "reference_qualification", "TRUSTED_NO_VALID_PATH")
        reference_complete = len(rel) == m * m and (finite + no_path == m * m)
        source_verified = count(rel, "source_verification_status", "PASS")
        risk_verified = sum(1 for row in rel if row.get("risk_verification_status") == "PASS")
        d1 = count(rel, "d1_eligibility", "PASS")
        risk_complete = capture["complete_risk_input"].lower() == "true" and valid == m * m
        # The scene assignment is historical provenance, not a newly inferred
        # map identity.  The V1.1 Problem source is a C4/Bookstore archive;
        # no Corridor Problem is present in this inventory.
        scene = "BOOKSTORE"
        scene_evidence = "HISTORICAL_C4_ARCHIVE;SOURCE_MAP_ASSOCIATION_NOT_VERIFIED"

        if not risk_complete:
            risk_qualification = "PARTIAL_RISK_INPUT"
        elif capture["complete_risk_input"].lower() == "true":
            risk_qualification = "DIAGNOSTIC_RISK_COMPLETE_SOURCE_MAP_NOT_VERIFIED"
        else:
            risk_qualification = "NOT_VERIFIED"

        if not reference_complete:
            sensitivity = "NOT_ELIGIBLE_REFERENCE_MATRIX_INCOMPLETE"
        elif m < 4 or k != 8:
            sensitivity = "HISTORICAL_METHOD_DIAGNOSTIC_OUTSIDE_FROZEN_MAIN_RANGE"
        elif source_verified != m * m or d1 != m * m:
            sensitivity = "NOT_ELIGIBLE_SOURCE_OR_D1_INCOMPLETE"
        else:
            sensitivity = "PRELIMINARY_ONLY_DATASET_ADMISSION_NOT_GRANTED"

        source_status = "PASS" if source_verified == m * m and rel else "NOT_VERIFIED"
        if not rel:
            reference_qualification = "NOT_AVAILABLE"
        elif reference_complete and source_verified == m * m:
            reference_qualification = "COMPLETE_MATRIX_STATE_VERIFIED"
        elif any(row.get("reference_qualification") == "NOT_VERIFIED" for row in rel):
            reference_qualification = "NOT_VERIFIED"
        else:
            reference_qualification = "PARTIAL"

        reasons = []
        if not source.is_dir() or not manifest.is_file():
            reasons.append("SOURCE_ARTIFACT_MISSING")
        if not reference_complete:
            reasons.append("REFERENCE_MATRIX_INCOMPLETE")
        if not risk_complete:
            reasons.append("RISK_MATRIX_INCOMPLETE")
        if not (4 <= m <= 7):
            reasons.append("M_OUTSIDE_4_TO_7")
        if k != 8:
            reasons.append("K_NOT_8")
        if source_verified != m * m:
            reasons.append("SOURCE_ASSOCIATION_NOT_COMPLETE")
        if d1 != m * m:
            reasons.append("D1_NOT_COMPLETE")
        output.append({
            "episode_id": capture["episode_id"], "attempt_id": capture["attempt_id"],
            "run_id": capture["run_id"], "problem_id": pid,
            "problem_manifest_sha256": capture["problem_manifest_sha256"],
            "capture_sequence": capture_sequence,
            "scene_id": scene, "scene_evidence": scene_evidence,
            "problem_source": capture["problem_source"],
            "source_path_exists": truth(source.is_dir()),
            "source_manifest_exists": truth(manifest.is_file()),
            "M": str(m), "K": str(k), "effective_horizon": effective_horizon,
            "legal_relation_count": str(m * m),
            "expected_relation_count": str(expected), "diagnosed_relation_count": str(diagnosed),
            "valid_risk_relation_count": str(valid),
            "truncated_risk_relation_count": str(truncated),
            "risk_complete_record": truth(risk_complete),
            "reference_relation_count": str(len(rel)),
            "finite_reference_relation_count": str(finite),
            "trusted_no_valid_path_count": str(no_path),
            "reference_matrix_complete": truth(reference_complete),
            "source_verified_relation_count": str(source_verified),
            "risk_verified_relation_count": str(risk_verified),
            "d1_eligible_relation_count": str(d1),
            "c1_status": c1_status, "source_status": source_status,
            "m_main_range_4_to_7": truth(4 <= m <= 7),
            "k_target_8": truth(k == 8),
            "duplicate_problem_id_count": str(duplicate_counts[pid] - 1),
            "episode_problem_count": str(episode_counts[capture["episode_id"]]),
            "historical_role": "HISTORICAL_PROBLEM_NOT_FORMAL_SAMPLE",
            "risk_qualification": risk_qualification,
            "sensitivity_qualification": sensitivity,
            "sample_eligibility": "NOT_ELIGIBLE_FORMAL_SAMPLE",
            "admission_status": "NOT_ADMITTED",
            "duplicate_group": capture["episode_id"],
            "evidence_path": capture["problem_source"],
            "exclusion_reason": ";".join(reasons),
            "finite_reference_count": str(finite),
            "no_valid_path_count": str(no_path),
            "reference_qualification": reference_qualification,
            "risk_valid_count": str(valid),
            "risk_truncated_count": str(truncated),
            "sensitivity_eligibility": sensitivity,
        })
    return output


def write_audit(rows: list[dict[str, str]], path: Path = DEFAULT_OUT) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", type=Path, default=DEFAULT_CAPTURE)
    parser.add_argument("--relation", type=Path, default=DEFAULT_RELATION)
    parser.add_argument("--risk", type=Path, default=DEFAULT_RISK)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    rows = audit(args.capture, args.relation, args.risk)
    write_audit(rows, args.output)
    print(json.dumps({
        "status": "PASS", "problem_count": len(rows),
        "episode_count": len({row["episode_id"] for row in rows}),
        "m_distribution": dict(Counter(row["M"] for row in rows)),
        "k_distribution": dict(Counter(row["K"] for row in rows)),
        "risk_valid": sum(int(row["valid_risk_relation_count"]) for row in rows),
        "risk_truncated": sum(int(row["truncated_risk_relation_count"]) for row in rows),
        "reference_relations": sum(int(row["reference_relation_count"]) for row in rows),
        "output": str(args.output),
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
