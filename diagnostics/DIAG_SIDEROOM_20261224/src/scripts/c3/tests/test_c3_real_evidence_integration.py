#!/usr/bin/env python3
"""C3-2.2-C2-G1 T1-T7 offline execution-proof integration tests."""
from __future__ import annotations

import argparse
import copy
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "c3"), str(ROOT / "c2"), str(Path(__file__).parent)]

import batch_attempt_contract as contract
from batch_attempt_contract import ContractError
from c3_batch_coordinator import C3BatchCoordinator, CoordinatorError, RunnerResult
from c3_controlled_request_adapter import adapt_controlled_request, build_frozen_controlled_request
from c3_execution_proof import build_prepared_execution_proof, build_verified_execution_proof
from controlled_execution_observation import PreboundQueryExecution
from c3_c1_test_support import derived_controlled_context
from test_c3_batch_coordinator import FakeRunner


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def expect_reject(function, text: str, label: str) -> None:
    try:
        function()
    except (ContractError, CoordinatorError, RuntimeError, ValueError, OSError) as error:
        require(text in str(error), f"{label}: wrong failure: {error}")
        return
    raise RuntimeError(f"{label}: unexpectedly accepted")


def audit_for(request: dict, status: str = "SUCCESS") -> dict:
    return {
        "c3_attempt_binding_schema": request["c3_attempt_binding_schema"],
        **{field: request[field] for field in (
            "batch_id", "problem_id", "reference_context_id", "relation_index",
            "source_node_id", "target_node_id", "relation_identity", "attempt_sequence",
            "attempt_id", "query_id")},
        "status": "PASS", "submission_count": 1,
        "baseline_before_submit": {"equal": True},
        "post_query_costmap": {"mutation_classification": "NO_CHANGE",
                               "changed_cell_count": 0, "changed_indices": []},
        "restore": {"first_equal_h0": True, "second_equal_h0": True},
        "action": FakeRunner._action(status),
    }


def fixture(problem: Path, source_context: Path, root: Path, suffix: int) -> dict:
    probe = root / f"probe_{suffix}"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_bytes(f"G1 synthetic probe {suffix}; never executed\n".encode())
    probe.chmod(0o755)
    context = derived_controlled_context(problem, source_context, root / "contexts", probe)
    plan = contract.create_batch_plan(
        problem, context, f"123e4567-e89b-42d3-a456-426614173{suffix:03d}")
    relation = plan["ordered_relations"][0]
    base = build_frozen_controlled_request(plan, relation["relation_index"], problem, context)
    request = adapt_controlled_request(plan, base, relation["relation_index"], problem, context)
    audit = audit_for(request)
    work = root / f"evidence_{suffix}"
    work.mkdir()
    request_path = work / "controlled_request.json"
    audit_path = work / "controlled_query_audit.json"
    request_path.write_bytes(contract.evidence_json_bytes(request))
    audit_path.write_bytes(contract.evidence_json_bytes(audit))
    checks = {field: True for field in (
        "runtime_configuration_checked", "instance_ownership_checked",
        "context_implementation_matched")}
    proof = build_prepared_execution_proof(
        plan, request_path, audit_path, problem, context, probe, 0, checks)
    proof_bytes = contract.evidence_json_bytes(proof)
    return locals()


def publish_fixture(values: dict, root: Path, interrupt: bool = False) -> tuple[Path, dict]:
    plan, request, audit, proof, proof_bytes = (
        values[name] for name in ("plan", "request", "audit", "proof", "proof_bytes"))
    batch = contract.publish_batch(plan, root)
    relation = plan["ordered_relations"][0]
    manifest = contract.build_attempt_manifest(
        plan, relation["relation_index"], 0, 1, request, audit,
        request_bytes=values["request_path"].read_bytes(),
        audit_bytes=values["audit_path"].read_bytes(),
        execution_proof=proof, execution_proof_bytes=proof_bytes)
    contract.append_event(batch, "QUERY_INTENT", manifest["attempt_id"], manifest["relation_identity"])
    contract.append_event(batch, "QUERY_SUBMISSION_OBSERVED", manifest["attempt_id"])
    if not interrupt:
        target = contract.publish_attempt(
            batch, manifest, request, audit, values["request_path"].read_bytes(),
            values["audit_path"].read_bytes(), proof, proof_bytes)
        return target, manifest
    original = contract.append_event
    def fail_commit(*args, **kwargs):
        if args[1] == "ATTEMPT_COMMITTED":
            raise ContractError("injected post-publish ledger interruption")
        return original(*args, **kwargs)
    contract.append_event = fail_commit
    try:
        expect_reject(lambda: contract.publish_attempt(
            batch, manifest, request, audit, values["request_path"].read_bytes(),
            values["audit_path"].read_bytes(), proof, proof_bytes),
            "injected post-publish", "T7 interruption")
    finally:
        contract.append_event = original
    target = batch / "attempts" / manifest["attempt_id"]
    require(contract.validate_batch(batch)["status"] == "RECOVERY_REQUIRED",
            "T7 orphan publication was not recovery-required")
    return target, manifest


