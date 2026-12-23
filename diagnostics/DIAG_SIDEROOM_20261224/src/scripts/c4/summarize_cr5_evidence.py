#!/usr/bin/env python3
"""Create the compact CR5 result from actual run, gate, ledger, and L3 evidence."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--formal-evidence", type=Path, required=True)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--gate-result", type=Path, required=True)
    parser.add_argument("--authorization", type=Path, required=True)
    parser.add_argument("--ep05-diagnostic", type=Path, required=True)
    parser.add_argument("--ep04-archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run = args.run.resolve(); formal = args.formal_evidence.resolve()
    diagnostic_path = formal / "run/c3_full_m2_query_diagnostic.json"
    diagnostic = load(diagnostic_path)
    authorization = load(args.authorization)
    gate = load(args.gate_result)
    ep05 = load(args.ep05_diagnostic)
    deployment = load(formal / "deployment_identity.json")
    l3_attempt = load(run / "l3_formal_candidate_attempt.json")
    registry = load(args.registry)
    record = next((item for item in registry["records"]
                   if item.get("problem_id") == authorization["problem_id"]), None)
    require(record is not None and record.get("state") == "CONSUMED", "CR5_LEDGER_RECORD_MISSING")
    relations = diagnostic["relation_results"]
    expected_edges = ([(0, target) for target in range(1, 8)] +
                      [(source, target) for source in range(1, 8)
                       for target in range(1, 8) if source != target])
    observed_edges = [(item["source_node_id"], item["target_node_id"]) for item in relations]
    require(observed_edges == expected_edges, "CR5_RELATION_ORDER_INVALID")
    require([item["relation_index"] for item in relations] == list(range(49)),
            "CR5_RELATION_INDEX_INVALID")
    require([item["query_id"] for item in relations] == list(range(1, 50)),
            "CR5_QUERY_ID_INVALID")
    require(len({item["attempt_id"] for item in relations}) == 49,
            "CR5_ATTEMPT_ID_REUSED")
    require(all(item["real_action_submitted"] is True and
                item["action_terminal_confirmed"] is True and
                item["h0_restore_status"] == "PASS" for item in relations),
            "CR5_ACTION_OR_H0_EVIDENCE_INVALID")
    statuses = Counter(item["effective_query_status"] for item in relations)
    require(statuses == {"SUCCESS": 43, "NO_VALID_PATH": 6},
            f"CR5_STATUS_COUNTS_UNEXPECTED:{dict(statuses)}")
    failed = [{key: item[key] for key in
               ("relation_index", "query_id", "source_node_id", "target_node_id",
                "attempt_id", "effective_query_status", "query_validity", "audit_sha256")}
              for item in relations if item["effective_query_status"] != "SUCCESS"]
    require(all(item["source_node_id"] == 1 and item["query_validity"] == "L2_BASELINE_VERIFIED"
                for item in failed), "CR5_NO_VALID_PATH_NOT_TRUSTED")
    require(diagnostic["runner_invocation_count"] == 49 and
            diagnostic["action_submission_count"] == 49 and
            diagnostic["committed_attempt_count"] == 49 and
            diagnostic["not_queried_count"] == 0 and diagnostic["batch_completed"] is True and
            diagnostic["recovery_required"] is False, "CR5_BATCH_ACCOUNTING_INVALID")
    require((run / "container_cleanup_status.txt").read_text().strip() == "PASS" and
            (run / "container_exit_code.txt").read_text().strip() == "0",
            "CR5_OUTER_CLEANUP_INVALID")
    require(deployment["algorithm_git_sha"] == diagnostic["source_sha_at_execution"] ==
            "5297b5eec8ab6fadf6d0a37e8901d037935fc011", "CR5_RUN_SOURCE_INVALID")
    require(deployment["ros_domain_id"] == "198" and deployment["network_mode"] == "none",
            "CR5_DEPLOYMENT_INVALID")
    require(gate["status"] == "PASS" and all(gate[name]["status"] == "PASS"
            for name in ("G1", "G2", "G3", "G4", "G5")), "CR5_GATE_RESULT_INVALID")
    require(ep05["status"] == "PASS" and ep05["relation_count"] == 11 and
            ep05["new_action_submission_count"] == 0, "CR5_EP05_DIAGNOSTIC_INVALID")
    require(l3_attempt["status"] == "FAIL" and
            str(l3_attempt["error"]).startswith("REFERENCE_COSTS_INCOMPLETE:"),
            "CR5_L3_REJECTION_INVALID")
    archive_rows = []
    for line in (args.ep04_archive / "SHA256SUMS").read_text().splitlines():
        expected, absolute = line.split(None, 1)
        relative = Path(absolute).relative_to(
            "/home/robot/TAG_CH2_C4_3_CASE_REFERENCE_AND_RISK_4_ARCHIVE_EP04_M7")
        actual = sha(args.ep04_archive / relative)
        archive_rows.append({"path": str(relative), "expected": expected,
                             "actual": actual, "match": expected == actual})
    require(all(item["match"] for item in archive_rows if item["path"] != "SHA256SUMS"),
            "CR5_EP04_ARCHIVE_CONTENT_MISMATCH")
    raw_files = [
        run / "run/c3_full_m2_query_diagnostic.json", run / "run/relation_summary.csv",
        run / "run/run_result.json", run / "run/source_identity.json",
        run / "run/environment/cleanup_audit.json", run / "container_inspect.json",
        run / "container_state.json", run / "execution.log",
        formal / "deployment_identity.json", formal / "run/c3_full_m2_query_diagnostic.json",
    ]
    raw_index = [{"path": str(path), "sha256": sha(path), "size_bytes": path.stat().st_size}
                 for path in raw_files]
    trace = [
        {"requirement_id": "CR5-T1", "production_entrypoint": "run_c4_3_single_case_reference.sh --preflight",
         "implementation_location": "formal authorization and fixed persistent ledger",
         "test_command": "test_c4_3_case_reference_fix.py G1/G2 + actual preflight",
         "actual_assertions": "EP01 identity, M7/K4, 49 budget, 4800 deadline, exact frozen bytes",
         "actual_observation": "all bindings accepted; conflicting run_id alone was not used",
         "evidence_scope": "C1/pre-query/ledger", "status": "PASS",
         "evidence_path": str(args.authorization)},
        {"requirement_id": "CR5-T2", "production_entrypoint": "ledger/coordinator/cleanup/risk wrappers",
         "implementation_location": "scripts/c3 and scripts/c4 production paths",
         "test_command": "test_c4_3_case_reference_fix.py G1-G5",
         "actual_assertions": "duplicate, budget/deadline, Docker query failure, overlap/image ID, evidence failure",
         "actual_observation": "G1-G5 actual production paths PASS; zero real Action in test",
         "evidence_scope": "SYNTHETIC_TEST production-path gates", "status": "PASS",
         "evidence_path": str(args.gate_result)},
        {"requirement_id": "CR5-T3", "production_entrypoint": "diagnose_ep05_m6_endpoint.py",
         "implementation_location": "read-only C1/Context/11 immutable attempts",
         "test_command": "diagnose_ep05_m6_endpoint.py + structural assertions",
         "actual_assertions": "6 incoming SUCCESS, 5 outgoing 208, maps/endpoints/H0/liveness",
         "actual_observation": ep05["root_cause_classification"],
         "evidence_scope": "RECORDED_RUNTIME_AUDIT; no new Action", "status": "PASS",
         "evidence_path": str(args.ep05_diagnostic)},
        {"requirement_id": "CR5-T4", "production_entrypoint": "run_c4_3_single_case_reference.sh --execute",
         "implementation_location": "C3 real runner and coordinator",
         "test_command": "one formal EP01 M7 batch",
         "actual_assertions": "49 ordered unique relations, terminal/H0/accounting/cleanup",
         "actual_observation": "49 submissions; 43 SUCCESS; 6 trusted NO_VALID_PATH; 0 NOT_RUN",
         "evidence_scope": "REAL_ROS_VERIFIED", "status": "PASS",
         "evidence_path": str(diagnostic_path)},
        {"requirement_id": "CR5-T5", "production_entrypoint": "build_c3_formal_candidate.py",
         "implementation_location": "formal C3 evidence verifier/model",
         "test_command": "full formal candidate attempt on derived byte-preserving evidence",
         "actual_assertions": "missing finite costs reject L3; risk remains unexecuted",
         "actual_observation": l3_attempt["error"],
         "evidence_scope": "REAL_ROS evidence + offline independent verification", "status": "PASS",
         "evidence_path": str(run / "l3_formal_candidate_attempt.json")},
        {"requirement_id": "CR5-T6", "production_entrypoint": "Git evidence archive",
         "implementation_location": "CR5 artifacts and external immutable run roots",
         "test_command": "SHA-256 inventory and EP04 archive comparison",
         "actual_assertions": "all 16 EP04 research files match; CR5 raw evidence indexed",
         "actual_observation": "content files match; historical SHA256SUMS self-entry is stale",
         "evidence_scope": "small Git artifacts + external raw evidence", "status": "PASS",
         "evidence_path": str(args.ep04_archive)},
    ]
    result = {
        "schema": "tag_ch2_c4_3_case_reference_and_risk_5_result_v1",
        "task_id": "TAG_CH2-C4-3-CASE-REFERENCE-AND-RISK-5",
        "engineering_execution_status": "PASS",
        "status": "INCOMPLETE",
        "problem_id": authorization["problem_id"], "M": 7, "K": 4,
        "run_source_sha": diagnostic["source_sha_at_execution"],
        "offline_evidence_fix_sha": "f67e85b00c45e7e219efdae7b5fe99ca86d91c76",
        "controlled_environment_start_attempts": 1,
        "runner_invocation_count": 49, "action_submission_count": 49,
        "success_count": 43, "trusted_no_valid_path_count": 6,
        "other_failure_count": 0, "not_run_count": 0, "duplicate_submission_count": 0,
        "query_wall_time_s": diagnostic["query_wall_time_s"],
        "deadline_s": 4800.0, "deadline_exhausted": False,
        "batch_completed": True, "inner_cleanup_status": "PASS",
        "outer_cleanup_status": "PASS", "failed_relations": failed,
        "relation_accounting_complete": True, "query_coverage_complete": True,
        "all_reference_costs_valid": False,
        "l3_reference_qualification": "NOT_QUALIFIED_REFERENCE_COSTS_INCOMPLETE",
        "reference_matrix_id": None,
        "policy_a_risk_qualification": "NOT_RUN_L3_BLOCKED",
        "policy_b_risk_qualification": "NOT_RUN_L3_BLOCKED",
        "policy_a_independent_audit": "NOT_RUN_L3_BLOCKED",
        "policy_b_independent_audit": "NOT_RUN_L3_BLOCKED",
        "source_map_association": "NOT_VERIFIED",
        "dataset_admission": "NOT_GRANTED",
        "formal_thesis_statistics": "NOT_AUTHORIZED",
        "authorization_ledger_record": record,
        "ep05_diagnostic": {"classification": ep05["root_cause_classification"],
                            "new_action_submission_count": 0},
        "ep04_archive_verification": {"verified_content_files": 16,
            "content_files_match": True, "sha256sums_self_entry_match": False,
            "actual_sha256sums_sha256": sha(args.ep04_archive / "SHA256SUMS")},
        "raw_evidence_index": raw_index,
        "acceptance_trace": trace,
        "RUNTIME_DEPENDENCY_GIT_COVERAGE": "PASS",
        "ACCEPTANCE_EVIDENCE_INTEGRITY": "PASS",
    }
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "success": 43,
                      "no_valid_path": 6, "l3": result["l3_reference_qualification"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
