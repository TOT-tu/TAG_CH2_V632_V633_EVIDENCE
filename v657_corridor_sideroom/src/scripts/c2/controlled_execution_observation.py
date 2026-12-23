"""Immutable evidence returned by one prebound controlled-query invocation."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PreboundQueryExecution:
    returncode: int
    audit_path: Path
    log_path: Path
    qualification_path: Path
    request_path: Path
    probe_path: Path
    execution_status: str
    request_sha256: str
    probe_sha256: str
    reference_context_id: str
    planner_configuration_identity: str
    planner_implementation_identity: str
    docker_image_id: str
    deployment_image_id: str
    runtime_configuration_checked: bool = True
    instance_ownership_checked: bool = True
    context_implementation_matched: bool = True