class ClaimingFakeRunner(FakeRunner):
    evidence_type = "REAL_ROS_VERIFIED"
    real_verified = True
    prepared_proof = {"execution_verification_status": "CONTROLLED_EXECUTION_VERIFIED"}


class DictionaryObservationRunner(FakeRunner):
    def run(self, request_path: Path, audit_path: Path, context_dir: Path) -> RunnerResult:
        result = super().run(request_path, audit_path, context_dir)
        return RunnerResult(result.returncode, result.audit_path, {"real_verified": True})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    results = {}
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_g1_") as temporary:
        root = Path(temporary)

        # T1: the historical FakeRunner path remains a three-file synthetic attempt.
        runner = FakeRunner()
        coordinator = C3BatchCoordinator.create_new(
            args.problem, args.context, root / "legacy", runner,
            "123e4567-e89b-42d3-a456-426614173001")
        result = coordinator.run(max_relations=1)
        attempt = next((coordinator.batch_dir / "attempts").iterdir())
        manifest = contract.strict_json(attempt / "attempt_manifest.json")
        require(result["status"] == "PASS" and manifest["evidence_type"] == "SYNTHETIC_TEST" and
                not (attempt / "execution_proof.json").exists() and len(list(attempt.iterdir())) == 3,
                "T1 legacy three-file attempt changed")
        results["T1"] = "PASS"; print("PASS G1-T1 legacy_three_file_synthetic")

        values2 = fixture(args.problem, args.context, root / "t2", 2)
        request_bytes = values2["request_path"].read_bytes()
        audit_bytes = values2["audit_path"].read_bytes()
        expect_reject(lambda: contract.build_attempt_manifest(
            values2["plan"], values2["relation"]["relation_index"], 0, 1,
            values2["request"], values2["audit"], evidence_type="REAL_ROS_VERIFIED",
            request_bytes=request_bytes, audit_bytes=audit_bytes),
            "requires execution proof", "T2 real build without proof")
        synthetic_manifest = contract.build_attempt_manifest(
            values2["plan"], values2["relation"]["relation_index"], 0, 1,
            values2["request"], values2["audit"], request_bytes=request_bytes,
            audit_bytes=audit_bytes)
        real_without_proof = {**synthetic_manifest, "evidence_type": "REAL_ROS_VERIFIED"}
        expect_reject(lambda: contract.validate_attempt_contract(
            real_without_proof, values2["request"], values2["audit"], request_bytes, audit_bytes),
            "requires execution proof", "T2 real validate without proof")
        batch2 = contract.publish_batch(values2["plan"], root / "t2_batch")
        contract.append_event(batch2, "QUERY_INTENT", real_without_proof["attempt_id"],
                              real_without_proof["relation_identity"])
        contract.append_event(batch2, "QUERY_SUBMISSION_OBSERVED", real_without_proof["attempt_id"])
        expect_reject(lambda: contract.publish_attempt(
            batch2, real_without_proof, values2["request"], values2["audit"],
            request_bytes, audit_bytes), "requires execution proof", "T2 real publish without proof")
        results["T2"] = "PASS"; print("PASS G1-T2 real_missing_proof_rejected")

        values3 = fixture(args.problem, args.context, root / "t3", 3)
        target3, manifest3 = publish_fixture(values3, root / "t3_batch")
        require(set(path.name for path in target3.iterdir()) == {
            "attempt_manifest.json", "controlled_request.json", "controlled_query_audit.json",
            "execution_proof.json"}, "T3 four-file attempt layout mismatch")
        replaced = copy.deepcopy(manifest3); replaced["execution_proof_sha256"] = "0" * 64
        expect_reject(lambda: contract.validate_attempt_contract(
            replaced, values3["request"], values3["audit"],
            values3["request_path"].read_bytes(), values3["audit_path"].read_bytes(),
            values3["proof"], values3["proof_bytes"]), "SHA-256 mismatch", "T3 proof SHA")
        escaped = {**manifest3, "execution_proof_reference": "../execution_proof.json"}
        expect_reject(lambda: contract.validate_attempt_contract(
            escaped, values3["request"], values3["audit"],
            values3["request_path"].read_bytes(), values3["audit_path"].read_bytes(),
            values3["proof"], values3["proof_bytes"]), "invalid execution_proof_reference",
            "T3 proof path escape")
        replaced_batch = root / "t3_replaced"; shutil.copytree(target3.parents[1], replaced_batch)
        replaced_attempt = next((replaced_batch / "attempts").iterdir())
        (replaced_attempt / "execution_proof.json").write_bytes(
            values3["proof_bytes"] + b"\n")
        expect_reject(lambda: contract.validate_batch(replaced_batch), "SHA-256 mismatch",
                      "T3 replaced proof file")
        unsafe = root / "t3_unsafe"; shutil.copytree(target3.parents[1], unsafe)
        unsafe_attempt = next((unsafe / "attempts").iterdir())
        proof_file = unsafe_attempt / "execution_proof.json"; data = proof_file.read_bytes(); proof_file.unlink()
        outside = root / "outside_proof.json"; outside.write_bytes(data); proof_file.symlink_to(outside)
        expect_reject(lambda: contract.validate_batch(unsafe), "missing or unsafe", "T3 proof symlink")
        results["T3"] = "PASS"; print("PASS G1-T3 proof_sha_path_symlink_rejected")

        for field, value in (("attempt_id", "f" * 64),
                             ("reference_context_id", "e" * 64),
                             ("request_sha256", "d" * 64), ("audit_sha256", "c" * 64)):
            changed = copy.deepcopy(values3["proof"]); changed[field] = value
            changed_bytes = contract.evidence_json_bytes(changed)
            changed_manifest = {**manifest3,
                "execution_proof_sha256": contract.sha_bytes(changed_bytes)}
            expect_reject(lambda changed=changed, changed_bytes=changed_bytes,
                          changed_manifest=changed_manifest: contract.validate_attempt_contract(
                changed_manifest, values3["request"], values3["audit"],
                values3["request_path"].read_bytes(), values3["audit_path"].read_bytes(),
                changed, changed_bytes), "execution proof", f"T4 {field}")
        results["T4"] = "PASS"; print("PASS G1-T4 proof_cross_identity_rejected")

        claiming = ClaimingFakeRunner()
        c5 = C3BatchCoordinator.create_new(args.problem, args.context, root / "t5_claim", claiming,
            "123e4567-e89b-42d3-a456-426614173005")
        c5.run(max_relations=1)
        m5 = contract.strict_json(next((c5.batch_dir / "attempts").iterdir()) / "attempt_manifest.json")
        require(m5["evidence_type"] == "SYNTHETIC_TEST" and
                "execution_proof_reference" not in m5, "T5 FakeRunner self-elevated")
        forged = DictionaryObservationRunner()
        c5b = C3BatchCoordinator.create_new(args.problem, args.context, root / "t5_dict", forged,
            "123e4567-e89b-42d3-a456-426614173006")
        expect_reject(lambda: c5b.run(max_relations=1), "EXECUTION_SOURCE_UNVERIFIED",
                      "T5 dictionary observation")
        changed_proof = copy.deepcopy(values3["proof"])
        changed_proof["execution_verification_status"] = "CONTROLLED_EXECUTION_VERIFIED"
        changed_proof["formal_qualification"] = "SOURCE_BOUND"
        changed_bytes = contract.evidence_json_bytes(changed_proof)
        changed_manifest = {**manifest3, "evidence_type": "REAL_ROS_VERIFIED",
                            "execution_proof_sha256": contract.sha_bytes(changed_bytes)}
        expect_reject(lambda: contract.validate_attempt_contract(
            changed_manifest, values3["request"], values3["audit"],
            values3["request_path"].read_bytes(), values3["audit_path"].read_bytes(),
            changed_proof, changed_bytes), "execution proof", "T5 edited prepared proof")
        results["T5"] = "PASS"; print("PASS G1-T5 fake_runner_and_prepared_upgrade_rejected")

        runtime = contract.strict_json(values3["context"] / "planner_runtime_configuration.json")
        base_observation = PreboundQueryExecution(
            returncode=0, audit_path=values3["audit_path"], log_path=values3["work"] / "probe.log",
            qualification_path=values3["work"] / "pre_query_qualification.json",
            request_path=values3["request_path"], probe_path=values3["probe"],
            execution_status="NORMAL_EXIT", request_sha256=contract.sha_bytes(
                values3["request_path"].read_bytes()),
            probe_sha256=contract.sha_bytes(values3["probe"].read_bytes()),
            reference_context_id=values3["plan"]["reference_context_id"],
            planner_configuration_identity=runtime["configuration_identity"],
            planner_implementation_identity=runtime["implementation_identity"],
            docker_image_id=runtime["implementation"]["image_id"],
            deployment_image_id=runtime["implementation"]["image_id"])
        negatives = [
            (replace(base_observation, returncode=7, execution_status="NONZERO_EXIT"),
             values3["audit_path"], "did not exit normally"),
            (replace(base_observation, returncode=124, execution_status="OUTER_TIMEOUT"),
             values3["audit_path"], "did not exit normally"),
            (replace(base_observation, planner_configuration_identity="a" * 64),
             values3["audit_path"], "configuration mismatch"),
        ]
        for observation, audit_path, reason in negatives:
            expect_reject(lambda observation=observation, audit_path=audit_path:
                build_verified_execution_proof(values3["plan"], values3["request_path"], audit_path,
                    args.problem, values3["context"], observation), reason, "T6 execution negative")
        for label, mutate, reason in (
                ("Action", lambda value: value["action"].update(submission="NOT_SUBMITTED"),
                 "requires one observed submission"),
                ("H0", lambda value: value["restore"].update(second_equal_h0=False),
                 "H0_RESTORE_FAILED")):
            changed_audit = copy.deepcopy(values3["audit"]); mutate(changed_audit)
            path = values3["work"] / f"negative_{label}.json"
            path.write_bytes(contract.evidence_json_bytes(changed_audit))
            observation = replace(base_observation, audit_path=path)
            expect_reject(lambda observation=observation, path=path:
                build_verified_execution_proof(values3["plan"], values3["request_path"], path,
                    args.problem, values3["context"], observation), reason, f"T6 {label}")
        expect_reject(lambda: build_verified_execution_proof(
            values3["plan"], values3["request_path"], values3["audit_path"], args.problem,
            values3["context"], {"real_verified": True}), "EXECUTION_SOURCE_UNVERIFIED",
            "T6 dictionary record")
        qualification = {
            "status": "PASS", "context_id": values3["plan"]["reference_context_id"],
            "configuration_identity_expected": runtime["configuration_identity"],
            "configuration_identity_observed": runtime["configuration_identity"],
            "planner_parameters_match": True,
            "implementation_identity_expected": runtime["implementation_identity"],
            "implementation_identity_observed": runtime["implementation_identity"],
            "docker_image_id": runtime["implementation"]["image_id"],
            "deployment_image_id": runtime["implementation"]["image_id"],
            "deployment_image_record_source": "DEPLOYMENT_LAUNCHER_RECORD",
            "probe_binary_sha256": base_observation.probe_sha256,
            "request_sha256": base_observation.request_sha256,
            "instance_ownership": "VERIFIED", "implementation_identity": "MATCHED",
            "graph": {},
        }
        base_observation.qualification_path.write_bytes(contract.evidence_json_bytes(qualification))
        expect_reject(lambda: build_verified_execution_proof(
            values3["plan"], values3["request_path"], values3["audit_path"], args.problem,
            values3["context"], base_observation), "ownership evidence is invalid",
            "T6 invalid ownership graph")
        results["T6"] = "PASS"; print("PASS G1-T6 abnormal_execution_action_h0_rejected")

        values7 = fixture(args.problem, args.context, root / "t7", 7)
        target7, _ = publish_fixture(values7, root / "t7_batch", interrupt=True)
        require(target7.is_dir() and len(list(target7.iterdir())) == 4,
                "T7 interrupted publication lost four-file immutable evidence")
        results["T7"] = "PASS"; print("PASS G1-T7 four_file_publish_and_recovery_required")

    print(json.dumps({"task_id": "TAG_CH2-C3-2-2-C2-G1", "status": "PASS",
                      "evidence_type": "SYNTHETIC_TEST", "results": results,
                      "T8": "JAZZY_RUNNER_TEST", "real_action_submitted": False,
                      "real_ros_verified": False, "formal_qualification": "NOT_GRANTED"},
                     sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
