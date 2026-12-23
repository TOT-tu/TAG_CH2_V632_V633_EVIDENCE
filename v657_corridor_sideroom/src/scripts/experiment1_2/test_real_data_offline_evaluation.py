#!/usr/bin/env python3
"""Independent checks for the generated real-data offline evaluation."""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: test_real_data_offline_evaluation.py OUTPUT_DIR")
    out = Path(sys.argv[1])
    dataset = json.loads((out / "TAG_CH2_EXPERIMENT1_2_REAL_DATASET_V1.json").read_text())
    relations = list(csv.DictReader((out / "TAG_CH2_EXPERIMENT1_2_REFERENCE_RELATIONS.csv").open()))
    runs = list(csv.DictReader((out / "TAG_CH2_EXPERIMENT2_STRATEGY_RUNS.csv").open()))
    assert dataset["status"] == "REAL_DATASET_PREPARATION_PASS"
    assert len(dataset["problems"]) == 10 and len(relations) == 240
    assert Counter(r["reference_status"] for r in relations) == Counter({"SUCCESS": 220, "NO_VALID_PATH": 20})
    for p in dataset["problems"]:
        m = int(p["candidate_count_M"])
        subset = [r for r in relations if r["problem_id"] == p["problem_id"]]
        assert len(subset) == m * m
        assert len({(int(r["source_node_id"]), int(r["target_node_id"])) for r in subset}) == m * m
        for r in subset:
            if r["reference_status"] == "NO_VALID_PATH":
                assert r["reference_cost"] == "" and r["reference_path_length"] == ""
            else:
                assert float(r["reference_cost"]) >= 0.0 and float(r["reference_path_length"]) >= 0.0
    assert len(runs) == 800
    for r in runs:
        assert int(r["queries_used"]) <= int(r["query_budget"])
        assert int(r["no_valid_path_queries"]) <= int(r["queries_used"])
        assert r["risk_input_policy"] == "ORIGINAL_FROZEN_INPUT"
        assert r["decision_quality_verified"] == "False"
    assert json.loads((out / "TAG_CH2_EXPERIMENT1_2_LEAKAGE_AUDIT_REPORT.json").read_text())["status"] == "PASS"
    assert json.loads((out / "TAG_CH2_EXPERIMENT1_2_EVALUATION_RESULT.json").read_text())["status"].endswith("PENDING_GPT_REVIEW")
    assert list((out / "figures").glob("*.png"))
    print("EXPERIMENT1_2_REAL_DATA_PYTHON_CHECKS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
