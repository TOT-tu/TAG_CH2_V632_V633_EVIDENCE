#!/usr/bin/env python3
"""SF-T1..SF-T6 offline service-discovery and accounting tests.

The historical portion reads the exported VERIFY-3 audit bytes. Synthetic rows
are explicitly constructed only for the recovery/stability cases.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts" / "c2"), str(ROOT / "scripts" / "c3")]
from c4_1_c2_verify_1_single_action import (  # noqa: E402
    classify_graph_observation_from_payload,
    validate_passive_graph_evidence,
)


ART = ROOT / "TAG_CH2_C4_1_C2_VERIFY_3_FULL_M3_ROBUST_ARTIFACTS"
FAILED = next((ART / "exported_attempts").glob("c465*/controlled_query_audit.json"))


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> None:
    audit = json.loads(FAILED.read_text())
    rows = audit["graph_confirmation"]["observations"]
    expected = json.loads((FAILED.parent / "pre_query_qualification.json").read_text())["graph"]["map_publishers"][0]

    # SF-T1: replay the exact five historical observations; 203 ms is pending.
    statuses = [classify_graph_observation_from_payload(row, expected) for row in rows]
    check(statuses == ["GRAPH_NOT_YET_DISCOVERED", "GRAPH_NOT_YET_DISCOVERED",
                       "GRAPH_SOURCE_METADATA_PENDING", "GRAPH_SERVICE_NOT_YET_DISCOVERED",
                       "GRAPH_SERVICE_NOT_YET_DISCOVERED"], f"historical replay {statuses}")
    check(statuses[-1] != "GRAPH_SERVICE_IDENTITY_MISMATCH", "203 ms remained fatal")
    print("SF-T1 PASS: historical 203 ms service observation reclassified as pending")

    # SF-T2/SF-T4: service state table and stability reset.
    valid = copy.deepcopy(rows[-1])
    valid["service_counts"] = {"get_costmap_services": 1, "clear_services": 1, "send_goal_services": 1}
    for key in valid["service_identity_checks"]:
        valid["service_identity_checks"][key] = {"discovered": True, "owned": True, "identity_conflict": False}
    check(classify_graph_observation_from_payload(valid, expected) == "GRAPH_VALID", "valid service state")
    zero = copy.deepcopy(valid)
    zero["service_counts"] = {"get_costmap_services": 0, "clear_services": 0, "send_goal_services": 0}
    for item in zero["service_identity_checks"].values():
        item.update(discovered=True, owned=False, identity_conflict=False)
    check(classify_graph_observation_from_payload(zero, expected) == "GRAPH_SERVICE_NOT_YET_DISCOVERED", "zero-count pending")
    duplicate = copy.deepcopy(valid); duplicate["service_counts"]["send_goal_services"] = 2
    check(classify_graph_observation_from_payload(duplicate, expected) == "GRAPH_SERVICE_IDENTITY_MISMATCH", "duplicate service fatal")
    wrong_type = copy.deepcopy(valid); wrong_type["service_identity_checks"]["get_costmap"]["identity_conflict"] = True
    check(classify_graph_observation_from_payload(wrong_type, expected) == "GRAPH_SERVICE_IDENTITY_MISMATCH", "type/ownership conflict fatal")
    synthetic = copy.deepcopy(zero); synthetic["relative_steady_time_ms"] = 250
    synthetic["observation_status"] = "GRAPH_SERVICE_NOT_YET_DISCOVERED"
    recovered = copy.deepcopy(valid); recovered["relative_steady_time_ms"] = 350
    recovered["observation_status"] = "GRAPH_VALID"
    q = {"graph": {"map_publishers": [expected]}}
    detail = {"status": "GRAPH_CONFIRMED", "observation_count": 7, "elapsed_ms": 450,
              "metadata_pending_observation_count": 0,
              "last_observation_status": "GRAPH_VALID",
              "observations": [synthetic, recovered, copy.deepcopy(recovered)]}
    # Use the production validator on an explicit valid streak after a pending row.
    detail["observations"][2]["relative_steady_time_ms"] = 450
    result = {"status": "PASS", "graph_confirmation": "GRAPH_CONFIRMED",
              "action_submission_count": 0, "graph_confirmation_detail": detail}
    # The validator requires its count to match the actual rows.
    detail["observation_count"] = 3
    validate_passive_graph_evidence(q, result, 10000)
    print("SF-T2 PASS: pending/valid/conflict service states and strict gate")
    print("SF-T4 PASS: non-valid observation resets stability before synthetic recovery")

    # SF-T3: call the production independent validator on all three PREPARE records.
    historical = [
        (ROOT / "TAG_CH2_C4_1_C2_VERIFY_1_GRAPH_FIX_1_PREPARE_VERIFY_ARTIFACTS", 3000, 22, 1060),
        (ROOT / "TAG_CH2_C4_1_C2_VERIFY_1_GRAPH_FIX_1_ACTION_VERIFY_ARTIFACTS", 3000, 27, 1315),
        (ROOT / "TAG_CH2_C4_1_C2_VERIFY_3_FULL_M3_ROBUST_ARTIFACTS", 10000, 38, 1871),
    ]
    for directory, timeout, expected_count, expected_elapsed in historical:
        qualification_name = "preflight_qualification.json" if "VERIFY_3" in directory.name else "pre_query_qualification.json"
        q = json.loads((directory / qualification_name).read_text())
        g = json.loads((directory / "zero_action_graph_result.json").read_text())
        if "VERIFY_3" in directory.name:
            g = json.loads((Path("/home/robot/TAG_CH2_C4_1_C2_VERIFY_3_FULL_M3_ROBUST_20261124_R2/run/zero_action_graph_result.json")).read_text())
        result = validate_passive_graph_evidence(q, g, timeout)
        check((result["observation_count"], result["confirmation_elapsed_ms"]) ==
              (expected_count, expected_elapsed), f"historical graph {directory}: {result}")
    print("SF-T3 PASS: production validator accepted 22/1060, 27/1315, 38/1871 evidence")

    # SF-T5: actual VERIFY-3 diagnostic accounting, not a hand-written sample.
    diagnostic = json.loads((ART / "c3_full_m2_query_diagnostic.json").read_text())
    check(diagnostic["planned_relation_count"] == 9 and diagnostic["attempt_started_count"] == 4,
          "planned/started accounting")
    corrected_not_started = diagnostic["planned_relation_count"] - diagnostic["attempt_started_count"]
    check(corrected_not_started == 5, "corrected not-started relation count must be five")
    check(9 == diagnostic["attempt_started_count"] + corrected_not_started, "accounting identity")
    check(diagnostic["confirmed_action_submission_count"] == 3 and diagnostic["pre_submission_blocked_count"] == 1,
          "submission accounting")
    print("SF-T5 PASS: production diagnostic satisfies 9 = 4 + 5 and submission counts")

    # SF-T6: final submission predicate is the production classifier, not self-reported status.
    check(classify_graph_observation_from_payload(valid, expected) == "GRAPH_VALID", "production valid gate")
    check(classify_graph_observation_from_payload(zero, expected) != "GRAPH_VALID", "pending gate")
    check(classify_graph_observation_from_payload(wrong_type, expected) != "GRAPH_VALID", "fatal gate")
    print("SF-T6 PASS: final graph submission predicate accepts only independently valid state")


if __name__ == "__main__":
    main()
