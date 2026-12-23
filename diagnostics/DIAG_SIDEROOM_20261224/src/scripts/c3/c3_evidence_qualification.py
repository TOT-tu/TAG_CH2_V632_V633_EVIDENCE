"""Shared qualification checks for one controlled C3 Action audit."""
from __future__ import annotations

import math


class EvidenceQualificationError(RuntimeError):
    def __init__(self, category: str, detail: str):
        super().__init__(f"{category}: {detail}")
        self.category = category


def submission_observed(audit: dict) -> bool:
    action = audit.get("action")
    return (type(audit.get("submission_count")) is int and audit["submission_count"] == 1 and
            isinstance(action, dict) and action.get("source") == "CONTROLLED_REFERENCE" and
            action.get("submission") == "SUBMITTED")


def validate_safety_evidence(audit: dict) -> None:
    def reject(category: str, detail: str) -> None:
        raise EvidenceQualificationError(category, detail)

    if audit.get("status") != "PASS":
        reject("AUDIT_STATUS_INVALID", repr(audit.get("status")))
    if audit.get("baseline_before_submit", {}).get("equal") is not True:
        reject("BASELINE_MISMATCH", "baseline_before_submit.equal is not true")
    post = audit.get("post_query_costmap")
    if not isinstance(post, dict):
        reject("POST_QUERY_EVIDENCE_INVALID", "missing Costmap evidence")
    classification = post.get("mutation_classification")
    if classification not in ("NO_CHANGE", "EXPECTED_NAVFN_START_CLEAR"):
        reject("POST_QUERY_MUTATION_UNSAFE", repr(classification))
    changed = post.get("changed_indices")
    count = post.get("changed_cell_count")
    if not isinstance(changed, list) or type(count) is not int or count != len(changed):
        reject("POST_QUERY_DIFF_INVALID", "changed cell count/index mismatch")
    if classification == "NO_CHANGE" and count != 0:
        reject("POST_QUERY_DIFF_INVALID", "NO_CHANGE has changed cells")
    if classification == "EXPECTED_NAVFN_START_CLEAR":
        if (count != 1 or changed[0] != post.get("navfn_start_linear_index") or
                type(post.get("baseline_start_cell_cost")) is not int or
                post["baseline_start_cell_cost"] == 0 or post.get("post_start_cell_cost") != 0):
            reject("NAVFN_START_CLEAR_INVALID", "single-cell evidence mismatch")
    restore = audit.get("restore")
    if (not isinstance(restore, dict) or restore.get("first_equal_h0") is not True or
            restore.get("second_equal_h0") is not True):
        reject("H0_RESTORE_FAILED", "two equal-H0 reads are required")
    action = audit.get("action", {})
    status = action.get("effective_query_status")
    if status not in ("SUCCESS", "NO_VALID_PATH", "TIMEOUT"):
        reject("UNSUPPORTED_EFFECTIVE_STATUS", repr(status))
    reference_cost = action.get("reference_cost")
    query_validity = action.get("query_validity")
    if status == "SUCCESS":
        if (not isinstance(reference_cost, (int, float)) or isinstance(reference_cost, bool) or
                not math.isfinite(float(reference_cost)) or float(reference_cost) < 0.0 or
                query_validity != "L2_QUERY_VALID"):
            reject("SUCCESS_EVIDENCE_INVALID", "finite cost and L2 validity required")
    elif query_validity != "L2_BASELINE_VERIFIED":
        reject("FAILED_RESULT_NOT_TRUSTED", repr(query_validity))
    elif reference_cost is not None:
        reject("FAILED_RESULT_HAS_REFERENCE_COST", repr(reference_cost))
