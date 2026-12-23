#!/usr/bin/env python3
"""Close the offline task gates from frozen structured outputs and actual test logs."""
from __future__ import annotations

import csv
import json
import re
import subprocess
from pathlib import Path

import experiment2_26problem_offline_evaluation as runner

OUT = runner.OUT
TASK = "TAG_CH2-EXPERIMENT1-CLOSEOUT-AND-EXPERIMENT2-26PROBLEM-OFFLINE-EVALUATION-V1"
REQUIREMENTS = (
    ("historical 800", "historical_comparator", "historical_comparator / compare_historical"),
    ("26 frozen inputs and identity", "identity_and_inputs", "identity_and_inputs"),
    ("unqueried reference isolation", "tag_ch2_offline_strategy_evaluator", "FixedReferenceDecisionOracle / query"),
    ("bounded query and no-path handling", "tag_ch2_offline_strategy_evaluator", "production query loop"),
    ("DP budget units", "tag_ch2_offline_strategy_evaluator", "production DP budget context"),
    ("M12/K8 execution", "tag_ch2_offline_strategy_evaluator", "production evaluator M12 input"),
    ("no fabricated finite cost", "FixedReferenceDecisionOracle", "NO_VALID_PATH query handling"),
    ("reference-infeasible denominator", "experiment2_26problem_summarize", "problem_units / aggregate"),
    ("tied reference target", "tag_ch2_offline_strategy_evaluator", "reference optimal-first set"),
    ("Random fixed-seed reproduction", "tag_ch2_offline_strategy_evaluator", "RANDOM policy"),
    ("Problem comparison classification", "experiment2_26problem_summarize", "comparisons / classify"),
    ("phase and matrix trace reconstruction", "experiment2_26problem_summarize", "reconstruct / production FIRST worker"),
    ("offline time semantics", "tag_ch2_offline_strategy_evaluator", "strategy / oracle timing fields"),
    ("Problem/Episode/Random units", "experiment2_26problem_summarize", "problem_units / aggregate"),
    ("frozen source SHA", "identity_and_inputs", "SOURCE_SHA256 ledger"),
    ("figure and summary recomputation", "experiment2_26problem_summarize", "plot / aggregate"),
)
ASSERTIONS = (
    "800 keys; scalar and ordered trace equality; zero mismatches; evaluator SHA",
    "26 Problem IDs; 910 references; 855 SUCCESS/55 NO_VALID_PATH; input SHA and K",
    "mutate an unqueried reference cost; ordered query/selection traces and chosen target identical",
    "all 2080 query counts bounded; unique edges; failed query consumes budget and keeps matrix cost",
    "all extra DP units <=32; baseline and measurement calls distinguished",
    "M12/K8 has 144 relations; 80 records; production compatibility status",
    "NO_VALID_PATH never emits finite returned cost and never alters working cost",
    "two infeasible Problems retained in 160 runs; all agreement denominators 24",
    "synthetic tied reference optimum [1,2]; ordinary decision accepted if in tie set",
    "fixed Random seed reproduces chosen target and ordered query trace",
    "all 130 classifications independently derived from raw production first targets and reference feasibility",
    "24 regression and 14 improvement traces reconstruct final first; ordered phase counts match",
    "offline replay time label and raw timing fields exist; no real Planner time claim",
    "26 Problem and 8 Episode units; Random 10 seeds per Problem",
    "all 186 source ledger SHA and all 26 generated input SHA match",
    "six PNG/SVG pairs; all 35 budget rows agreement, query and DP means recalculated from raw runs",
)


def read(name):
    return json.loads((OUT / name).read_text())


