#!/usr/bin/env python3
"""G3 recovery F2/F3 offline regression tests; never sends a ROS Action."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "c3"), str(ROOT / "c2"), str(Path(__file__).parent)]

import batch_attempt_contract as contract
from c3_controlled_request_adapter import adapt_controlled_request, build_frozen_controlled_request
from c3_execution_proof import build_verified_execution_proof
from c3_g3_single_real_action import proof_source_identity_preflight, summarize_batch_state
from controlled_execution_observation import PreboundQueryExecution
from c3_c1_test_support import derived_controlled_context
from test_c3_real_evidence_integration import audit_for


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def ownership_graph() -> dict:
    services = {name: {"server_count": 1, "owned_by_expected_node": True}
                for name in ("get_costmap", "planner_get_state", "costmap_get_state", "send_goal")}
    return {
        "map_publishers": [{"node_name": "fixed_map_source", "node_namespace": "/reference",
                            "topic_type": "nav_msgs/msg/OccupancyGrid", "reliability": "RELIABLE",
                            "durability": "TRANSIENT_LOCAL"}],
        "nodes": [["fixed_map_source", "/reference"], ["planner_server", "/reference"],
                  ["global_costmap", "/reference/global_costmap"],
                  ["c2_environment", "/reference"],
                  ["transform_listener_impl_fixture", "/reference"]],
        "services": services,
        "tf_publishers": [{"node_name": "fixed_map_source"}],
        "owned_processes_alive": True,
        "isolated_domain": True,
    }


def new_query(problem: Path, context: Path, root: Path, batch_id: str) -> dict:
    plan = contract.create_batch_plan(problem, context, batch_id)
    batch = contract.publish_batch(plan, root)
    relation = plan["ordered_relations"][0]
    base = build_frozen_controlled_request(plan, relation["relation_index"], problem, context)
    request = adapt_controlled_request(plan, base, relation["relation_index"], problem, context)
    audit = audit_for(request)
    attempt_id = request["attempt_id"]
    work = batch / "work" / attempt_id
    work.mkdir(parents=True)
    request_path = work / "controlled_request.json"
    audit_path = work / "controlled_query_audit.json"
    request_path.write_bytes(contract.evidence_json_bytes(request))
    audit_path.write_bytes(contract.evidence_json_bytes(audit))
    return locals()


def test_failure_and_ambiguous(problem: Path, context: Path, root: Path) -> None:
    failure = new_query(problem, context, root / "failure",
                        "123e4567-e89b-42d3-a456-426614176001")
    contract.append_event(failure["batch"], "QUERY_INTENT", failure["attempt_id"],
                          failure["relation"]["relation_identity"])
    contract.append_event(failure["batch"], "QUERY_SUBMISSION_OBSERVED", failure["attempt_id"])
    contract.append_event(failure["batch"], "BATCH_STOPPED")
    state = summarize_batch_state(failure["batch"])
    require(state["real_action_submitted"] is True and
            state["query_submission_observed"] is True and
            state["action_terminal_confirmed"] is True and
            state["effective_query_status"] == "SUCCESS" and
            state["attempt_committed"] is False and
            state["real_ros_verified"] is False and
            state["recovery_required"] is True and state["batch_stopped"] is True,
            f"F3 submitted failure state incorrect: {state}")
    print("PASS F3_submitted_action_without_attempt_is_recovery_required")

    ambiguous = new_query(problem, context, root / "ambiguous",
                          "123e4567-e89b-42d3-a456-426614176002")
    ambiguous["audit_path"].unlink()
    contract.append_event(ambiguous["batch"], "QUERY_INTENT", ambiguous["attempt_id"],
                          ambiguous["relation"]["relation_identity"])
    contract.append_event(ambiguous["batch"], "BATCH_STOPPED")
    state = summarize_batch_state(ambiguous["batch"])
    require(state["real_action_submitted"] == "NOT_VERIFIED" and
            state["attempt_committed"] is False and state["recovery_required"] is True,
            f"F3 ambiguous submission was downgraded: {state}")
    print("PASS F3_ambiguous_submission_is_not_verified")


def test_success(problem: Path, source_context: Path, root: Path) -> None:
    probe = root / "tag_ch2_controlled_query_probe"
    probe.write_bytes(b"G3 recovery synthetic executable; never run\n")
    probe.chmod(0o755)
    context = derived_controlled_context(problem, source_context, root / "contexts", probe)
    values = new_query(problem, context, root / "success",
                       "123e4567-e89b-42d3-a456-426614176003")
    runtime = contract.strict_json(context / "planner_runtime_configuration.json")
    qualification = {
        "status": "PASS", "context_id": values["plan"]["reference_context_id"],
        "configuration_identity_expected": runtime["configuration_identity"],
        "configuration_identity_observed": runtime["configuration_identity"],
        "planner_parameters_match": True,
        "implementation_identity_expected": runtime["implementation_identity"],
        "implementation_identity_observed": runtime["implementation_identity"],
        "docker_image_id": runtime["implementation"]["image_id"],
        "deployment_image_id": runtime["implementation"]["image_id"],
        "deployment_image_record_source": "DEPLOYMENT_LAUNCHER_RECORD",
        "probe_binary_sha256": contract.sha_bytes(probe.read_bytes()),
        "request_sha256": contract.sha_bytes(values["request_path"].read_bytes()),
        "instance_ownership": "VERIFIED", "implementation_identity": "MATCHED",
        "graph": ownership_graph(),
    }
    qualification_path = values["work"] / "pre_query_qualification.json"
    qualification_path.write_bytes(contract.evidence_json_bytes(qualification))
    log_path = values["work"] / "probe.log"
    log_path.write_text("synthetic regression; no process executed\n")
    observation = PreboundQueryExecution(
        returncode=0, audit_path=values["audit_path"], log_path=log_path,
        qualification_path=qualification_path, request_path=values["request_path"],
        probe_path=probe, execution_status="NORMAL_EXIT",
        request_sha256=qualification["request_sha256"],
        probe_sha256=qualification["probe_binary_sha256"],
        reference_context_id=values["plan"]["reference_context_id"],
        planner_configuration_identity=runtime["configuration_identity"],
        planner_implementation_identity=runtime["implementation_identity"],
        docker_image_id=runtime["implementation"]["image_id"],
        deployment_image_id=runtime["implementation"]["image_id"],
        runtime_configuration_checked=True, instance_ownership_checked=True,
        context_implementation_matched=True)
    proof = build_verified_execution_proof(
        values["plan"], values["request_path"], values["audit_path"], problem,
        context, observation)
    request_bytes = values["request_path"].read_bytes()
    audit_bytes = values["audit_path"].read_bytes()
    proof_bytes = contract.evidence_json_bytes(proof)
    manifest = contract.build_attempt_manifest(
        values["plan"], values["relation"]["relation_index"], 0, 1,
        values["request"], values["audit"], evidence_type="REAL_ROS_VERIFIED",
        request_bytes=request_bytes, audit_bytes=audit_bytes,
        execution_proof=proof, execution_proof_bytes=proof_bytes)
    contract.append_event(values["batch"], "QUERY_INTENT", values["attempt_id"],
                          values["relation"]["relation_identity"])
    contract.append_event(values["batch"], "QUERY_SUBMISSION_OBSERVED", values["attempt_id"])
    contract.publish_attempt(values["batch"], manifest, values["request"], values["audit"],
                             request_bytes, audit_bytes, proof, proof_bytes)
    contract.append_event(values["batch"], "BATCH_STOPPED")
    state = summarize_batch_state(values["batch"])
    require(state["real_action_submitted"] is True and state["attempt_committed"] is True and
            state["real_ros_verified"] is True and state["recovery_required"] is False and
            state["batch_stopped"] is True and state["batch_completed"] is False and
            state["committed_relation_count"] == 1 and state["not_queried_relation_count"] == 3,
            f"F3 successful formal state incorrect: {state}")
    print("PASS F3_formal_four_file_success_state")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--algorithm-sha", required=True)
    args = parser.parse_args()
    identity = proof_source_identity_preflight(args.algorithm_sha)
    require(identity["algorithm_git_sha"] == args.algorithm_sha, "F2 proof preflight HEAD mismatch")
    launcher = (ROOT / "c3" / "run_c3_2_2_c2_g3.sh").read_text()
    require("-e GIT_CONFIG_COUNT=1" in launcher and
            "-e GIT_CONFIG_KEY_0=safe.directory" in launcher and
            "-e GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws" in launcher and
            "safe.directory=*" not in launcher,
            "F2 launcher does not provide the exact safe.directory environment")
    print("PASS F2_exact_proof_source_identity_positive")
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_g3_recovery_") as temporary:
        root = Path(temporary)
        test_failure_and_ambiguous(args.problem, args.context, root)
        test_success(args.problem, args.context, root)
    print(json.dumps({"task_id": "TAG_CH2-C3-2-2-C2-G3-RECOVERY-FIX-1",
                      "status": "PASS", "evidence_type": "SYNTHETIC_TEST",
                      "real_action_submitted": False, "real_ros_verified": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
