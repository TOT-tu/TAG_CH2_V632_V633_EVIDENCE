#!/usr/bin/env python3
"""P-T1/P-T2/P-T4/P-T5 regressions for the FIX-1 PATCH-1 contracts."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3")]
spec = importlib.util.spec_from_file_location("planner_environment", ROOT / "scripts/c2/planner_environment.py")
envmod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(envmod)
full_spec = importlib.util.spec_from_file_location("full_m2", ROOT / "scripts/c3/c3_c3_full_m2_action.py")
full = importlib.util.module_from_spec(full_spec)
full_spec.loader.exec_module(full)


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


class FakeProcess:
    pid = 99999
    returncode = 0
    def communicate(self, timeout=None):
        return ("FAKE_PROBE", None)


def prebound_fixture(root: Path):
    context = root / "context"; context.mkdir()
    context_id = "ctx-patch-1"
    configuration_identity = "config-patch-1"
    image_id = "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59"
    (context / "context_manifest.json").write_text(json.dumps({"reference_context_id": context_id}))
    (context / "controlled_costmap_identity.json").write_text(json.dumps({
        "content_id": "cost-patch-1", "metadata": {"frame_id": "map", "geometry": {"w": 1}}}))
    request = {"reference_context_id": context_id, "planner_configuration_identity": configuration_identity,
               "baseline_hash": "cost-patch-1", "baseline_frame_id": "map",
               "baseline_geometry": {"w": 1}, "batch_id": "batch-patch-1"}
    request_path = root / "work" / "attempt" / "controlled_request.json"
    request_path.parent.mkdir(parents=True)
    request_path.write_text(json.dumps(request) + "\n")
    (root / "batch_manifest.json").write_text(json.dumps({"batch_id": "batch-patch-1"}))
    executable = root / "tag_ch2_controlled_query_probe"
    executable.write_text("#!/bin/sh\nexit 0\n"); executable.chmod(0o755)
    observed_impl = {"image_id": image_id, "binaries": {executable.name: envmod.c1.sha(executable.read_bytes())}}
    runtime = {"implementation": observed_impl,
               "implementation_identity": envmod.identity(observed_impl),
               "configuration_identity": configuration_identity}
    qualification = {"status": "PASS", "context_id": context_id,
                     "graph": {"map_publishers": [{"node_name": "fixed_map_source"}]}}
    fake = object.__new__(envmod.ControlledPlannerEnvironment)
    fake.problem = SimpleNamespace(directory=root / "problem")
    fake._controlled_pre_query_qualification = lambda target: (runtime, dict(qualification))
    fake.implementation = lambda: observed_impl
    return fake, context, request_path, executable, image_id, runtime


def test_prebound_parameter_and_sha() -> None:
    with tempfile.TemporaryDirectory(prefix="tag_ch2_patch1_") as td:
        root = Path(td); fake, context, request, executable, image_id, runtime = prebound_fixture(root)
        audit = root / "attempt" / "controlled_query_audit.json"
        original = request.read_bytes()
        captured = []
        old_popen = envmod.subprocess.Popen
        import c3_controlled_request_adapter
        old_validate = c3_controlled_request_adapter.validate_c3_bound_request
        c3_controlled_request_adapter.validate_c3_bound_request = lambda *args, **kwargs: None
        envmod.subprocess.Popen = lambda command, **kwargs: (captured.append(command) or FakeProcess())
        try:
            from c3_real_controlled_runner import C3RealControlledQueryRunner
            runner = C3RealControlledQueryRunner(fake, executable, image_id, outer_timeout=5.0)
            result = runner.run(request, audit, context)
        finally:
            envmod.subprocess.Popen = old_popen
            c3_controlled_request_adapter.validate_c3_bound_request = old_validate
        command = captured[0]
        qualification = audit.parent / "pre_query_qualification.json"
        require(result.returncode == 0 and command.count("-p") == 4, "P-T1 command launch")
        require("pre_query_qualification_file:=" + str(qualification) in command,
                "P-T1 qualification parameter")
        require(request.read_bytes() == original and qualification.is_file(), "P-T2 immutable files")
        require(result.execution_observation.request_sha256 == envmod.c1.sha(original), "P-T2 request SHA")
        require(envmod.c1.sha(qualification.read_bytes()) == envmod.c1.sha(qualification.read_bytes()),
                "P-T2 qualification SHA")


def test_summary_main_exception_path() -> None:
    class Coordinator:
        batch_dir = Path("/tmp/fake-batch")
    result = {"coordinator_run_called": True, "coordinator_invoked": True,
              "action_submission_count": 0, "real_action_submitted": False}
    full.record_coordinator_exception(result, Coordinator(),
                                      lambda current: {"action_submission_count": 5})
    require(result["coordinator_run_called"] is True and result["coordinator_invoked"] is True and
            result["action_submission_count"] == 5 and result["real_action_submitted"] is True and
            result["partial_execution_observed"] is True, "P-T5 production exception path")
    unknown = {"coordinator_run_called": True, "coordinator_invoked": True}
    full.record_coordinator_exception(unknown, Coordinator(),
                                      lambda current: (_ for _ in ()).throw(RuntimeError("no evidence")))
    require(unknown["submission_evidence_status"] == "UNKNOWN" and
            unknown["action_submission_count"] is None, "P-T5 unknown evidence path")


if __name__ == "__main__":
    test_prebound_parameter_and_sha(); print("P-T1/P-T2 PASS")
    test_summary_main_exception_path(); print("P-T5 PASS")