def write(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def main():
    log = (OUT / "TEST_RUN.log").read_text()
    prior_log = (OUT / "PRIOR_TEST_RUN.log").read_text()
    if "Ran 16 tests" not in log or not log.rstrip().endswith("OK"):
        raise ValueError("T1–T16 did not all pass")
    if "Ran 14 tests" not in prior_log or not prior_log.rstrip().endswith("OK"):
        raise ValueError("modified sensitivity worker prior regression not passed")
    observed = {}
    for match in re.finditer(r"^test_(T\d+)_(\w+) \(__main__\.Experiment2Tests\) \.\.\. ok$", log, re.M):
        observed[match.group(1)] = match.group(2)
    if set(observed) != {f"T{i}" for i in range(1, 17)}:
        raise ValueError("test log is incomplete")
    closeout = read("TAG_CH2_EXPERIMENT1_CLOSEOUT_RESULT.json")
    history = read("TAG_CH2_EXPERIMENT2_HISTORICAL_REGRESSION.json")
    m12 = read("TAG_CH2_EXPERIMENT2_M12_COMPATIBILITY.json")
    result = read("TAG_CH2_EXPERIMENT2_26P_EVALUATION_RESULT.json")
    expected = ("EXPERIMENT1_ANALYSIS_CLOSEOUT_COMPLETE_WITH_DECLARED_EVIDENCE_SCOPE",
                "EXPERIMENT2_HISTORICAL_REGRESSION_PASS", "EXPERIMENT2_M12_COMPATIBILITY_PASS",
                "EXPERIMENT2_26P_OFFLINE_EVALUATION_COMPLETE")
    if tuple(x["status"] for x in (closeout, history, m12, result)) != expected:
        raise ValueError("stage gate result mismatch")
    if (history["record_count"], history["mismatch_count"], m12["record_count"],
            result["raw_record_count"], result["problem_count"], result["regression_reconstruction_match_count"],
            result["improvement_reconstruction_match_count"]) != (800, 0, 80, 2080, 26, 24, 14):
        raise ValueError("stage count mismatch")
    with (OUT / "TAG_CH2_EXPERIMENT2_STRATEGY_RUNS.csv").open() as stream:
        if len(list(csv.DictReader(stream))) != 2080:
            raise ValueError("flat strategy result count mismatch")
    with (OUT / "TAG_CH2_EXPERIMENT2_QUERY_TRACES.jsonl").open() as stream:
        if sum(1 for _ in stream) != 2080:
            raise ValueError("trace result count mismatch")
    manifest = read("TAG_CH2_EXPERIMENT2_26P_INPUT_MANIFEST.json")
    if len(manifest) != 26:
        raise ValueError("manifest Problem count mismatch")
    for problem in manifest:
        raw_path = OUT / "raw_runs" / (problem["problem_id"] + ".jsonl")
        if not raw_path.exists():
            raise ValueError("raw result missing")
        with raw_path.open() as stream:
            if sum(1 for _ in stream) != 80:
                raise ValueError("raw Problem does not have 80 runs")
    matrix = []
    for i, (requirement, entry, location) in enumerate(REQUIREMENTS, 1):
        matrix.append({"requirement_id": f"T{i}", "requirement": requirement,
                       "production_entrypoint": entry, "implementation_location": location,
                       "test_command": "python3 scripts/experiment1_2/test_experiment2_26problem.py",
                       "actual_assertions": ASSERTIONS[i - 1] + f"; test_T{i}_{observed[f'T{i}']}",
                       "actual_observation": "ok; 16 tests executed with zero failures; counts in structured result JSON",
                       "evidence_scope": "SYNTHETIC_TEST on frozen offline replay; no live ROS/Planner verification",
                       "status": "PASS", "evidence_path": "TEST_RUN.log"})
    write("TAG_CH2_TASK_TEST_MATRIX.json", {"task": TASK, "test_count": 16, "tests": matrix,
                                           "stage_a_raw_evidence_audit": "PARTIAL_WITH_EXPLICIT_LIMITATIONS",
                                           "modified_worker_prior_regression": "14/14 PASS; PRIOR_TEST_RUN.log"})
    oracle = read("TAG_CH2_EXPERIMENT2_REFERENCE_ORACLE_AUDIT.json")
    oracle["unqueried_reference_mutation_test"] = "PASS_T3"
    oracle["unqueried_reference_mutation_evidence"] = "TEST_RUN.log; test_T3_unqueried_reference_leakage"
    write("TAG_CH2_EXPERIMENT2_REFERENCE_ORACLE_AUDIT.json", oracle)
    tracked = set(subprocess.run(["git", "ls-files", "--cached"], check=True, capture_output=True,
                                 text=True, cwd=runner.ROOT).stdout.splitlines())
    required_scripts = ("experiment1_evidence_audit.py", "experiment1_closeout.py",
                        "experiment2_26problem_offline_evaluation.py", "experiment2_26problem_summarize.py",
                        "experiment2_26problem_delivery.py", "test_experiment2_26problem.py",
                        "experiment1_sensitivity_worker.cpp")
    needed = {"scripts/experiment1_2/" + s for s in required_scripts}
    needed.update(str(p.relative_to(runner.ROOT)) for p in OUT.rglob("*") if p.is_file())
    # The output below is written by this function; it must be staged before the final audit.
    needed.add(str((OUT / "TAG_CH2_TASK_DELIVERY_RESULT.json").relative_to(runner.ROOT)))
    coverage = "PASS" if needed <= tracked else "PENDING_STAGING_AUDIT"
    write("TAG_CH2_TASK_DELIVERY_RESULT.json", {
        "task": TASK, "status": "COMPLETE_PENDING_GPT_REVIEW",
        "gate_a": expected[0], "gate_b": expected[1],
        "gate_c": "EXPERIMENT2_SECOND_BATCH_COMPATIBILITY_PASS",
        "gate_d": expected[3], "gate_e": "EXPERIMENT2_RESULTS_READY_FOR_GPT_REVIEW",
        "test_result": "16/16 PASS; prior regression 14/14 PASS",
        "stage_a_raw_evidence_audit": "PARTIAL_WITH_EXPLICIT_LIMITATIONS",
        "reference_source_map_association": "NOT_VERIFIED", "formal_l3": "NOT_GRANTED",
        "experiment3": "NOT_RUN", "gazebo_starts": 0, "explorer_starts": 0,
        "navigate_to_pose": 0, "compute_path_to_pose": 0,
        "new_c1": 0, "new_c2": 0, "new_c3": 0,
        "runtime_dependency_git_coverage": coverage,
        "acceptance_evidence_integrity": "PASS" if coverage == "PASS" else "PENDING_STAGING_AUDIT"})


if __name__ == "__main__":
    main()
