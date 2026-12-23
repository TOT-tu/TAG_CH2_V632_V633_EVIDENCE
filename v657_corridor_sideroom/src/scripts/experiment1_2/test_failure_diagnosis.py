#!/usr/bin/env python3
"""Independent assertions for the Experiment 1/2 failure diagnosis."""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "TAG_CH2_EXPERIMENT1_2_REAL_DATA_EVALUATION_20261213"
CASES = {
    "93fff76b345fcfe933f1ecfad9fdb6fc3138f30be3ec94d212cf3bc2a4704d71",
    "68234a02d7beea9999157434de5eff71880f4a5a034eb7d1a8bd596323d51e6d",
    "481e85077e5ab86c1febc09500d059aa52d674db61aeab9f468effdfaa2255c9",
    "60f86ab6ccded832a84dfc1c51487e7aa9086bb93a2a59f6011d9012fc809897",
    "87894a7e3e51ba0d738509ea2b52bf96a06c0bb820d106b5d9a1d21be8b41579",
}


def rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    out = Path(sys.argv[1])
    dataset = json.loads((BASE / "TAG_CH2_EXPERIMENT1_2_REAL_DATASET_V1.json").read_text())
    relations = rows(BASE / "TAG_CH2_EXPERIMENT1_2_REFERENCE_RELATIONS.csv")
    risk = rows(BASE / "TAG_CH2_EXPERIMENT1_RISK_FEATURES.csv")
    corrected = json.loads((out / "TAG_CH2_EXPERIMENT1_RISK_CORRECTED_SUMMARY.json").read_text())
    assert len(dataset["problems"]) == 10 and len(relations) == 240
    assert Counter(x["reference_status"] for x in relations) == Counter({"SUCCESS": 220, "NO_VALID_PATH": 20})
    assert Counter(x["feature_status"] for x in risk) == Counter({"VALID": 222, "TRUNCATED": 18})
    assert corrected["risk_valid_success_count"] == 207
    assert corrected["risk_valid_no_valid_path_count"] == 15
    assert corrected["reference_no_valid_path_by_scene"] == {"bookstore": 14, "corridor": 6}
    assert corrected["risk_valid_no_valid_path_by_scene"] == {"bookstore": 9, "corridor": 6}

    length = rows(out / "TAG_CH2_EXPERIMENT1_LENGTH_COST_DEFINITION_AUDIT.csv")
    assert len(length) == 240
    assert all(abs(float(x["heuristic_vs_euclidean_difference"])) <= 1e-9 for x in length)
    assert sum(x["reference_status"] == "NO_VALID_PATH" for x in length) == 20

    trunc = rows(out / "TAG_CH2_EXPERIMENT1_RISK_TRUNCATION_DIAGNOSIS.csv")
    assert len(trunc) == 18
    assert all(x["diagnostic_reason"] == "CONTINUOUS_CORRIDOR_OUTSIDE_OCCUPANCY_MAP" for x in trunc)
    assert all(x["production_behavior"] == "TRUNCATED_REJECTED_NO_RISK_SCORE_NO_ZERO_FILL" for x in trunc)

    steps = rows(out / "TAG_CH2_EXPERIMENT2_BQ3_QUERY_STEP_DIAGNOSIS.csv")
    grouped = defaultdict(list)
    for x in steps:
        grouped[x["problem_id"]].append(x)
    assert set(grouped) == CASES and all(len(x) == 3 for x in grouped.values())
    for pid, group in grouped.items():
        assert [int(x["working_matrix_revision_before"]) for x in group] == [0, 1, 2]
        assert [int(x["working_matrix_revision_after"]) for x in group] == [1, 2, 3]
        assert Counter(x["phase"] for x in group) == Counter({"PHASE1": 2, "PHASE2": 1})
        assert all(x["state_reconstruction"] == "VERIFIED_PRODUCTION_DP_REPLAY" for x in group)
        assert all(x["admission_status"] in {"B3_CURRENT", "NO_RESULT", "ONLINE_ESTIMATE"} for x in group)

    phase1 = rows(out / "TAG_CH2_EXPERIMENT2_PHASE1_DECISION_CHANGE.csv")
    assert len(phase1) == 5
    assert sum(x["phase1_introduced_wrong_decision"] == "True" for x in phase1) == 2
    assert sum(x["phase2_corrected_phase1_wrong_decision"] == "True" for x in phase1) == 0
    assert sum(x["phase2_preserved_phase1_wrong_decision"] == "True" for x in phase1) == 2
    assert sum(x["phase2_introduced_new_wrong_decision"] == "True" for x in phase1) == 2

    comparison = rows(out / "TAG_CH2_EXPERIMENT2_ONE_STAGE_TWO_STAGE_COMPARISON.csv")
    assert len(comparison) == 20
    assert {x["strategy_id"] for x in comparison} == {"RISK_ONLY", "SENSITIVITY_ONLY", "ONE_STAGE_ADAPTIVE", "TWO_STAGE_OURS"}
    assert all(int(x["queries_used"]) <= 3 for x in comparison)
    all_problem = rows(out / "TAG_CH2_EXPERIMENT2_ALL_PROBLEM_COMPARISON.csv")
    assert len(all_problem) == 10
    assert sum(x["classification"] == "HEURISTIC_CORRECT_OURS_REGRESSION" for x in all_problem) == 4
    assert sum(x["classification"] == "OURS_CORRECTED_HEURISTIC" for x in all_problem) == 1

    sensitivity = rows(out / "TAG_CH2_EXPERIMENT2_SENSITIVITY_NUMERICAL_DIAGNOSIS.csv")
    assert sum(x["numerical_validation"] == "PASS" for x in sensitivity) == 10
    assert any(x["sensitivity_state"] == "NO_FINITE_CRITICAL" for x in sensitivity)
    assert sum(x["numerical_validation"] == "NOT_APPLICABLE_PHASE1_NOT_COMPUTED" for x in sensitivity) == 10

    result = json.loads((out / "TAG_CH2_EXPERIMENT1_2_FAILURE_DIAGNOSIS_RESULT.json").read_text())
    assert result["status"] == "EXPERIMENT1_2_FAILURE_DIAGNOSIS_COMPLETE_PENDING_GPT_REVIEW"
    assert result["runtime_queries"] == 0 and result["production_algorithm_modified"] is False
    assert all(v == "VERIFIED" for v in result["state_reconstruction_status"].values())
    classification = json.loads((out / "TAG_CH2_EXPERIMENT1_2_FAILURE_CLASSIFICATION.json").read_text())
    assert classification["software_implementation_errors"] == []
    assert classification["next_step"] == "S1_FULL_EXPLORATION_REQUIREMENTS_READY"
    test_matrix = json.loads((out / "TAG_CH2_EXPERIMENT1_2_FAILURE_DIAGNOSIS_TEST_MATRIX.json").read_text())
    assert [x["requirement_id"] for x in test_matrix["entries"]] == ["T1", "T2", "T3", "T4", "T5", "T6", "T7"]
    assert all(x["status"] == "PASS" for x in test_matrix["entries"])

    hashes = json.loads((out / "TAG_CH2_EXPERIMENT1_2_SOURCE_HASHES.json").read_text())
    for relative, expected in hashes.items():
        if relative == "external_c1_directed_relations_sha256":
            assert all(sha(Path(path)) == value for path, value in expected.items())
            continue
        if relative == "tag_ch2_delivery_skill":
            assert sha(Path(expected["realpath"])) == expected["sha256"]
            assert expected["runtime_activation"] == "UNVERIFIED"
            continue
        if relative in {"algorithm_head", "evaluator_binary_sha256", "runtime"}:
            continue
        assert sha(ROOT / relative) == expected, relative
    for name in ["risk_vs_path_bias.png", "individual_features_vs_path_bias.png", "risk_by_scene.png", "risk_by_reference_status.png"]:
        assert (out / "figures" / name).is_file()
    print("EXPERIMENT1_2_FAILURE_DIAGNOSIS_CHECKS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
