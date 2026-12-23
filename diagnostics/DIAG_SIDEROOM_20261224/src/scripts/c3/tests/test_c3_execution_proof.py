#!/usr/bin/env python3
"""C3-2.2-C1 T8 execution-proof structure and negative tests."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "c3"), str(ROOT / "c2"), str(Path(__file__).parent)]

import batch_attempt_contract as contract
from c3_controlled_request_adapter import adapt_controlled_request, build_frozen_controlled_request
from c3_execution_proof import (build_prepared_execution_proof, validate_execution_proof,
                                RUNTIME_CHECK_FIELDS)
from c3_c1_test_support import derived_controlled_context


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def expect_reject(fn, label: str) -> None:
    try:
        fn()
    except (contract.ContractError, ValueError, KeyError):
        return
    raise RuntimeError(f"{label}: unexpectedly accepted")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_c1_proof_") as temporary:
        root = Path(temporary)
        probe = root / "tag_ch2_controlled_query_probe"
        probe.write_bytes(b"C3-C1 synthetic probe identity; never executed\n")
        context = derived_controlled_context(args.problem, args.context, root / "contexts", probe)
        plan = contract.create_batch_plan(
            args.problem, context, "123e4567-e89b-42d3-a456-426614175008")
        relation = plan["ordered_relations"][0]
        base = build_frozen_controlled_request(
            plan, relation["relation_index"], args.problem, context)
        request = adapt_controlled_request(
            plan, base, relation["relation_index"], args.problem, context)
        request_path = root / "controlled_request.json"
        request_path.write_bytes(contract.evidence_json_bytes(request))
        audit = {field: request[field] for field in
                 ("batch_id", "attempt_id", "relation_index", "relation_identity", "query_id",
                  "problem_id", "reference_context_id")}
        audit.update({"status": "PASS", "evidence_type": "SYNTHETIC_TEST"})
        audit_path = root / "controlled_query_audit.json"
        audit_path.write_bytes(contract.evidence_json_bytes(audit))
        checks = {field: True for field in RUNTIME_CHECK_FIELDS}
        proof = build_prepared_execution_proof(
            plan, request_path, audit_path, args.problem, context,
            probe, 0, checks)
        validate = lambda value: validate_execution_proof(
            value, plan, request_path.read_bytes(), audit_path.read_bytes(),
            args.problem, context, probe, checks)
        require(validate(proof) is proof and proof["execution_verification_status"] == "PREPARED_ONLY" and
                proof["formal_qualification"] == "NOT_VERIFIED" and
                proof["request_sha256"] == contract.sha_bytes(request_path.read_bytes()) and
                proof["audit_sha256"] == contract.sha_bytes(audit_path.read_bytes()),
                "T8 valid prepared proof failed")

        mutations = [
            ("request SHA", lambda value: value.__setitem__("request_sha256", "0" * 64)),
            ("audit SHA", lambda value: value.__setitem__("audit_sha256", "1" * 64)),
            ("Context ID", lambda value: value.__setitem__("reference_context_id", "2" * 64)),
            ("attempt ID", lambda value: value.__setitem__("attempt_id", "3" * 64)),
            ("probe SHA", lambda value: value.__setitem__("probe_binary_sha256", "4" * 64)),
            ("missing implementation", lambda value: value.pop("planner_implementation_identity")),
            ("real qualification", lambda value: value.__setitem__(
                "formal_qualification", "REAL_ROS_VERIFIED")),
            ("real execution status", lambda value: value.__setitem__(
                "execution_verification_status", "REAL_ROS_VERIFIED")),
        ]
        for label, mutate in mutations:
            changed = copy.deepcopy(proof)
            mutate(changed)
            expect_reject(lambda changed=changed: validate(changed), label)
            print("PASS T8_reject_" + label.lower().replace(" ", "_"))
        print("PASS T8_valid_prepared_execution_proof")

    print(json.dumps({"status": "PASS", "evidence_type": "SYNTHETIC_TEST",
                      "T8": "PASS", "formal_qualification": "NOT_VERIFIED",
                      "real_action_submitted": False, "real_ros_verified": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
