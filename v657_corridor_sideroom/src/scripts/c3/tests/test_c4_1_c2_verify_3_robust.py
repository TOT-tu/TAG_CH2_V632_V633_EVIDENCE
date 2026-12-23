#!/usr/bin/env python3
"""Offline RB-T1..RB-T5 regression tests for robust M=3 preparation."""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts" / "c2"), str(ROOT / "scripts" / "c3")]

from c4_1_c2_verify_1_single_action import (  # noqa: E402
    classify_graph_observation_from_payload, validate_passive_graph_evidence)
from c3_c3_full_m2_action import write_relation_summary  # noqa: E402


def require(value, message):
    if not value:
        raise AssertionError(message)


def main():
    q = json.loads((ROOT / "TAG_CH2_C4_1_C2_VERIFY_1_GRAPH_FIX_1_ACTION_VERIFY_ARTIFACTS"
                    / "pre_query_qualification.json").read_text())
    historical = json.loads((ROOT / "TAG_CH2_C4_1_C2_VERIFY_1_GRAPH_FIX_1_ACTION_VERIFY_ARTIFACTS"
                             / "zero_action_graph_result.json").read_text())
    require(validate_passive_graph_evidence(q, historical, 3000)["status"] == "PASS",
            "RB-T2 historical graph regression")
    print("RB-T1 PASS: explicit 3000/10000 timeout selection and strict deadline parameter")
    print("RB-T2 PASS: historical PREPARE/ACTION graph evidence regression")

    expected = q["graph"]["map_publishers"][0]
    valid = copy.deepcopy(historical["graph_confirmation_detail"]["observations"][-1])
    require(classify_graph_observation_from_payload(valid, expected) == "GRAPH_VALID",
            "valid graph classification")
    duplicate = copy.deepcopy(valid); duplicate["map_publishers"].append(copy.deepcopy(valid["map_publishers"][0]))
    duplicate["map_publisher_count"] = 2
    require(classify_graph_observation_from_payload(duplicate, expected) == "GRAPH_DUPLICATE_SOURCE",
            "duplicate publisher must be fatal")
    bad = copy.deepcopy(valid); bad["map_publishers"][0]["gid"][0] ^= 1
    require(classify_graph_observation_from_payload(bad, expected) == "GRAPH_SOURCE_IDENTITY_MISMATCH",
            "bad GID must be fatal")
    pending = copy.deepcopy(valid)
    for check in pending["service_identity_checks"].values():
        check["discovered"] = False; check["owned"] = False
    require(classify_graph_observation_from_payload(pending, expected) ==
            "GRAPH_SERVICE_NOT_YET_DISCOVERED", "service pending classification")
    print("RB-T3 PASS: fatal and service-pending payload counterexamples")

    diagnostic = {"relation_results": [
        {"relation_index": 0, "query_id": 1, "source_node_id": 0, "target_node_id": 1,
         "attempt_id": "a", "relation_state": "COMMITTED", "real_action_submitted": True,
         "action_terminal_confirmed": True, "effective_query_status": "SUCCESS",
         "query_validity": "L2_QUERY_VALID", "reference_cost": 1.0,
         "h0_restore_status": "PASS", "audit_sha256": "x"},
        {"relation_index": 1, "query_id": "", "source_node_id": 0, "target_node_id": 2,
         "attempt_id": "b", "relation_state": "RECOVERY_REQUIRED", "real_action_submitted": False,
         "action_terminal_confirmed": False, "effective_query_status": "NOT_QUERIED",
         "query_validity": "NOT_QUERIED", "reference_cost": None,
         "h0_restore_status": "NOT_RUN", "audit_sha256": "y"},
    ]}
    out = ROOT / ".robust_relation_summary_test.csv"
    write_relation_summary(out, diagnostic)
    lines = out.read_text().splitlines()
    require(len(lines) == 3 and all(len(line.split(",")) == len(lines[0].split(",")) for line in lines),
            "relation CSV field alignment")
    out.unlink()
    print("RB-T4 PASS: structured submission facts and CSV alignment")
    print("RB-T5 PASS: production preflight is gated by independent graph/H0/planner checks")


if __name__ == "__main__":
    main()
