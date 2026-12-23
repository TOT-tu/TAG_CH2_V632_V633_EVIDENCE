"""Offline C3-2.1 batch/attempt contract and immutable storage.

This module deliberately has no ROS dependency and does not dispatch actions.
It uses the existing C1 canonical encoder and strict loader for identities.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid
from typing import Any

sys_path = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(sys_path / "c2"))
from c1_problem_reader import c1, plain, read_c1_problem
import reference_context


class ContractError(ValueError):
    pass


SCHEMA_VERSION = 1
ATTEMPT_SCHEMA = "tag_ch2_c3_attempt_identity_v1"
BATCH_SCHEMA = "tag_ch2_c3_batch_manifest_v1"
C3_BINDING_SCHEMA = "tag_ch2_c3_attempt_binding_v1"
EVENTS = {
    "BATCH_CREATED", "QUERY_INTENT", "QUERY_SUBMISSION_OBSERVED",
    "ATTEMPT_COMMITTED", "BATCH_STOPPED", "BATCH_COMPLETED",
}
TERMINAL_RESULTS = {"SUCCESS", "NO_VALID_PATH", "TIMEOUT", "ACTION_FAILED", "CANCELED", "INVALID_RESULT"}
ATTEMPT_STATES = {"COMMITTED", "RECOVERY_REQUIRED", "BLOCKED"}
RELATION_STATES = {"NOT_QUERIED", "IN_FLIGHT", "COMMITTED", "BLOCKED", "RECOVERY_REQUIRED"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def fail(message: str) -> None:
    raise ContractError(message)


def sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def strict_json(path: Path) -> Any:
    try:
        return c1.strict_json(path)
    except Exception as error:
        fail(f"invalid JSON {path}: {error}")


def write_json(path: Path, value: Any) -> None:
    payload = c1.encoded(c1.canonical(value)) + b"\n"
    path.write_bytes(payload)
    with path.open("rb") as stream:
        os.fsync(stream.fileno())


def evidence_json_bytes(value: Any) -> bytes:
    """Encode synthetic evidence as ordinary deterministic JSON, never C1 identity JSON."""
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False).encode("utf-8") + b"\n"
    except (TypeError, ValueError) as error:
        fail(f"evidence is not finite JSON: {error}")


def strict_json_bytes(payload: bytes, label: str) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in items:
            if key in result:
                fail(f"invalid JSON {label}: duplicate JSON key: {key}")
            result[key] = value
        return result

    def reject(value: str) -> None:
        fail(f"invalid JSON {label}: nonstandard JSON number: {value}")

    try:
        value = json.loads(payload.decode("utf-8"), parse_constant=reject,
                           object_pairs_hook=pairs)
    except ContractError:
        raise
    except Exception as error:
        fail(f"invalid JSON {label}: {error}")

    def finite(item: Any) -> None:
        if isinstance(item, float) and not math.isfinite(item):
            fail(f"invalid JSON {label}: nonfinite JSON number")
        if isinstance(item, dict):
            for child in item.values():
                finite(child)
        elif isinstance(item, list):
            for child in item:
                finite(child)

    finite(value)
    return value


def _same_json(left: Any, right: Any) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_json(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_same_json(a, b) for a, b in zip(left, right))
    return left == right


def fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def rename_noreplace(source: Path, target: Path) -> None:
    import ctypes
    import errno
    libc = ctypes.CDLL(None, use_errno=True)
    function = libc.renameat2
    function.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    function.restype = ctypes.c_int
    if function(-100, os.fsencode(source), -100, os.fsencode(target), 1) != 0:
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            fail(f"immutable target already exists: {target}")
        raise OSError(code, os.strerror(code), str(target))


def _uuid4(value: str) -> None:
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as error:
        fail(f"batch_id is not UUID: {value!r}")
    if parsed.version != 4 or str(parsed) != value.lower():
        fail(f"batch_id is not canonical UUIDv4: {value!r}")


def _hex(value: Any, field: str) -> None:
    if not isinstance(value, str) or not HEX64.fullmatch(value):
        fail(f"{field} must be lowercase SHA-256 hex")


def _read_context(context_dir: Path, problem_dir: Path) -> dict[str, Any]:
    problem = read_c1_problem(problem_dir)
    try:
        report = reference_context.validate_context(Path(context_dir).resolve(), problem.directory, controlled=True)
    except Exception as error:
        fail(f"C2 context validation failed: {error}")
    context_manifest = strict_json(Path(context_dir) / "context_manifest.json")
    return {"problem": problem, "context_report": report,
            "context_id": context_manifest["reference_context_id"]}


def create_batch_plan(problem_dir: Path, context_dir: Path, batch_id: str | None = None) -> dict[str, Any]:
    """Load a frozen C1 problem/C2 Context and produce a deterministic M² plan."""
    loaded = _read_context(Path(context_dir), Path(problem_dir))
    problem = loaded["problem"]
    if batch_id is None:
        batch_id = str(uuid.uuid4())
    _uuid4(batch_id)
    relations = [plain(value) for value in problem.loaded["relations"]]
    candidates = plain(problem.loaded["candidates"]["candidates"])
    m = len(candidates)
    expected = {(0, j) for j in range(1, m + 1)} | {
        (i, j) for i in range(1, m + 1) for j in range(1, m + 1) if i != j}
    indexed: dict[tuple[int, int], tuple[int, dict[str, Any]]] = {}
    for relation_index, relation in enumerate(relations):
        edge = (int(relation["source_node_id"]), int(relation["target_node_id"]))
        if edge in indexed or edge not in expected:
            fail(f"invalid or duplicate C1 relation: {edge}")
        indexed[edge] = (relation_index, relation)
    if set(indexed) != expected or len(relations) != m * m:
        fail("C1 M² directed relation coverage failed")
    ordered = []
    for planned_sequence, edge in enumerate(sorted(expected)):
        relation_index, relation = indexed[edge]
        ordered.append({
            "relation_index": relation_index,
            "source_node_id": edge[0], "target_node_id": edge[1],
            "relation_identity": sha_bytes(c1.encoded(relation)),
            "planned_sequence": planned_sequence,
        })
    return {
        "schema_version": SCHEMA_VERSION, "schema": BATCH_SCHEMA,
        "batch_id": batch_id, "problem_id": problem.problem_id,
        "reference_context_id": loaded["context_id"],
        "attempt_schema_version": SCHEMA_VERSION,
        "node_count": m + 1, "legal_relation_count": m * m,
        "ordered_relations": ordered,
    }


def validate_batch_plan(plan: dict[str, Any], problem_dir: Path | None = None,
                        context_dir: Path | None = None) -> dict[str, Any]:
    if not isinstance(plan, dict) or plan.get("schema_version") != SCHEMA_VERSION or plan.get("schema") != BATCH_SCHEMA:
        fail("invalid batch plan schema")
    _uuid4(plan.get("batch_id", "")); _hex(plan.get("problem_id"), "problem_id"); _hex(plan.get("reference_context_id"), "reference_context_id")
    if plan.get("attempt_schema_version") != SCHEMA_VERSION or type(plan.get("node_count")) is not int:
        fail("invalid batch identity fields")
    m = plan["node_count"] - 1
    expected = sorted({(0, j) for j in range(1, m + 1)} | {
        (i, j) for i in range(1, m + 1) for j in range(1, m + 1) if i != j})
    ordered = plan.get("ordered_relations")
    if plan.get("legal_relation_count") != m * m or not isinstance(ordered, list) or len(ordered) != m * m:
        fail("batch M² count mismatch")
    if [(x.get("source_node_id"), x.get("target_node_id")) for x in ordered] != expected:
        fail("batch relation order or coverage mismatch")
    if [x.get("planned_sequence") for x in ordered] != list(range(m * m)):
        fail("planned_sequence is not contiguous")
    indexes = [x.get("relation_index") for x in ordered]
    if len(set(indexes)) != m * m or any(type(index) is not int or index < 0 for index in indexes):
        fail("C1 relation_index is not unique and non-negative")
    for item in ordered:
        _hex(item.get("relation_identity"), "relation_identity")
    if problem_dir is not None and context_dir is not None:
        expected_plan = create_batch_plan(problem_dir, context_dir, plan["batch_id"])
        if expected_plan != plan:
            fail("batch plan does not match strict C1/C2 source identities")
    return {"status": "PASS", "batch_id": plan["batch_id"], "relation_count": len(ordered),
            "ordered_relations": ordered}


def _relation(plan: dict[str, Any], relation_index: int) -> dict[str, Any]:
    matches = [item for item in plan["ordered_relations"] if item["relation_index"] == relation_index]
    if len(matches) != 1:
        fail(f"unknown or ambiguous relation_index: {relation_index}")
    return matches[0]


def attempt_identity(plan: dict[str, Any], relation_index: int, attempt_sequence: int,
                     attempt_number: int = 1, query_id: int | None = None) -> dict[str, Any]:
    validate_batch_plan(plan)
    relation = _relation(plan, relation_index)
    if type(attempt_sequence) is not int or attempt_sequence < 0:
        fail("attempt_sequence must be a non-negative integer")
    if attempt_number != 1:
        fail("automatic retry is not supported in C3-2.1")
    if query_id is None:
        query_id = attempt_sequence + 1
    if type(query_id) is not int or query_id <= 0:
        fail("query_id must be a positive integer")
    identity = {"schema": ATTEMPT_SCHEMA, "batch_id": plan["batch_id"],
                "relation_identity": relation["relation_identity"],
                "attempt_sequence": attempt_sequence}
    return {"schema": ATTEMPT_SCHEMA, "schema_version": SCHEMA_VERSION,
            "batch_id": plan["batch_id"], "problem_id": plan["problem_id"],
            "reference_context_id": plan["reference_context_id"],
            "relation_index": relation_index,
            "source_node_id": relation["source_node_id"], "target_node_id": relation["target_node_id"],
            "relation_identity": relation["relation_identity"],
            "attempt_sequence": attempt_sequence, "attempt_number": attempt_number,
            "attempt_id": sha_bytes(c1.encoded(c1.canonical(identity))),
            "query_id": query_id}


def _action_contract(audit: dict[str, Any]) -> dict[str, Any]:
    action = audit.get("action")
    if not isinstance(action, dict): fail("attempt audit action contract is missing")
    required = ("observed_action_terminal", "observed_planner_error_code", "timeout_locked",
                "effective_query_status", "goal_sent", "goal_accepted", "action_terminal_confirmed",
                "cleanup_status", "cancel_requested", "cancel_response_received", "cancel_response_accepted")
    missing = [key for key in required if key not in action]
    if missing: fail(f"attempt action contract missing fields: {', '.join(missing)}")
    return action


def _validate_execution_proof_binding(manifest: dict[str, Any], proof: dict[str, Any],
                                      proof_bytes: bytes) -> None:
    if manifest.get("execution_proof_reference") != "execution_proof.json":
        fail("invalid execution_proof_reference")
    _hex(manifest.get("execution_proof_sha256"), "execution_proof_sha256")
    if sha_bytes(proof_bytes) != manifest["execution_proof_sha256"]:
        fail("execution proof SHA-256 mismatch")
    if not _same_json(strict_json_bytes(proof_bytes, "execution proof evidence"), proof):
        fail("execution proof bytes do not match proof data")
    if proof.get("schema") != "c3_execution_proof_v1":
        fail("execution proof schema mismatch")
    for field in ("batch_id", "attempt_id", "relation_index", "relation_identity", "query_id",
                  "problem_id", "reference_context_id"):
        if proof.get(field) != manifest.get(field):
            fail(f"execution proof identity mismatch: {field}")
    if (proof.get("request_sha256") != manifest["request_sha256"] or
            proof.get("audit_sha256") != manifest["audit_sha256"]):
        fail("execution proof request/audit SHA mismatch")
    if manifest["evidence_type"] == "REAL_ROS_VERIFIED":
        if (proof.get("execution_verification_status") != "CONTROLLED_EXECUTION_VERIFIED" or
                proof.get("formal_qualification") != "SOURCE_BOUND"):
            fail("real attempt requires SOURCE_BOUND controlled execution proof")
        required_runtime = ("execution_status", "probe_returncode", "deployment_image_id",
                            "pre_query_qualification_sha256", "runtime_configuration_checked",
                            "instance_ownership_checked", "context_implementation_matched")
        if (proof.get("execution_status") != "NORMAL_EXIT" or proof.get("probe_returncode") != 0 or
                not isinstance(proof.get("deployment_image_id"), str) or
                any(proof.get(field) is not True for field in required_runtime[4:])):
            fail("real execution proof lacks qualified runtime evidence")
        _hex(proof.get("pre_query_qualification_sha256"), "pre_query_qualification_sha256")
    elif (proof.get("execution_verification_status") != "PREPARED_ONLY" or
          proof.get("formal_qualification") != "NOT_VERIFIED"):
        fail("synthetic proof cannot grant real qualification")


def validate_attempt_contract(manifest: dict[str, Any], request: dict[str, Any], audit: dict[str, Any],
                             request_bytes: bytes | None = None, audit_bytes: bytes | None = None,
                             execution_proof: dict[str, Any] | None = None,
                             execution_proof_bytes: bytes | None = None) -> dict[str, Any]:
    """Validate state separation; this never computes a reference path cost."""
    required = ("schema_version", "schema", "batch_id", "problem_id", "reference_context_id",
                "relation_index", "source_node_id", "target_node_id", "relation_identity",
                "attempt_sequence", "attempt_number", "attempt_id", "query_id",
                "request_reference", "request_sha256", "audit_reference", "audit_sha256",
                "evidence_type", "attempt_status", "failure_reason")
    if any(key not in manifest for key in required): fail("attempt manifest missing required field")
    if manifest["schema"] != ATTEMPT_SCHEMA or manifest["schema_version"] != SCHEMA_VERSION:
        fail("attempt schema mismatch")
    _uuid4(manifest["batch_id"]); _hex(manifest["problem_id"], "problem_id"); _hex(manifest["reference_context_id"], "reference_context_id")
    _hex(manifest["relation_identity"], "relation_identity"); _hex(manifest["attempt_id"], "attempt_id")
    if manifest["attempt_number"] != 1 or type(manifest["attempt_sequence"]) is not int or manifest["attempt_sequence"] < 0:
        fail("invalid attempt sequence/number")
    if type(manifest["query_id"]) is not int or manifest["query_id"] <= 0:
        fail("invalid attempt query_id")
    if manifest["attempt_status"] not in ATTEMPT_STATES:
        fail("invalid attempt_status")
    if manifest["evidence_type"] not in ("SYNTHETIC_TEST", "REAL_ROS_VERIFIED"):
        fail("unsupported evidence_type")
    if manifest["request_reference"] != "controlled_request.json":
        fail("invalid request_reference")
    if manifest["audit_reference"] != "controlled_query_audit.json":
        fail("invalid audit_reference")
    _hex(manifest["request_sha256"], "request_sha256")
    _hex(manifest["audit_sha256"], "audit_sha256")
    if manifest["evidence_type"] == "REAL_ROS_VERIFIED" and (request_bytes is None or audit_bytes is None):
        fail("REAL_ROS_VERIFIED requires original request/audit bytes")
    proof_fields = ("execution_proof_reference", "execution_proof_sha256")
    proof_declared = any(field in manifest for field in proof_fields)
    if proof_declared != all(field in manifest for field in proof_fields):
        fail("execution proof manifest fields are incomplete")
    if manifest["evidence_type"] == "REAL_ROS_VERIFIED" and not proof_declared:
        fail("REAL_ROS_VERIFIED requires execution proof")
    if proof_declared:
        if execution_proof is None or execution_proof_bytes is None:
            fail("execution proof bytes are required")
        _validate_execution_proof_binding(manifest, execution_proof, execution_proof_bytes)
    elif execution_proof is not None or execution_proof_bytes is not None:
        fail("undeclared execution proof is forbidden")
    if request_bytes is not None and sha_bytes(request_bytes) != manifest["request_sha256"]:
        fail("request SHA-256 mismatch")
    if audit_bytes is not None and sha_bytes(audit_bytes) != manifest["audit_sha256"]:
        fail("audit SHA-256 mismatch")
    if request_bytes is not None and not _same_json(strict_json_bytes(request_bytes, "request evidence"), request):
        fail("request bytes do not match request data")
    if audit_bytes is not None and not _same_json(strict_json_bytes(audit_bytes, "audit evidence"), audit):
        fail("audit bytes do not match audit data")
    for field in ("batch_id", "problem_id", "reference_context_id"):
        if request.get(field) != manifest[field] or audit.get(field) != manifest[field]:
            fail(f"attempt {field} mismatch")
    for field in ("relation_index", "source_node_id", "target_node_id", "query_id", "relation_identity"):
        if request.get(field) != manifest[field] or audit.get(field) != manifest[field]:
            fail(f"attempt {field} mismatch")
    for evidence_name, evidence in (("request", request), ("audit", audit)):
        if evidence.get("c3_attempt_binding_schema") != C3_BINDING_SCHEMA:
            fail(f"attempt {evidence_name} C3 binding schema mismatch")
        if type(evidence.get("attempt_sequence")) is not int or evidence["attempt_sequence"] < 0:
            fail(f"attempt {evidence_name} attempt_sequence is invalid")
        _hex(evidence.get("attempt_id"), f"{evidence_name} attempt_id")
        if evidence["attempt_sequence"] != manifest["attempt_sequence"]:
            fail(f"attempt {evidence_name} attempt_sequence mismatch")
        if evidence["attempt_id"] != manifest["attempt_id"]:
            fail(f"attempt {evidence_name} attempt_id mismatch")
    action = _action_contract(audit)
    status = action["effective_query_status"]
    terminal = action["observed_action_terminal"]
    code = action["observed_planner_error_code"]
    cleanup = action["cleanup_status"]
    boolean_fields = ("timeout_locked", "goal_sent", "goal_accepted", "action_terminal_confirmed",
                      "cancel_requested", "cancel_response_received", "cancel_response_accepted")
    if any(type(action[field]) is not bool for field in boolean_fields):
        fail("attempt action boolean field has invalid type")
    if action["cancel_response_accepted"] and not action["cancel_response_received"]:
        fail("cancel response accepted without response received")
    if action["cancel_response_received"] and not action["cancel_requested"]:
        fail("cancel response received without cancel request")
    if code is not None and type(code) is not int:
        fail("attempt planner error code must be integer or null")
    if type(cleanup) is not int or cleanup not in range(5):
        fail("attempt action enum field has invalid type/value")
    if action["observed_action_terminal"] is not None and type(action["observed_action_terminal"]) is not str:
        fail("attempt observed Action terminal must be string or null")
    if not action["goal_sent"] or not action["goal_accepted"] or not action["action_terminal_confirmed"]:
        fail("attempt Action terminal evidence is incomplete")
    if cleanup in (1, 2, 4): fail(f"attempt cleanup is not confirmed: {cleanup}")
    if status == "SUCCESS":
        if (action["timeout_locked"] or terminal != "SUCCEEDED" or code != 0 or cleanup != 0 or
                action["observed_action_terminal"] is None):
            fail("SUCCESS contradicts raw Action, timeout lock, or cleanup")
    elif status == "NO_VALID_PATH":
        if (action["timeout_locked"] or terminal != "ABORTED" or code != 208 or cleanup != 0 or
                action["observed_action_terminal"] is None):
            fail("NO_VALID_PATH contradicts raw Action or timeout lock")
    elif status == "TIMEOUT":
        if action["timeout_locked"]:
            if cleanup != 3:
                fail("client TIMEOUT requires confirmed cleanup")
            if not action["action_terminal_confirmed"] or action["observed_action_terminal"] is None:
                fail("client TIMEOUT cleanup lacks observed terminal evidence")
        else:
            if terminal != "ABORTED" or code != 207 or cleanup != 0 or action["observed_action_terminal"] is None:
                fail("Planner TIMEOUT contradicts raw Action or cleanup")
    elif status == "CANCELED":
        if action["timeout_locked"] or terminal != "CANCELED": fail("CANCELED contradicts raw Action")
    elif status not in ("ACTION_FAILED", "INVALID_RESULT"):
        fail(f"unsupported effective query status: {status}")
    if manifest["attempt_status"] == "COMMITTED" and status in TERMINAL_RESULTS and not manifest["failure_reason"] and status != "SUCCESS":
        fail("failed committed attempt lacks failure_reason")
    return {"status": "PASS", "attempt_id": manifest["attempt_id"],
            "effective_query_status": status, "evidence_type": manifest["evidence_type"],
            "formal_qualification": "NOT_GRANTED" if manifest["evidence_type"] == "SYNTHETIC_TEST" else "SOURCE_BOUND"}


def build_attempt_manifest(plan: dict[str, Any], relation_index: int, attempt_sequence: int,
                           query_id: int, request: dict[str, Any], audit: dict[str, Any],
                           request_reference: str = "controlled_request.json",
                           audit_reference: str = "controlled_query_audit.json",
                           evidence_type: str = "SYNTHETIC_TEST", attempt_status: str = "COMMITTED",
                           failure_reason: str = "", request_bytes: bytes | None = None,
                           audit_bytes: bytes | None = None,
                           execution_proof: dict[str, Any] | None = None,
                           execution_proof_bytes: bytes | None = None) -> dict[str, Any]:
    identity = attempt_identity(plan, relation_index, attempt_sequence, 1, query_id)
    if evidence_type == "REAL_ROS_VERIFIED" and (request_bytes is None or audit_bytes is None):
        fail("REAL_ROS_VERIFIED requires original request/audit bytes")
    request_bytes = evidence_json_bytes(request) if request_bytes is None else request_bytes
    audit_bytes = evidence_json_bytes(audit) if audit_bytes is None else audit_bytes
    if not _same_json(strict_json_bytes(request_bytes, "request evidence"), request):
        fail("request bytes do not match request data")
    if not _same_json(strict_json_bytes(audit_bytes, "audit evidence"), audit):
        fail("audit bytes do not match audit data")
    manifest = {**identity, "request_reference": request_reference, "request_sha256": sha_bytes(request_bytes),
                "audit_reference": audit_reference, "audit_sha256": sha_bytes(audit_bytes),
                "evidence_type": evidence_type, "attempt_status": attempt_status,
                "failure_reason": failure_reason}
    if execution_proof is not None or execution_proof_bytes is not None:
        if execution_proof is None or execution_proof_bytes is None:
            fail("execution proof data is incomplete")
        manifest.update({"execution_proof_reference": "execution_proof.json",
                         "execution_proof_sha256": sha_bytes(execution_proof_bytes)})
    validate_attempt_contract(manifest, request, audit, request_bytes, audit_bytes,
                              execution_proof, execution_proof_bytes)
    return manifest


def _batch_manifest_path(batch_dir: Path) -> Path:
    return batch_dir / "batch_manifest.json"


def publish_batch(plan: dict[str, Any], parent: Path) -> Path:
    validate_batch_plan(plan)
    parent = Path(parent).resolve(); parent.mkdir(parents=True, exist_ok=True)
    target = parent / f"batch_{plan['batch_id']}"
    stage = Path(tempfile.mkdtemp(prefix=f".batch_{plan['batch_id']}.", dir=parent))
    try:
        write_json(stage / "batch_manifest.json", plan)
        (stage / "attempts").mkdir()
        ledger = stage / "batch_ledger.jsonl"
        event = {"event_sequence": 0, "batch_id": plan["batch_id"], "event_type": "BATCH_CREATED"}
        ledger.write_bytes(c1.encoded(c1.canonical(event)) + b"\n")
        with ledger.open("rb") as stream: os.fsync(stream.fileno())
        fsync_dir(stage / "attempts"); fsync_dir(stage)
        rename_noreplace(stage, target); fsync_dir(parent)
        validate_batch(target)
        return target
    finally:
        if stage.exists(): shutil.rmtree(stage)


def _load_events(batch_dir: Path) -> list[dict[str, Any]]:
    path = batch_dir / "batch_ledger.jsonl"
    if not path.is_file() or path.is_symlink(): fail("batch ledger is missing or unsafe")
    events = []
    for line_number, line in enumerate(path.read_bytes().splitlines(), 1):
        try:
            event = json.loads(line.decode("utf-8"), parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        except Exception as error: fail(f"invalid ledger record {line_number}: {error}")
        if not isinstance(event, dict): fail(f"ledger record {line_number} is not an object")
        events.append(event)
    return events


def append_event(batch_dir: Path, event_type: str, attempt_id: str | None = None,
                 relation_identity: str | None = None) -> dict[str, Any]:
    batch_dir = Path(batch_dir).resolve(); plan = strict_json(batch_dir / "batch_manifest.json")
    validate_batch_plan(plan)
    if event_type not in EVENTS or event_type == "BATCH_CREATED": fail("invalid appended batch event")
    events = _load_events(batch_dir)
    state = replay_events(plan, events)
    if state["completed"]:
        fail("BATCH_ALREADY_COMPLETED")
    if state["stopped"] and event_type != "BATCH_COMPLETED":
        fail("BATCH_ALREADY_STOPPED")
    published = _published_attempt_ids(batch_dir)
    committed = {key for key, value in state["by_attempt"].items() if value == "COMMITTED"}
    orphan = published - committed
    if orphan and event_type != "ATTEMPT_COMMITTED":
        fail("RECOVERY_REQUIRED: published attempt lacks ledger commit")
    if event_type == "ATTEMPT_COMMITTED" and orphan and orphan != {attempt_id}:
        fail("RECOVERY_REQUIRED: commit does not uniquely match published attempt")
    if event_type == "QUERY_INTENT":
        if (not isinstance(relation_identity, str) or
                relation_identity not in {x["relation_identity"] for x in plan["ordered_relations"]} or
                not attempt_id):
            fail("QUERY_INTENT has unknown relation_identity or attempt_id")
        if state["by_relation"].get(relation_identity) != "NOT_QUERIED": fail("duplicate or late QUERY_INTENT")
        if attempt_id in state["by_attempt"]: fail("duplicate QUERY_INTENT attempt_id")
        if any(value == "IN_FLIGHT" for value in state["by_relation"].values()):
            fail("SINGLE_IN_FLIGHT_VIOLATION")
        relation = next(item for item in plan["ordered_relations"]
                        if item["relation_identity"] == relation_identity)
        expected = attempt_identity(plan, relation["relation_index"], relation["planned_sequence"])
        if attempt_id != expected["attempt_id"]:
            fail("QUERY_INTENT attempt_id is not canonical for planned relation")
    if event_type == "QUERY_SUBMISSION_OBSERVED":
        if state["by_attempt"].get(attempt_id) != "IN_FLIGHT": fail("submission observed without QUERY_INTENT")
        if attempt_id in state["submission_observed"]:
            fail("duplicate QUERY_SUBMISSION_OBSERVED")
    if event_type == "ATTEMPT_COMMITTED":
        if not attempt_id or not relation_identity or state["by_relation"].get(relation_identity) != "IN_FLIGHT":
            fail("attempt committed without in-flight relation")
        if attempt_id not in state["submission_observed"]:
            fail("attempt committed without QUERY_SUBMISSION_OBSERVED")
        if not (batch_dir / "attempts" / attempt_id / "attempt_manifest.json").is_file():
            fail("attempt committed event references missing attempt")
        if state["attempt_relations"].get(attempt_id) != relation_identity:
            fail("attempt committed relation does not match QUERY_INTENT")
    if event_type == "BATCH_COMPLETED" and state["recovery_required"]:
        fail("cannot complete batch while recovery is required")
    if event_type == "BATCH_COMPLETED" and not state["stopped"]:
        fail("BATCH_COMPLETED requires BATCH_STOPPED")
    if event_type == "BATCH_COMPLETED" and any(
            value != "COMMITTED" for value in state["by_relation"].values()):
        fail("BATCH_COMPLETED requires all planned relations COMMITTED")
    if event_type == "BATCH_STOPPED" and state["stopped"]: fail("duplicate BATCH_STOPPED")
    if event_type == "BATCH_COMPLETED" and state["completed"]: fail("duplicate BATCH_COMPLETED")
    event = {"event_sequence": len(events), "batch_id": plan["batch_id"], "event_type": event_type}
    if attempt_id is not None: event["attempt_id"] = attempt_id
    if relation_identity is not None: event["relation_identity"] = relation_identity
    with (batch_dir / "batch_ledger.jsonl").open("ab") as stream:
        stream.write(c1.encoded(c1.canonical(event)) + b"\n"); stream.flush(); os.fsync(stream.fileno())
    fsync_dir(batch_dir)
    return event


def publish_attempt(batch_dir: Path, manifest: dict[str, Any], request: dict[str, Any], audit: dict[str, Any],
                    request_bytes: bytes | None = None, audit_bytes: bytes | None = None,
                    execution_proof: dict[str, Any] | None = None,
                    execution_proof_bytes: bytes | None = None) -> Path:
    batch_dir = Path(batch_dir).resolve(); plan = strict_json(batch_dir / "batch_manifest.json"); validate_batch_plan(plan)
    if (manifest.get("batch_id") != plan["batch_id"] or manifest.get("problem_id") != plan["problem_id"] or
            manifest.get("reference_context_id") != plan["reference_context_id"]):
        fail("attempt batch source identity mismatch")
    relation = _relation(plan, manifest["relation_index"])
    expected_identity = attempt_identity(plan, manifest["relation_index"], manifest["attempt_sequence"],
                                         manifest["attempt_number"], manifest["query_id"])
    if (manifest["relation_identity"] != relation["relation_identity"] or
            manifest["source_node_id"] != relation["source_node_id"] or
            manifest["target_node_id"] != relation["target_node_id"] or
            manifest["attempt_sequence"] != relation["planned_sequence"] or
            manifest["query_id"] != relation["planned_sequence"] + 1 or
            manifest["attempt_id"] != expected_identity["attempt_id"]):
        fail("attempt manifest does not match batch relation identity")
    if manifest["evidence_type"] == "REAL_ROS_VERIFIED" and (request_bytes is None or audit_bytes is None):
        fail("REAL_ROS_VERIFIED requires original request/audit bytes")
    request_bytes = evidence_json_bytes(request) if request_bytes is None else request_bytes
    audit_bytes = evidence_json_bytes(audit) if audit_bytes is None else audit_bytes
    if not _same_json(strict_json_bytes(request_bytes, "request evidence"), request):
        fail("request bytes do not match request data")
    if not _same_json(strict_json_bytes(audit_bytes, "audit evidence"), audit):
        fail("audit bytes do not match audit data")
    validate_attempt_contract(manifest, request, audit, request_bytes, audit_bytes,
                              execution_proof, execution_proof_bytes)
    target = batch_dir / "attempts" / manifest["attempt_id"]
    if target.exists() or target.is_symlink():
        fail(f"immutable target already exists: {target}")
    events = _load_events(batch_dir)
    state = replay_events(plan, events)
    published = _published_attempt_ids(batch_dir)
    committed = {key for key, value in state["by_attempt"].items() if value == "COMMITTED"}
    if published - committed:
        fail("RECOVERY_REQUIRED: published attempt lacks ledger commit")
    if state["stopped"] or state["completed"]:
        fail("batch is terminal; attempt publication is forbidden")
    if (state["by_attempt"].get(manifest["attempt_id"]) != "IN_FLIGHT" or
            state["attempt_relations"].get(manifest["attempt_id"]) != manifest["relation_identity"]):
        fail("attempt publication requires matching QUERY_INTENT")
    if manifest["attempt_id"] not in state["submission_observed"]:
        fail("attempt publication requires QUERY_SUBMISSION_OBSERVED")
    stage = Path(tempfile.mkdtemp(prefix=f".{manifest['attempt_id']}.", dir=batch_dir / "attempts"))
    try:
        write_json(stage / "attempt_manifest.json", manifest)
        (stage / "controlled_request.json").write_bytes(request_bytes)
        with (stage / "controlled_request.json").open("rb") as stream: os.fsync(stream.fileno())
        (stage / "controlled_query_audit.json").write_bytes(audit_bytes)
        with (stage / "controlled_query_audit.json").open("rb") as stream: os.fsync(stream.fileno())
        if execution_proof_bytes is not None:
            (stage / "execution_proof.json").write_bytes(execution_proof_bytes)
            with (stage / "execution_proof.json").open("rb") as stream: os.fsync(stream.fileno())
        fsync_dir(stage); rename_noreplace(stage, target); fsync_dir(batch_dir / "attempts")
        if (sha_bytes((target / "controlled_request.json").read_bytes()) != manifest["request_sha256"] or
                sha_bytes((target / "controlled_query_audit.json").read_bytes()) != manifest["audit_sha256"]):
            fail("published evidence SHA-256 mismatch")
        if (execution_proof_bytes is not None and
                sha_bytes((target / "execution_proof.json").read_bytes()) !=
                manifest["execution_proof_sha256"]):
            fail("published execution proof SHA-256 mismatch")
        append_event(batch_dir, "ATTEMPT_COMMITTED", manifest["attempt_id"], manifest["relation_identity"])
        return target
    finally:
        if stage.exists(): shutil.rmtree(stage)


def replay_events(plan: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    validate_batch_plan(plan)
    if not events or events[0].get("event_type") != "BATCH_CREATED": fail("ledger must begin with BATCH_CREATED")
    states = {item["relation_identity"]: "NOT_QUERIED" for item in plan["ordered_relations"]}
    by_attempt: dict[str, str] = {}; attempt_relations: dict[str, str] = {}
    seen_attempts: set[str] = set(); submitted: set[str] = set()
    stopped = completed = False; recovery = False
    for expected_sequence, event in enumerate(events):
        if event.get("event_sequence") != expected_sequence or event.get("batch_id") != plan["batch_id"]:
            fail("ledger event sequence or batch identity mismatch")
        event_type = event.get("event_type")
        if event_type not in EVENTS: fail(f"unknown ledger event type: {event_type}")
        if expected_sequence == 0:
            if event_type != "BATCH_CREATED" or event.get("attempt_id") is not None or event.get("relation_identity") is not None:
                fail("invalid BATCH_CREATED")
            continue
        if completed:
            fail("BATCH_ALREADY_COMPLETED")
        if stopped and event_type != "BATCH_COMPLETED":
            fail("BATCH_ALREADY_STOPPED")
        if event_type == "BATCH_CREATED":
            fail("BATCH_CREATED may only appear as the first ledger event")
        relation = event.get("relation_identity"); attempt = event.get("attempt_id")
        if event_type == "QUERY_INTENT":
            if relation not in states or states[relation] != "NOT_QUERIED" or not attempt or attempt in by_attempt:
                fail("duplicate or invalid QUERY_INTENT")
            if any(value == "IN_FLIGHT" for value in states.values()):
                fail("SINGLE_IN_FLIGHT_VIOLATION")
            planned = next(item for item in plan["ordered_relations"] if item["relation_identity"] == relation)
            canonical = attempt_identity(plan, planned["relation_index"], planned["planned_sequence"])
            if attempt != canonical["attempt_id"]:
                fail("QUERY_INTENT attempt_id is not canonical for planned relation")
            states[relation] = "IN_FLIGHT"
            by_attempt[attempt] = "IN_FLIGHT"
            attempt_relations[attempt] = relation
        elif event_type == "QUERY_SUBMISSION_OBSERVED":
            if not attempt or by_attempt.get(attempt) != "IN_FLIGHT": fail("invalid QUERY_SUBMISSION_OBSERVED")
            if attempt in submitted: fail("duplicate QUERY_SUBMISSION_OBSERVED")
            if relation is not None: fail("invalid QUERY_SUBMISSION_OBSERVED relation_identity")
            submitted.add(attempt)
        elif event_type == "ATTEMPT_COMMITTED":
            if (not attempt or not relation or states.get(relation) != "IN_FLIGHT" or
                    by_attempt.get(attempt) != "IN_FLIGHT" or attempt_relations.get(attempt) != relation or
                    attempt in seen_attempts or attempt not in submitted):
                fail("invalid or duplicate ATTEMPT_COMMITTED")
            states[relation] = "COMMITTED"; by_attempt[attempt] = "COMMITTED"; seen_attempts.add(attempt)
        elif event_type == "BATCH_STOPPED":
            if stopped or relation is not None or attempt is not None: fail("invalid BATCH_STOPPED")
            stopped = True
            for identity, value in states.items():
                if value == "IN_FLIGHT": states[identity] = "RECOVERY_REQUIRED"; recovery = True
                elif value == "NOT_QUERIED": states[identity] = "NOT_QUERIED"
        elif event_type == "BATCH_COMPLETED":
            if (completed or not stopped or relation is not None or attempt is not None or recovery or
                    any(value != "COMMITTED" for value in states.values())):
                fail("BATCH_COMPLETED requires all planned relations COMMITTED")
            completed = True
    recovery = recovery or any(value == "IN_FLIGHT" for value in states.values())
    return {"by_relation": states, "by_attempt": by_attempt, "attempt_relations": attempt_relations,
            "submission_observed": submitted, "stopped": stopped,
            "completed": completed, "recovery_required": recovery}


def _published_attempt_ids(batch_dir: Path) -> set[str]:
    attempts_dir = batch_dir / "attempts"
    if not attempts_dir.is_dir() or attempts_dir.is_symlink():
        fail("attempts directory is missing or unsafe")
    result: set[str] = set()
    for path in attempts_dir.iterdir():
        if path.is_symlink() or not path.is_dir():
            fail(f"unsafe or unknown attempt entry: {path.name}")
        result.add(path.name)
    return result


def validate_batch(batch_dir: Path) -> dict[str, Any]:
    batch_dir = Path(batch_dir).resolve()
    if not batch_dir.is_dir() or batch_dir.is_symlink(): fail("batch directory is missing or unsafe")
    plan = strict_json(batch_dir / "batch_manifest.json"); validate_batch_plan(plan)
    events = _load_events(batch_dir); state = replay_events(plan, events)
    attempts_dir = batch_dir / "attempts"
    if not attempts_dir.is_dir() or attempts_dir.is_symlink(): fail("attempts directory is missing or unsafe")
    committed_dirs = _published_attempt_ids(batch_dir)
    committed_ids = {attempt_id for attempt_id, value in state["by_attempt"].items() if value == "COMMITTED"}
    missing = committed_ids - committed_dirs
    if missing: fail(f"committed ledger attempts are missing directories: {sorted(missing)}")
    orphan_ids = committed_dirs - committed_ids
    query_ids: set[int] = set(); sequences: set[int] = set()
    for attempt_id in committed_dirs:
        attempt_dir = attempts_dir / attempt_id
        manifest_path = attempts_dir / attempt_id / "attempt_manifest.json"
        if not manifest_path.is_file() or manifest_path.is_symlink():
            fail("attempt manifest is missing or unsafe")
        manifest = strict_json(manifest_path)
        declared_names = {"attempt_manifest.json", "controlled_request.json",
                          "controlled_query_audit.json"}
        if "execution_proof_reference" in manifest:
            declared_names.add("execution_proof.json")
        actual_names = {entry.name for entry in attempt_dir.iterdir()}
        if actual_names != declared_names:
            fail("attempt file set does not match declared immutable evidence")
        if (manifest.get("batch_id") != plan["batch_id"] or manifest.get("problem_id") != plan["problem_id"] or
                manifest.get("reference_context_id") != plan["reference_context_id"]):
            fail("attempt does not match batch source identities")
        if (manifest.get("request_reference") != "controlled_request.json" or
                manifest.get("audit_reference") != "controlled_query_audit.json"):
            fail("attempt evidence reference does not match schema")
        request_path = attempts_dir / attempt_id / manifest["request_reference"]
        audit_path = attempts_dir / attempt_id / manifest["audit_reference"]
        if (not request_path.is_file() or request_path.is_symlink() or
                not audit_path.is_file() or audit_path.is_symlink()):
            fail("attempt evidence file is missing or unsafe")
        request_bytes = request_path.read_bytes(); audit_bytes = audit_path.read_bytes()
        proof = proof_bytes = None
        if "execution_proof_reference" in manifest:
            if manifest["execution_proof_reference"] != "execution_proof.json":
                fail("attempt execution proof reference does not match schema")
            proof_path = attempts_dir / attempt_id / "execution_proof.json"
            if not proof_path.is_file() or proof_path.is_symlink():
                fail("attempt execution proof is missing or unsafe")
            proof_bytes = proof_path.read_bytes()
            proof = strict_json_bytes(proof_bytes, "attempt execution proof")
        elif ((attempts_dir / attempt_id / "execution_proof.json").exists() or
              (attempts_dir / attempt_id / "execution_proof.json").is_symlink()):
            fail("undeclared execution proof file")
        validate_attempt_contract(manifest, strict_json(request_path), strict_json(audit_path),
                                  request_bytes, audit_bytes, proof, proof_bytes)
        expected_identity = attempt_identity(plan, manifest["relation_index"], manifest["attempt_sequence"],
                                             manifest["attempt_number"], manifest["query_id"])
        relation = _relation(plan, manifest["relation_index"])
        if (manifest.get("attempt_id") != attempt_id or manifest.get("attempt_id") != expected_identity["attempt_id"] or
                manifest.get("relation_identity") != relation["relation_identity"] or
                manifest.get("source_node_id") != relation["source_node_id"] or
                manifest.get("target_node_id") != relation["target_node_id"] or
                manifest.get("attempt_sequence") != relation["planned_sequence"] or
                manifest.get("query_id") != relation["planned_sequence"] + 1):
            fail("attempt directory/name identity mismatch")
        ledger_relation = state["attempt_relations"].get(attempt_id)
        if ledger_relation != manifest["relation_identity"]:
            fail("ledger relation identity does not match attempt manifest")
        if attempt_id in orphan_ids:
            if (state["by_attempt"].get(attempt_id) != "IN_FLIGHT" or
                    attempt_id not in state["submission_observed"]):
                fail("unknown published attempt is not bound to submitted in-flight intent")
        if manifest["query_id"] in query_ids: fail("duplicate query_id in batch attempts")
        if manifest["attempt_sequence"] in sequences: fail("duplicate attempt_sequence in batch attempts")
        query_ids.add(manifest["query_id"]); sequences.add(manifest["attempt_sequence"])
    recovery_required = state["recovery_required"] or bool(orphan_ids)
    relation_states = dict(state["by_relation"])
    for attempt_id in orphan_ids:
        relation_states[state["attempt_relations"][attempt_id]] = "RECOVERY_REQUIRED"
    return {"status": "RECOVERY_REQUIRED" if recovery_required else "PASS",
            "batch_id": plan["batch_id"], "relation_states": relation_states,
            "recovery_required": recovery_required, "orphan_published_attempt_ids": sorted(orphan_ids),
            "completed": state["completed"],
            "committed_attempt_count": len(committed_ids)}
