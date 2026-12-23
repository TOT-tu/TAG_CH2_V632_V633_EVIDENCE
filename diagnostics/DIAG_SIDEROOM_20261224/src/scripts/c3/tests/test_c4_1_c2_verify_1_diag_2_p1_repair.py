#!/usr/bin/env python3
"""Offline P1 regression for RunnerResult status and Execution Proof binding."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3")]

from c3_batch_coordinator import RunnerResult
from c4_1_c2_verify_1_single_action import (
    build_execution_proof_from_runner, execution_observation_to_json, save)
from controlled_execution_observation import PreboundQueryExecution


def observation(returncode: int = 0, status: str = "NORMAL_EXIT") -> PreboundQueryExecution:
    return PreboundQueryExecution(
        returncode=returncode, audit_path=Path("/tmp/audit.json"),
        log_path=Path("/tmp/probe.log"), qualification_path=Path("/tmp/qualification.json"),
        request_path=Path("/tmp/request.json"), probe_path=Path("/tmp/probe"),
        execution_status=status, request_sha256="a" * 64, probe_sha256="b" * 64,
        reference_context_id="c" * 64, planner_configuration_identity="d" * 64,
        planner_implementation_identity="e" * 64,
        docker_image_id="sha256:" + "f" * 64,
        deployment_image_id="sha256:" + "f" * 64,
        runtime_configuration_checked=True, instance_ownership_checked=True,
        context_implementation_matched=True)


class ProofSpy:
    def __init__(self):
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return {"execution_verification_status": "CONTROLLED_EXECUTION_VERIFIED"}


def rejected(execution: RunnerResult, expected: str) -> None:
    spy = ProofSpy()
    try:
        build_execution_proof_from_runner(execution, spy, "plan")
    except (RuntimeError, TypeError) as error:
        assert expected in str(error)
    else:
        raise AssertionError("invalid execution unexpectedly reached Proof")
    assert spy.calls == []


def main() -> int:
    # T1: actual RunnerResult and observation; Proof receives the identical object.
    obs = observation()
    runner = RunnerResult(0, obs.audit_path, obs)
    spy = ProofSpy()
    received, proof = build_execution_proof_from_runner(runner, spy, "plan")
    assert received is obs
    assert len(spy.calls) == 1 and spy.calls[0][-1] is obs
    assert type(spy.calls[0][-1]) is PreboundQueryExecution
    assert proof["execution_verification_status"] == "CONTROLLED_EXECUTION_VERIFIED"

    # T2, T3, T4: no Proof call for nonzero return, abnormal status, or wrong type.
    rejected(RunnerResult(7, Path("/tmp/audit.json"), observation(7)),
             "REAL_PROBE_EXECUTION_NOT_NORMAL")
    rejected(RunnerResult(0, Path("/tmp/audit.json"), observation(0, "NONZERO_EXIT")),
             "REAL_PROBE_EXECUTION_NOT_NORMAL")
    rejected(RunnerResult(0, Path("/tmp/audit.json"), None),
             "execution observation must be PreboundQueryExecution")

    # T5: production conversion/save path preserves types and failure evidence.
    converted = execution_observation_to_json(obs)
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "run_result.json"
        payload = {"status": "FAIL", "error": "STOP_INVALID",
                   "action_submission_count": 0, "execution_observation": converted}
        save(target, payload)
        loaded = json.loads(target.read_text())
    assert loaded == payload
    assert isinstance(loaded["execution_observation"]["returncode"], int)
    assert isinstance(loaded["execution_observation"]["runtime_configuration_checked"], bool)
    assert obs.request_path == Path("/tmp/request.json")
    print("T1 PASS\nT2 PASS\nT3 PASS\nT4 PASS\nT5 PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
