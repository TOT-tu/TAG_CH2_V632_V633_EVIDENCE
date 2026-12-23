"""Offline C3 M² coordinator; it dispatches only through an injected runner."""
from __future__ import annotations

from dataclasses import dataclass
import errno
import fcntl
import os
from pathlib import Path
import stat
import time
from typing import Protocol

import batch_attempt_contract as contract
from batch_attempt_contract import ContractError
from c3_controlled_request_adapter import (adapt_controlled_request,
    build_frozen_controlled_request, validate_c3_bound_request)
from c3_evidence_qualification import (EvidenceQualificationError,
    submission_observed, validate_safety_evidence)
from c3_execution_proof import (build_verified_execution_proof,
    validate_verified_execution_proof)


class CoordinatorError(RuntimeError):
    def __init__(self, category: str, detail: str):
        super().__init__(f"{category}: {detail}")
        self.category = category


@dataclass(frozen=True)
class RunnerResult:
    returncode: int
    audit_path: Path
    execution_observation: object | None = None


class ControlledQueryRunner(Protocol):
    def run(self, request_path: Path, audit_path: Path, context_dir: Path) -> RunnerResult: ...


def _ordinary_bytes(value: dict) -> bytes:
    return contract.evidence_json_bytes(value)


class C3BatchCoordinator:
    """Single-writer, no-resume coordinator for one newly published batch."""

    def __init__(self, problem_dir: Path, context_dir: Path, batch_dir: Path,
                 runner: ControlledQueryRunner, deadline_s: float | None = None):
        self.problem_dir = Path(problem_dir).resolve()
        self.context_dir = Path(context_dir).resolve()
        self.batch_dir = Path(batch_dir).resolve()
        self.runner = runner
        if deadline_s is not None and (not isinstance(deadline_s, (int, float)) or deadline_s <= 0):
            raise CoordinatorError("INVALID_BATCH_DEADLINE", repr(deadline_s))
        self.deadline_s = float(deadline_s) if deadline_s is not None else None
        self.runner_invocation_count = 0
        self.plan = contract.strict_json(self.batch_dir / "batch_manifest.json")
        contract.validate_batch_plan(self.plan, self.problem_dir, self.context_dir)
        self._lock_fd: int | None = None

    @classmethod
    def create_new(cls, problem_dir: Path, context_dir: Path, batches_root: Path,
                   runner: ControlledQueryRunner, batch_id: str | None = None,
                   deadline_s: float | None = None) -> "C3BatchCoordinator":
        plan = contract.create_batch_plan(problem_dir, context_dir, batch_id)
        root = Path(batches_root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        target = root / f"batch_{plan['batch_id']}"
        if target.exists() or target.is_symlink():
            raise CoordinatorError("BATCH_ALREADY_EXISTS", str(target))
        batch_dir = contract.publish_batch(plan, root)
        return cls(problem_dir, context_dir, batch_dir, runner, deadline_s=deadline_s)

    def _acquire_lock(self) -> None:
        path = self.batch_dir / "batch_run.lock"
        if path.is_symlink():
            raise CoordinatorError("UNSAFE_BATCH_LOCK", "lock file is a symbolic link")
        flags = os.O_CREAT | os.O_RDWR | os.O_CLOEXEC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(path, flags, 0o600)
        except OSError as error:
            category = "UNSAFE_BATCH_LOCK" if error.errno == errno.ELOOP else "BATCH_LOCK_OPEN_FAILED"
            raise CoordinatorError(category, str(error)) from error
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise CoordinatorError("UNSAFE_BATCH_LOCK", "lock is not a regular file")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            os.close(fd)
            raise CoordinatorError("BATCH_LOCK_BUSY", str(path)) from error
        except Exception:
            os.close(fd)
            raise
        self._lock_fd = fd

    def _release_lock(self) -> None:
        if self._lock_fd is not None:
            fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            os.close(self._lock_fd)
            self._lock_fd = None

    def _require_fresh_batch(self) -> None:
        events = contract._load_events(self.batch_dir)
        state = contract.replay_events(self.plan, events)
        result = contract.validate_batch(self.batch_dir)
        if (len(events) != 1 or state["stopped"] or state["completed"] or
                state["recovery_required"] or result["committed_attempt_count"] != 0):
            raise CoordinatorError("BATCH_NOT_FRESH", "automatic resume or retry is forbidden")

    def _work_directory(self, attempt_id: str) -> Path:
        work_root = self.batch_dir / "work"
        if work_root.is_symlink():
            raise CoordinatorError("UNSAFE_WORK_DIRECTORY", str(work_root))
        if not work_root.exists():
            work_root.mkdir(mode=0o700)
            contract.fsync_dir(self.batch_dir)
        target = work_root / attempt_id
        try:
            target.mkdir(mode=0o700)
        except FileExistsError as error:
            raise CoordinatorError("ATTEMPT_WORK_EXISTS", str(target)) from error
        contract.fsync_dir(work_root)
        return target

    def _persist_request(self, work: Path, request: dict) -> tuple[Path, bytes, str]:
        path = work / "controlled_request.json"
        payload = _ordinary_bytes(request)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(path, flags, 0o600)
        try:
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(payload); stream.flush(); os.fsync(stream.fileno())
        finally:
            os.close(fd)
        contract.fsync_dir(work)
        observed = path.read_bytes()
        if observed != payload:
            raise CoordinatorError("REQUEST_PERSISTENCE_MISMATCH", str(path))
        return path, observed, contract.sha_bytes(observed)

    def _after_request_persisted(self, request_path: Path) -> None:
        """Test seam executed before QUERY_INTENT; production does nothing."""

    def _read_and_validate_request(self, path: Path, expected_sha: str,
                                   relation_index: int) -> tuple[dict, bytes]:
        if not path.is_file() or path.is_symlink():
            raise CoordinatorError("REQUEST_EVIDENCE_UNSAFE", str(path))
        payload = path.read_bytes()
        if contract.sha_bytes(payload) != expected_sha:
            raise CoordinatorError("REQUEST_SHA_CHANGED", str(path))
        request = contract.strict_json_bytes(payload, "persisted C3 request")
        validate_c3_bound_request(
            self.plan, request, self.problem_dir, self.context_dir)
        return request, payload

    def _pre_runner_gate(self, request_path: Path, request_sha: str,
                         relation: dict, attempt_id: str) -> tuple[dict, bytes]:
        request, payload = self._read_and_validate_request(
            request_path, request_sha, relation["relation_index"])
        events = contract._load_events(self.batch_dir)
        state = contract.replay_events(self.plan, events)
        # replay_events conservatively labels any open intent as recovery.  Here
        # the lock owner is still in the same controlled call, so the exact
        # single in-flight identity is the admissible transient state.
        if (state["stopped"] or state["completed"] or
                state["by_attempt"].get(attempt_id) != "IN_FLIGHT" or
                state["attempt_relations"].get(attempt_id) != relation["relation_identity"] or
                sum(value == "IN_FLIGHT" for value in state["by_relation"].values()) != 1):
            raise CoordinatorError("PRE_RUN_LEDGER_GATE_FAILED", attempt_id)
        return request, payload

    @staticmethod
    def _submission_observed(audit: dict) -> bool:
        return submission_observed(audit)

    @staticmethod
    def _validate_safety_evidence(audit: dict) -> None:
        try:
            validate_safety_evidence(audit)
        except EvidenceQualificationError as error:
            raise CoordinatorError(error.category, str(error)) from error

    def _run_relation(self, relation: dict) -> None:
        relation_index = relation["relation_index"]
        sequence = relation["planned_sequence"]
        identity = contract.attempt_identity(self.plan, relation_index, sequence, 1, sequence + 1)
        work = self._work_directory(identity["attempt_id"])
        base = build_frozen_controlled_request(
            self.plan, relation_index, self.problem_dir, self.context_dir)
        request = adapt_controlled_request(
            self.plan, base, relation_index, self.problem_dir, self.context_dir)
        request_path, request_bytes, request_sha = self._persist_request(work, request)
        self._after_request_persisted(request_path)
        request, request_bytes = self._read_and_validate_request(
            request_path, request_sha, relation_index)
        contract.append_event(
            self.batch_dir, "QUERY_INTENT", identity["attempt_id"], relation["relation_identity"])
        request, request_bytes = self._pre_runner_gate(
            request_path, request_sha, relation, identity["attempt_id"])
        audit_path = work / "controlled_query_audit.json"
        self.runner_invocation_count += 1
        result = self.runner.run(request_path, audit_path, self.context_dir)
        if not isinstance(result, RunnerResult):
            raise CoordinatorError("RUNNER_RESULT_INVALID", repr(result))
        if result.audit_path.resolve() != audit_path.resolve():
            raise CoordinatorError("RUNNER_AUDIT_PATH_MISMATCH", str(result.audit_path))
        if not audit_path.is_file() or audit_path.is_symlink():
            raise CoordinatorError("AUDIT_MISSING_OR_UNSAFE", str(audit_path))
        request, request_bytes = self._read_and_validate_request(
            request_path, request_sha, relation_index)
        audit_bytes = audit_path.read_bytes()
        audit = contract.strict_json_bytes(audit_bytes, "runner audit")
        submission_observed = self._submission_observed(audit)
        if submission_observed:
            contract.append_event(self.batch_dir, "QUERY_SUBMISSION_OBSERVED", identity["attempt_id"])
        if result.returncode != 0:
            raise CoordinatorError("RUNNER_FAILED", f"returncode={result.returncode}")
        if not submission_observed:
            raise CoordinatorError("SUBMISSION_NOT_OBSERVED", identity["attempt_id"])
        self._validate_safety_evidence(audit)
        status = audit["action"]["effective_query_status"]
        execution_proof = None
        execution_proof_bytes = None
        evidence_type = "SYNTHETIC_TEST"
        observation = result.execution_observation
        if observation is not None:
            # Deferred import avoids a module cycle.  Only the project-owned
            # adapter may present an execution observation; arbitrary runner
            # strings, booleans, or dictionaries never select the real path.
            from c3_real_controlled_runner import C3RealControlledQueryRunner
            if type(self.runner) is not C3RealControlledQueryRunner:
                raise CoordinatorError(
                    "EXECUTION_SOURCE_UNVERIFIED", type(self.runner).__name__)
            try:
                execution_proof = build_verified_execution_proof(
                    self.plan, request_path, audit_path, self.problem_dir,
                    self.context_dir, observation)
                execution_proof_bytes = contract.evidence_json_bytes(execution_proof)
                validate_verified_execution_proof(
                    execution_proof, self.plan, request_bytes, audit_bytes,
                    self.problem_dir, self.context_dir, observation)
            except ContractError as error:
                raise CoordinatorError("RUNTIME_EVIDENCE_INCOMPLETE", str(error)) from error
            evidence_type = "REAL_ROS_VERIFIED"
        else:
            from c3_real_controlled_runner import C3RealControlledQueryRunner
            if type(self.runner) is C3RealControlledQueryRunner:
                raise CoordinatorError("PROOF_MISSING", identity["attempt_id"])
        try:
            manifest = contract.build_attempt_manifest(
                self.plan, relation_index, sequence, sequence + 1, request, audit,
                evidence_type=evidence_type, failure_reason="" if status == "SUCCESS" else status,
                request_bytes=request_bytes, audit_bytes=audit_bytes,
                execution_proof=execution_proof,
                execution_proof_bytes=execution_proof_bytes)
        except ContractError as error:
            raise CoordinatorError("ATTEMPT_CONTRACT_INVALID", str(error)) from error
        try:
            contract.publish_attempt(
                self.batch_dir, manifest, request, audit, request_bytes, audit_bytes,
                execution_proof, execution_proof_bytes)
        except ContractError as error:
            raise CoordinatorError("ATTEMPT_PUBLISH_FAILED", str(error)) from error
        validation = contract.validate_batch(self.batch_dir)
        if (validation["status"] != "PASS" or validation["recovery_required"] or
                validation["committed_attempt_count"] != sequence + 1):
            raise CoordinatorError("POST_COMMIT_BATCH_INVALID", repr(validation))

    def _safe_stop(self) -> str | None:
        try:
            events = contract._load_events(self.batch_dir)
            state = contract.replay_events(self.plan, events)
            if not state["stopped"] and not state["completed"]:
                contract.append_event(self.batch_dir, "BATCH_STOPPED")
            return None
        except Exception as error:  # preserve the original failure and persisted evidence
            return str(error)

    def run(self, max_relations: int | None = None) -> dict:
        legal_count = self.plan["legal_relation_count"]
        if (max_relations is not None and
                (type(max_relations) is not int or max_relations < 1 or
                 max_relations > legal_count)):
            raise CoordinatorError(
                "INVALID_RELATION_LIMIT", f"max_relations={max_relations!r}, legal={legal_count}")
        relation_limit = legal_count if max_relations is None else max_relations
        self._acquire_lock()
        try:
            self._require_fresh_batch()
            started = time.monotonic()
            deadline_exhausted = False
            for relation in self.plan["ordered_relations"][:relation_limit]:
                if self.deadline_s is not None and time.monotonic() - started >= self.deadline_s:
                    deadline_exhausted = True
                    break
                self._run_relation(relation)
            contract.append_event(self.batch_dir, "BATCH_STOPPED")
            executed = contract.validate_batch(self.batch_dir)["committed_attempt_count"]
            if not deadline_exhausted and executed == legal_count and relation_limit == legal_count:
                contract.append_event(self.batch_dir, "BATCH_COMPLETED")
            result = contract.validate_batch(self.batch_dir)
            expected_completed = (not deadline_exhausted and relation_limit == legal_count)
            if (result["status"] != "PASS" or result["recovery_required"] or
                    result["committed_attempt_count"] != executed or
                    result["completed"] != expected_completed):
                raise CoordinatorError("FINAL_BATCH_INVALID", repr(result))
            result["deadline_s"] = self.deadline_s
            result["deadline_exhausted"] = deadline_exhausted
            return result
        except CoordinatorError as error:
            stop_error = self._safe_stop()
            if stop_error:
                error.stop_error = stop_error
            raise
        except Exception as error:
            stop_error = self._safe_stop()
            detail = str(error) + ("; stop_error=" + stop_error if stop_error else "")
            raise CoordinatorError("COORDINATOR_FAILURE", detail) from error
        finally:
            self._release_lock()
