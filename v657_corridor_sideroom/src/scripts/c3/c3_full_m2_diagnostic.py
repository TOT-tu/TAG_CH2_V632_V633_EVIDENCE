#!/usr/bin/env python3
"""Read-only diagnostic summary for one C3 M² batch."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import batch_attempt_contract as contract


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def submission_classification(*, started: bool, ledger_submitted: bool,
                              audit_present: bool, audit_submitted: bool) -> str:
    if not started: return "NOT_STARTED"
    if ledger_submitted and audit_submitted: return "CONFIRMED_SUBMITTED"
    if ledger_submitted or not audit_present: return "UNKNOWN"
    return "CONFIRMED_NOT_SUBMITTED"


def build_full_m2_diagnostic(batch_dir: Path, source_sha: str,
                             query_wall_time_s: float | None,
                             require_real: bool,
                             runner_invocation_count: int | None = None) -> dict[str, Any]:
    batch_dir = Path(batch_dir).resolve()
    plan = contract.strict_json(batch_dir / "batch_manifest.json")
    validation = contract.validate_batch(batch_dir)
    events = contract._load_events(batch_dir)
    state = contract.replay_events(plan, events)
    by_relation: dict[str, tuple[Path, dict]] = {}
    for manifest_path in (batch_dir / "attempts").glob("*/attempt_manifest.json"):
        manifest = contract.strict_json(manifest_path)
        relation_identity = manifest["relation_identity"]
        if relation_identity in by_relation:
            raise RuntimeError("DUPLICATE_RELATION_ATTEMPT")
        by_relation[relation_identity] = (manifest_path.parent, manifest)

    relation_results = []
    action_submission_count = successful = no_path = timeout = 0
    attempt_started_count = pre_submission_blocked_count = 0
    submission_unknown_count = 0
    for relation in sorted(plan["ordered_relations"],
                           key=lambda item: (item["source_node_id"], item["target_node_id"])):
        relation_identity = relation["relation_identity"]
        attempt_record = by_relation.get(relation_identity)
        expected = contract.attempt_identity(
            plan, relation["relation_index"], relation["planned_sequence"],
            1, relation["planned_sequence"] + 1)
        if attempt_record is None:
            work = batch_dir / "work" / expected["attempt_id"]
            request_path = work / "controlled_request.json"
            audit_path = work / "controlled_query_audit.json"
            qualification_path = work / "pre_query_qualification.json"
            probe_log_path = work / "probe.log"
            audit = contract.strict_json(audit_path) if audit_path.is_file() else None
            liveness_before = (contract.strict_json(work / "probe_liveness_before.json")
                               if (work / "probe_liveness_before.json").is_file() else None)
            liveness_after = (contract.strict_json(work / "probe_liveness_after.json")
                              if (work / "probe_liveness_after.json").is_file() else None)
            action = audit.get("action", {}) if audit else {}
            submitted = bool(audit and expected["attempt_id"] in state["submission_observed"] and
                             audit.get("submission_count") == 1 and
                             action.get("submission") == "SUBMITTED")
            status = action.get("effective_query_status", "NOT_QUERIED")
            action_submission_count += int(submitted)
            relation_state = state["by_relation"][relation_identity]
            started = relation_state != "NOT_QUERIED"
            attempt_started_count += int(started)
            ledger_submitted = expected["attempt_id"] in state["submission_observed"]
            if started and ledger_submitted and not submitted:
                submission_unknown_count += 1
            if started and audit and not submitted:
                pre_submission_blocked_count += 1
            if started and not audit:
                submission_unknown_count += 1
            relation_results.append({
                **{field: relation[field] for field in (
                    "relation_index", "source_node_id", "target_node_id", "relation_identity")},
                "relation_state": relation_state,
                "submission_status": submission_classification(
                    started=started, ledger_submitted=ledger_submitted,
                    audit_present=audit is not None, audit_submitted=submitted),
                "attempt_id": expected["attempt_id"] if audit else None,
                "query_id": expected["query_id"] if audit else None,
                "real_action_submitted": submitted,
                "action_terminal_confirmed": action.get("action_terminal_confirmed", False),
                "effective_query_status": status,
                "query_validity": action.get("query_validity", "NOT_QUERIED"),
                "path_point_count": action.get("path_point_count", 0),
                "reference_cost": None, "attempt_evidence_type": None,
                "execution_proof_status": None,
                "request_sha256": sha256(request_path) if request_path.is_file() else None,
                "audit_sha256": sha256(audit_path) if audit else None,
                "execution_proof_sha256": None,
                "pre_query_qualification_sha256": (
                    sha256(qualification_path) if qualification_path.is_file() else None),
                "probe_log_sha256": sha256(probe_log_path) if probe_log_path.is_file() else None,
                "h0_restore_status": ("PASS" if audit and
                    audit.get("restore", {}).get("first_equal_h0") is True and
                    audit.get("restore", {}).get("second_equal_h0") is True else
                    ("FAIL" if audit else "NOT_QUERIED")),
                "liveness_before": liveness_before,
                "liveness_after": liveness_after,
            })
            continue
        attempt_dir, manifest = attempt_record
        request_path = attempt_dir / "controlled_request.json"
        audit_path = attempt_dir / "controlled_query_audit.json"
        audit = contract.strict_json(audit_path)
        if (sha256(request_path) != manifest["request_sha256"] or
                sha256(audit_path) != manifest["audit_sha256"]):
            raise RuntimeError("ATTEMPT_EVIDENCE_SHA_MISMATCH")
        proof_path = attempt_dir / "execution_proof.json"
        proof = contract.strict_json(proof_path) if proof_path.is_file() else None
        if require_real and (manifest["evidence_type"] != "REAL_ROS_VERIFIED" or
                             proof is None or
                             proof.get("execution_verification_status") !=
                             "CONTROLLED_EXECUTION_VERIFIED" or
                             proof.get("formal_qualification") != "SOURCE_BOUND"):
            raise RuntimeError("FULL_M2_REAL_PROOF_INVALID")
        work = batch_dir / "work" / manifest["attempt_id"]
        qualification_path = work / "pre_query_qualification.json"
        probe_log_path = work / "probe.log"
        liveness_before = (contract.strict_json(work / "probe_liveness_before.json")
                           if (work / "probe_liveness_before.json").is_file() else None)
        liveness_after = (contract.strict_json(work / "probe_liveness_after.json")
                          if (work / "probe_liveness_after.json").is_file() else None)
        if require_real and (not qualification_path.is_file() or not probe_log_path.is_file()):
            raise RuntimeError("FULL_M2_WORK_EVIDENCE_MISSING")
        action = audit["action"]
        submitted = (audit.get("submission_count") == 1 and
                     action.get("submission") == "SUBMITTED")
        action_submission_count += int(submitted)
        attempt_started_count += 1
        status = action["effective_query_status"]
        successful += int(status == "SUCCESS")
        no_path += int(status == "NO_VALID_PATH")
        timeout += int(status == "TIMEOUT")
        reference_cost = action.get("reference_cost") if status == "SUCCESS" else None
        relation_results.append({
            **{field: relation[field] for field in (
                "relation_index", "source_node_id", "target_node_id", "relation_identity")},
            "relation_state": state["by_relation"][relation_identity],
            "attempt_id": manifest["attempt_id"], "query_id": manifest["query_id"],
            "real_action_submitted": submitted,
            "submission_status": "CONFIRMED_SUBMITTED" if submitted else "CONFIRMED_NOT_SUBMITTED",
            "action_terminal_confirmed": action["action_terminal_confirmed"],
            "effective_query_status": status, "query_validity": action["query_validity"],
            "path_point_count": action.get("path_point_count", 0),
            "reference_cost": reference_cost,
            "attempt_evidence_type": manifest["evidence_type"],
            "execution_proof_status": (proof.get("execution_verification_status")
                                       if proof else None),
            "request_sha256": manifest["request_sha256"],
            "audit_sha256": manifest["audit_sha256"],
            "execution_proof_sha256": manifest.get("execution_proof_sha256"),
            "pre_query_qualification_sha256": (
                sha256(qualification_path) if qualification_path.is_file() else None),
            "probe_log_sha256": sha256(probe_log_path) if probe_log_path.is_file() else None,
            "h0_restore_status": ("PASS" if audit.get("restore", {}).get("first_equal_h0") is True
                                   and audit.get("restore", {}).get("second_equal_h0") is True
                                   else "FAIL"),
            "liveness_before": liveness_before,
            "liveness_after": liveness_after,
        })
    committed = validation["committed_attempt_count"]
    classes=[row["submission_status"] for row in relation_results]
    allowed={"NOT_STARTED","CONFIRMED_NOT_SUBMITTED","CONFIRMED_SUBMITTED","UNKNOWN"}
    if not set(classes)<=allowed: raise RuntimeError("SUBMISSION_CLASSIFICATION_INVALID")
    not_started_relation_count=classes.count("NOT_STARTED")
    attempt_started_count=len(classes)-not_started_relation_count
    action_submission_count=classes.count("CONFIRMED_SUBMITTED")
    submission_unknown_count=classes.count("UNKNOWN")
    pre_submission_blocked_count=classes.count("CONFIRMED_NOT_SUBMITTED")
    return {
        "schema": "tag_ch2_c3_2_2_c3_full_m2_diagnostic_v1",
        "diagnostic_only": True, "formal_reference_matrix": False, "l3_granted": False,
        "problem_id": plan["problem_id"], "reference_context_id": plan["reference_context_id"],
        "batch_id": plan["batch_id"], "source_sha_at_execution": source_sha,
        "node_count": plan["node_count"], "legal_relation_count": plan["legal_relation_count"],
        "planned_relation_count": plan["legal_relation_count"],
        "coordinator_run_count": 1,
        "runner_invocation_count": runner_invocation_count,
        "attempted_relation_count": attempt_started_count,
        "attempt_started_count": attempt_started_count,
        "committed_relation_count": committed,
        "successful_cost_count": successful, "valid_finite_reference_cost_count": successful,
        "no_valid_path_count": no_path, "timeout_count": timeout,
        "not_queried_count": list(state["by_relation"].values()).count("NOT_QUERIED"),
        "action_submission_count": action_submission_count,
        "confirmed_action_submission_count": action_submission_count,
        "submission_unknown_count": submission_unknown_count,
        "committed_attempt_count": committed,
        "pre_submission_blocked_count": pre_submission_blocked_count,
        "not_started_relation_count": not_started_relation_count,
        "query_wall_time_s": query_wall_time_s,
        "batch_stopped": state["stopped"], "batch_completed": validation["completed"],
        "recovery_required": validation["recovery_required"],
        "batch_validation_status": validation["status"],
        "relation_results": relation_results,
    }
