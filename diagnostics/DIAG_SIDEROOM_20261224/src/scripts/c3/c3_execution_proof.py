"""C3 real-execution identity proof schema, prepared without granting qualification."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
from typing import Any

import batch_attempt_contract as contract
from c3_controlled_request_adapter import validate_c3_bound_request
from c3_evidence_qualification import submission_observed, validate_safety_evidence

_C2_DIR = Path(__file__).resolve().parents[1] / "c2"
if str(_C2_DIR) not in sys.path:
    sys.path.insert(0, str(_C2_DIR))
from controlled_execution_observation import PreboundQueryExecution
from reference_context import validate_ownership


SCHEMA = "c3_execution_proof_v1"
PREPARED_STATUS = "PREPARED_ONLY"
NOT_VERIFIED = "NOT_VERIFIED"
VERIFIED_STATUS = "CONTROLLED_EXECUTION_VERIFIED"
SOURCE_BOUND = "SOURCE_BOUND"
RUNTIME_CHECK_FIELDS = (
    "runtime_configuration_checked",
    "instance_ownership_checked",
    "context_implementation_matched",
)


def _hex(value: Any, lengths: tuple[int, ...], field: str) -> None:
    if (not isinstance(value, str) or len(value) not in lengths or
            any(character not in "0123456789abcdef" for character in value)):
        contract.fail(f"invalid {field}")


def _context_identity(context_dir: Path) -> tuple[dict, dict]:
    manifest = contract.strict_json(Path(context_dir) / "context_manifest.json")
    runtime = contract.strict_json(Path(context_dir) / "planner_runtime_configuration.json")
    return manifest, runtime


def _source_identity() -> dict[str, str]:
    c3_dir = Path(__file__).resolve().parent
    repository = c3_dir.parents[1]
    result = subprocess.run(
        ["git", "-C", str(repository), "rev-parse", "HEAD"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if result.returncode != 0:
        contract.fail("algorithm Git identity unavailable")
    return {
        "algorithm_git_sha": result.stdout.strip(),
        "coordinator_source_sha256": contract.sha_bytes(
            (c3_dir / "c3_batch_coordinator.py").read_bytes()),
        "runner_source_sha256": contract.sha_bytes(
            (c3_dir / "c3_real_controlled_runner.py").read_bytes()),
    }


def build_prepared_execution_proof(
        plan: dict, request_path: Path, audit_path: Path, problem_dir: Path,
        context_dir: Path, probe_path: Path, probe_returncode: int,
        runtime_checks: dict[str, bool]) -> dict:
    """Build a structural PREPARED_ONLY proof from actual evidence bytes and files."""
    request_bytes = Path(request_path).read_bytes()
    audit_bytes = Path(audit_path).read_bytes()
    request = contract.strict_json_bytes(request_bytes, "execution proof request")
    audit = contract.strict_json_bytes(audit_bytes, "execution proof audit")
    validate_c3_bound_request(plan, request, problem_dir, context_dir)
    manifest, runtime = _context_identity(context_dir)
    relation = next(item for item in plan["ordered_relations"]
                    if item["relation_index"] == request["relation_index"])
    for field in ("batch_id", "attempt_id", "relation_index", "relation_identity", "query_id",
                  "problem_id", "reference_context_id"):
        if audit.get(field) != request.get(field):
            contract.fail(f"audit/request identity mismatch: {field}")
    if type(probe_returncode) is not int:
        contract.fail("probe_returncode must be an integer")
    if set(runtime_checks) != set(RUNTIME_CHECK_FIELDS) or any(
            type(runtime_checks[field]) is not bool for field in RUNTIME_CHECK_FIELDS):
        contract.fail("runtime check fields are incomplete or invalid")
    probe_path = Path(probe_path)
    probe_sha = contract.sha_bytes(probe_path.read_bytes())
    if runtime["implementation"]["binaries"].get(probe_path.name) != probe_sha:
        contract.fail("probe implementation does not match controlled Context")
    source_identity = _source_identity()
    proof = {
        "schema": SCHEMA,
        "batch_id": request["batch_id"],
        "attempt_id": request["attempt_id"],
        "relation_index": request["relation_index"],
        "relation_identity": request["relation_identity"],
        "query_id": request["query_id"],
        "problem_id": request["problem_id"],
        "reference_context_id": request["reference_context_id"],
        "request_sha256": contract.sha_bytes(request_bytes),
        "audit_sha256": contract.sha_bytes(audit_bytes),
        **source_identity,
        "docker_image_id": runtime["implementation"]["image_id"],
        "planner_implementation_identity": runtime["implementation_identity"],
        "planner_configuration_identity": runtime["configuration_identity"],
        "probe_binary_sha256": probe_sha,
        "probe_returncode": probe_returncode,
        **runtime_checks,
        "execution_verification_status": PREPARED_STATUS,
        "formal_qualification": NOT_VERIFIED,
    }
    validate_execution_proof(
        proof, plan, request_bytes, audit_bytes, problem_dir, context_dir,
        probe_path, expected_runtime_checks=runtime_checks)
    if relation["relation_identity"] != proof["relation_identity"]:
        contract.fail("proof relation does not match plan")
    return proof


def validate_execution_proof(
        proof: dict, plan: dict, request_bytes: bytes, audit_bytes: bytes,
        problem_dir: Path, context_dir: Path, probe_path: Path,
        expected_runtime_checks: dict[str, bool]) -> dict:
    """Strictly validate a C1 proof; real qualification is intentionally closed."""
    if not isinstance(proof, dict) or proof.get("schema") != SCHEMA:
        contract.fail("execution proof schema mismatch")
    contract.validate_batch_plan(plan, problem_dir, context_dir)
    request = contract.strict_json_bytes(request_bytes, "execution proof request")
    audit = contract.strict_json_bytes(audit_bytes, "execution proof audit")
    validate_c3_bound_request(plan, request, problem_dir, context_dir)
    relation = next((item for item in plan["ordered_relations"]
                     if item["relation_index"] == request["relation_index"]), None)
    if relation is None:
        contract.fail("proof relation is not planned")
    expected_identity = contract.attempt_identity(
        plan, relation["relation_index"], relation["planned_sequence"], 1, request["query_id"])
    expected_identity_fields = {
        "batch_id": plan["batch_id"],
        "attempt_id": expected_identity["attempt_id"],
        "relation_index": relation["relation_index"],
        "relation_identity": relation["relation_identity"],
        "query_id": expected_identity["query_id"],
        "problem_id": plan["problem_id"],
        "reference_context_id": plan["reference_context_id"],
    }
    for field, value in expected_identity_fields.items():
        if proof.get(field) != value or request.get(field) != value:
            contract.fail(f"execution proof identity mismatch: {field}")
    for field in expected_identity_fields:
        if audit.get(field) != expected_identity_fields[field]:
            contract.fail(f"execution proof audit mismatch: {field}")
    if (proof.get("request_sha256") != contract.sha_bytes(request_bytes) or
            proof.get("audit_sha256") != contract.sha_bytes(audit_bytes)):
        contract.fail("execution proof evidence SHA mismatch")
    manifest, runtime = _context_identity(context_dir)
    source_identity = _source_identity()
    source_expectations = {
        **source_identity,
        "docker_image_id": runtime["implementation"]["image_id"],
        "planner_implementation_identity": runtime["implementation_identity"],
        "planner_configuration_identity": runtime["configuration_identity"],
        "probe_binary_sha256": contract.sha_bytes(Path(probe_path).read_bytes()),
    }
    if manifest["reference_context_id"] != plan["reference_context_id"]:
        contract.fail("execution proof Context identity mismatch")
    if runtime["implementation"]["binaries"].get(Path(probe_path).name) != source_expectations["probe_binary_sha256"]:
        contract.fail("execution proof probe implementation mismatch")
    for field, value in source_expectations.items():
        if proof.get(field) != value:
            contract.fail(f"execution proof source mismatch: {field}")
    _hex(proof["algorithm_git_sha"], (40, 64), "algorithm_git_sha")
    for field in ("request_sha256", "audit_sha256", "coordinator_source_sha256",
                  "runner_source_sha256", "planner_implementation_identity",
                  "planner_configuration_identity", "probe_binary_sha256"):
        _hex(proof.get(field), (64,), field)
    if type(proof.get("probe_returncode")) is not int:
        contract.fail("invalid probe_returncode")
    if set(expected_runtime_checks) != set(RUNTIME_CHECK_FIELDS):
        contract.fail("invalid expected runtime checks")
    for field in RUNTIME_CHECK_FIELDS:
        if type(proof.get(field)) is not bool or proof[field] is not expected_runtime_checks[field]:
            contract.fail(f"execution proof runtime check mismatch: {field}")
    if (proof.get("execution_verification_status") != PREPARED_STATUS or
            proof.get("formal_qualification") != NOT_VERIFIED):
        contract.fail("C1 execution proof cannot grant real qualification")
    return proof


def _verified_sources(plan: dict, request_bytes: bytes, audit_bytes: bytes,
                      problem_dir: Path, context_dir: Path,
                      observation: PreboundQueryExecution) -> tuple[dict, dict, dict, dict]:
    if type(observation) is not PreboundQueryExecution:
        contract.fail("EXECUTION_SOURCE_UNVERIFIED")
    request = contract.strict_json_bytes(request_bytes, "verified execution request")
    audit = contract.strict_json_bytes(audit_bytes, "verified execution audit")
    validate_c3_bound_request(plan, request, problem_dir, context_dir)
    if observation.execution_status != "NORMAL_EXIT" or observation.returncode != 0:
        contract.fail("probe execution did not exit normally")
    if observation.request_sha256 != contract.sha_bytes(request_bytes):
        contract.fail("execution observation request SHA mismatch")
    if not observation.audit_path.is_file() or observation.audit_path.is_symlink():
        contract.fail("execution observation audit is missing or unsafe")
    if observation.audit_path.read_bytes() != audit_bytes:
        contract.fail("execution observation audit bytes mismatch")
    if not submission_observed(audit):
        contract.fail("execution proof requires one observed submission")
    try:
        validate_safety_evidence(audit)
    except RuntimeError as error:
        contract.fail(str(error))
    manifest, runtime = _context_identity(context_dir)
    if observation.reference_context_id != manifest["reference_context_id"]:
        contract.fail("execution observation Context mismatch")
    if observation.planner_configuration_identity != runtime["configuration_identity"]:
        contract.fail("execution observation configuration mismatch")
    if observation.planner_implementation_identity != runtime["implementation_identity"]:
        contract.fail("execution observation implementation mismatch")
    expected_image = runtime["implementation"]["image_id"]
    if observation.docker_image_id != expected_image or observation.deployment_image_id != expected_image:
        contract.fail("execution observation Docker image mismatch")
    if any(getattr(observation, field) is not True for field in RUNTIME_CHECK_FIELDS):
        contract.fail("execution observation runtime checks are incomplete")
    if observation.probe_path.is_symlink() or not observation.probe_path.is_file():
        contract.fail("execution observation probe is missing or unsafe")
    probe_sha = contract.sha_bytes(observation.probe_path.read_bytes())
    if (probe_sha != observation.probe_sha256 or
            runtime["implementation"]["binaries"].get(observation.probe_path.name) != probe_sha):
        contract.fail("execution observation probe implementation mismatch")
    qualification_path = observation.qualification_path
    if (qualification_path.resolve() !=
            (observation.audit_path.parent / "pre_query_qualification.json").resolve() or
            not qualification_path.is_file() or qualification_path.is_symlink()):
        contract.fail("pre-query qualification is missing or unsafe")
    qualification_bytes = qualification_path.read_bytes()
    qualification = contract.strict_json_bytes(qualification_bytes, "pre-query qualification")
    expectations = {
        "status": "PASS",
        "context_id": manifest["reference_context_id"],
        "configuration_identity_expected": runtime["configuration_identity"],
        "configuration_identity_observed": runtime["configuration_identity"],
        "planner_parameters_match": True,
        "implementation_identity_expected": runtime["implementation_identity"],
        "implementation_identity_observed": runtime["implementation_identity"],
        "docker_image_id": expected_image,
        "deployment_image_id": expected_image,
        "deployment_image_record_source": "DEPLOYMENT_LAUNCHER_RECORD",
        "probe_binary_sha256": probe_sha,
        "request_sha256": contract.sha_bytes(request_bytes),
        "instance_ownership": "VERIFIED",
        "implementation_identity": "MATCHED",
    }
    for field, value in expectations.items():
        if qualification.get(field) != value:
            contract.fail(f"pre-query qualification mismatch: {field}")
    try:
        validate_ownership(qualification.get("graph"))
    except (TypeError, ValueError, KeyError) as error:
        contract.fail(f"pre-query ownership evidence is invalid: {error}")
    return request, audit, qualification, {
        "qualification_sha256": contract.sha_bytes(qualification_bytes),
        "probe_sha256": probe_sha,
    }


def build_verified_execution_proof(
        plan: dict, request_path: Path, audit_path: Path, problem_dir: Path,
        context_dir: Path, observation: PreboundQueryExecution) -> dict:
    """Build SOURCE_BOUND proof only from one immutable controlled execution record."""
    request_path = Path(request_path)
    audit_path = Path(audit_path)
    if (type(observation) is not PreboundQueryExecution or
            observation.request_path.resolve() != request_path.resolve() or
            observation.audit_path.resolve() != audit_path.resolve()):
        contract.fail("EXECUTION_SOURCE_UNVERIFIED")
    request_bytes = request_path.read_bytes()
    audit_bytes = audit_path.read_bytes()
    request, _, _, verified = _verified_sources(
        plan, request_bytes, audit_bytes, problem_dir, context_dir, observation)
    manifest, runtime = _context_identity(context_dir)
    proof = {
        "schema": SCHEMA,
        **{field: request[field] for field in (
            "batch_id", "attempt_id", "relation_index", "relation_identity", "query_id",
            "problem_id", "reference_context_id")},
        "request_sha256": contract.sha_bytes(request_bytes),
        "audit_sha256": contract.sha_bytes(audit_bytes),
        **_source_identity(),
        "docker_image_id": runtime["implementation"]["image_id"],
        "deployment_image_id": observation.deployment_image_id,
        "planner_implementation_identity": runtime["implementation_identity"],
        "planner_configuration_identity": runtime["configuration_identity"],
        "probe_binary_sha256": verified["probe_sha256"],
        "pre_query_qualification_sha256": verified["qualification_sha256"],
        "probe_returncode": observation.returncode,
        "execution_status": observation.execution_status,
        **{field: getattr(observation, field) for field in RUNTIME_CHECK_FIELDS},
        "execution_verification_status": VERIFIED_STATUS,
        "formal_qualification": SOURCE_BOUND,
    }
    validate_verified_execution_proof(
        proof, plan, request_bytes, audit_bytes, problem_dir, context_dir, observation)
    return proof


def validate_verified_execution_proof(
        proof: dict, plan: dict, request_bytes: bytes, audit_bytes: bytes,
        problem_dir: Path, context_dir: Path,
        observation: PreboundQueryExecution) -> dict:
    """Independently recheck execution sources; JSON self-consistency is insufficient."""
    if not isinstance(proof, dict) or proof.get("schema") != SCHEMA:
        contract.fail("execution proof schema mismatch")
    contract.validate_batch_plan(plan, problem_dir, context_dir)
    request, audit, _, verified = _verified_sources(
        plan, request_bytes, audit_bytes, problem_dir, context_dir, observation)
    relation = next((item for item in plan["ordered_relations"]
                     if item["relation_index"] == request["relation_index"]), None)
    if relation is None:
        contract.fail("verified proof relation is not planned")
    identity_fields = {
        "batch_id": request["batch_id"], "attempt_id": request["attempt_id"],
        "relation_index": request["relation_index"],
        "relation_identity": request["relation_identity"], "query_id": request["query_id"],
        "problem_id": request["problem_id"],
        "reference_context_id": request["reference_context_id"],
    }
    for field, value in identity_fields.items():
        if proof.get(field) != value or audit.get(field) != value:
            contract.fail(f"verified execution proof identity mismatch: {field}")
    manifest, runtime = _context_identity(context_dir)
    expectations = {
        **identity_fields,
        "request_sha256": contract.sha_bytes(request_bytes),
        "audit_sha256": contract.sha_bytes(audit_bytes),
        **_source_identity(),
        "docker_image_id": runtime["implementation"]["image_id"],
        "deployment_image_id": observation.deployment_image_id,
        "planner_implementation_identity": runtime["implementation_identity"],
        "planner_configuration_identity": runtime["configuration_identity"],
        "probe_binary_sha256": verified["probe_sha256"],
        "pre_query_qualification_sha256": verified["qualification_sha256"],
        "probe_returncode": 0,
        "execution_status": "NORMAL_EXIT",
        **{field: True for field in RUNTIME_CHECK_FIELDS},
        "execution_verification_status": VERIFIED_STATUS,
        "formal_qualification": SOURCE_BOUND,
    }
    for field, value in expectations.items():
        if proof.get(field) != value:
            contract.fail(f"verified execution proof mismatch: {field}")
    for field in ("request_sha256", "audit_sha256", "coordinator_source_sha256",
                  "runner_source_sha256", "planner_implementation_identity",
                  "planner_configuration_identity", "probe_binary_sha256",
                  "pre_query_qualification_sha256"):
        _hex(proof.get(field), (64,), field)
    return proof
