"""Adapter from the C3 coordinator to one already-owned C2 planner environment.

This module never starts a planner, allocates an identity, edits evidence, or
grants REAL_ROS_VERIFIED.  The environment performs the bounded subprocess
execution and implementation checks.
"""
from __future__ import annotations

from pathlib import Path

import batch_attempt_contract as contract
from c3_batch_coordinator import RunnerResult


class C3RealControlledQueryRunner:
    def __init__(self, environment, executable: Path, deployment_image_id: str,
                 outer_timeout: float = 90.0):
        self.environment = environment
        self.executable = Path(executable)
        self.outer_timeout = outer_timeout
        self.deployment_image_id = deployment_image_id
        self.last_execution = None

    @staticmethod
    def _batch_plan_path(request_path: Path) -> Path:
        request_path = Path(request_path).resolve()
        if (request_path.name != "controlled_request.json" or
                request_path.parent.parent.name != "work"):
            raise RuntimeError("C3_REQUEST_LOCATION_INVALID")
        plan_path = request_path.parents[2] / "batch_manifest.json"
        if not plan_path.is_file() or plan_path.is_symlink():
            raise RuntimeError("C3_BATCH_PLAN_MISSING")
        return plan_path

    def run(self, request_path: Path, audit_path: Path, context_dir: Path) -> RunnerResult:
        request_path = Path(request_path)
        audit_path = Path(audit_path)
        request_before = request_path.read_bytes()
        request = contract.strict_json_bytes(request_before, "real runner request")
        plan = contract.strict_json(self._batch_plan_path(request_path))
        if request.get("batch_id") != plan.get("batch_id"):
            raise RuntimeError("C3_BATCH_IDENTITY_MISMATCH")
        execution = self.environment.run_prebound_controlled_query(
            context_dir=context_dir,
            request_path=request_path,
            audit_path=audit_path,
            executable=self.executable,
            plan=plan,
            outer_timeout=self.outer_timeout,
            deployment_image_id=self.deployment_image_id,
        )
        if request_path.read_bytes() != request_before:
            raise RuntimeError("C3_REQUEST_BYTES_CHANGED")
        if execution.audit_path.resolve() != audit_path.resolve():
            raise RuntimeError("C3_AUDIT_PATH_CHANGED")
        self.last_execution = execution
        return RunnerResult(execution.returncode, execution.audit_path, execution)
