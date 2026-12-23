#!/usr/bin/env python3
"""C3-2.2-C1 T1-T4: prebound execution and real-runner adapter tests."""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "c3"), str(ROOT / "c2"), str(Path(__file__).parent)]

import batch_attempt_contract as contract
from c1_problem_reader import plain, read_c1_problem
from c3_batch_coordinator import RunnerResult
from c3_controlled_request_adapter import adapt_controlled_request, build_frozen_controlled_request
from c3_real_controlled_runner import C3RealControlledQueryRunner
from c3_c1_test_support import derived_controlled_context
from planner_environment import ControlledPlannerEnvironment, process_group
from reference_context import identity


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def expect_runtime(fn, reason: str, label: str) -> None:
    try:
        fn()
    except (RuntimeError, ValueError) as error:
        require(reason in str(error), f"{label}: wrong error: {error}")
    else:
        raise RuntimeError(f"{label}: unexpectedly accepted")


def write_fake_probe(path: Path) -> None:
    path.write_text("""#!/usr/bin/env python3
import json, os, pathlib, sys, time
values = {}
for item in sys.argv:
    if ':=' in item:
        key, value = item.split(':=', 1)
        values[key] = value
audit = pathlib.Path(values['audit_file'])
(audit.parent / 'probe_pid.txt').write_text(str(os.getpid()))
if os.environ.get('TAG_CH2_C1_FAKE_SLEEP') == '1':
    time.sleep(10)
payload = {'fixture': 'NO_ACTION', 'request_file': values['request_file'],
           'baseline_costmap_file': values['baseline_costmap_file']}
audit.write_text(json.dumps(payload, sort_keys=True, separators=(',', ':')) + '\\n')
""")
    path.chmod(0o755)


def fake_environment(problem_dir: Path, context_dir: Path, probe: Path):
    problem = read_c1_problem(problem_dir)
    runtime = contract.strict_json(context_dir / "planner_runtime_configuration.json")
    baseline = contract.strict_json(context_dir / "baseline_validation.json")
    environment = object.__new__(ControlledPlannerEnvironment)
    environment.problem = problem
    environment.output = context_dir.parent / "legacy_output"
    environment.output.mkdir(exist_ok=True)
    environment.controlled_executable = probe
    environment.parameters = lambda: copy.deepcopy(runtime["parameters"])
    environment.graph = lambda: copy.deepcopy(baseline["graph_after"])
    environment.implementation = lambda: copy.deepcopy(runtime["implementation"])
    return environment, runtime


def prepared_request(problem_dir: Path, context_dir: Path, root: Path,
                     batch_id: str) -> tuple[dict, Path, Path]:
    plan = contract.create_batch_plan(problem_dir, context_dir, batch_id)
    batch = contract.publish_batch(plan, root)
    relation = plan["ordered_relations"][0]
    base = build_frozen_controlled_request(plan, relation["relation_index"], problem_dir, context_dir)
    request = adapt_controlled_request(plan, base, relation["relation_index"], problem_dir, context_dir)
    attempt = contract.attempt_identity(plan, relation["relation_index"], 0, 1, 1)["attempt_id"]
    work = batch / "work" / attempt
    work.mkdir(parents=True)
    request_path = work / "controlled_request.json"
    request_path.write_bytes(contract.evidence_json_bytes(request))
    return request, request_path, work / "controlled_query_audit.json"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_c1_runner_") as temporary:
        root = Path(temporary)
        probe = root / "tag_ch2_controlled_query_probe"
        write_fake_probe(probe)
        context = derived_controlled_context(args.problem, args.context, root / "contexts", probe)
        environment, runtime = fake_environment(args.problem, context, probe)

        request, request_path, audit_path = prepared_request(
            args.problem, context, root / "batches_t1", "123e4567-e89b-42d3-a456-426614175001")
        before = request_path.read_bytes()
        image_id = runtime["implementation"]["image_id"]
        runner = C3RealControlledQueryRunner(
            environment, probe, image_id, outer_timeout=2.0)
        result = runner.run(request_path, audit_path, context)
        audit_bytes = audit_path.read_bytes()
        audit = json.loads(audit_bytes)
        expected_audit = (json.dumps({
            "fixture": "NO_ACTION",
            "request_file": str(request_path.resolve()),
            "baseline_costmap_file": str((context / "controlled_costmap.bin").resolve()),
        }, sort_keys=True, separators=(",", ":")) + "\n").encode()
        require(isinstance(result, RunnerResult) and result.returncode == 0 and
                runner.last_execution.execution_status == "NORMAL_EXIT" and
                request_path.read_bytes() == before and audit_bytes == expected_audit and
                audit["fixture"] == "NO_ACTION" and
                Path(audit["request_file"]).resolve() == request_path.resolve() and
                Path(audit["baseline_costmap_file"]).resolve() ==
                    (context / "controlled_costmap.bin").resolve(),
                "T1 prebound request/audit byte contract failed")
        cpp = (ROOT.parent / "src/tag_ch2_ros_adapter/src/tag_ch2_controlled_query_probe.cpp").read_text()
        require(all(name in cpp for name in ("request_file", "audit_file", "baseline_costmap_file")),
                "T1 Python command is incompatible with controlled probe parameters")
        print("PASS T1_prebound_request_original_bytes_no_action")

        problem = read_c1_problem(args.problem)
        relation = plain(problem.loaded["relations"][0])
        legacy = environment._legacy_controlled_request(context, relation)
        plan = contract.create_batch_plan(
            args.problem, context, "123e4567-e89b-42d3-a456-426614175002")
        frozen = build_frozen_controlled_request(plan, 0, args.problem, context)
        require(legacy == frozen and legacy["query_id"] ==
                int(relation["source_node_id"]) * 100 + int(relation["target_node_id"]) + 1 and
                not any(field in legacy for field in
                        ("c3_attempt_binding_schema", "batch_id", "attempt_id", "attempt_sequence")),
                "T2 historical C2 request changed")
        legacy_returncode, legacy_audit = environment.run_controlled_query(
            context, relation, probe, root / "legacy_run")
        legacy_request_path = environment.output / (
            "controlled_request_%d_%d.json" %
            (relation["source_node_id"], relation["target_node_id"]))
        require(legacy_returncode == 0 and legacy_audit.is_file() and
                contract.strict_json(legacy_request_path) == legacy,
                "T2 historical run_controlled_query path changed")
        print("PASS T2_historical_c2_request_compatibility")

        bad_probe = root / "bad_probe"
        bad_probe.write_bytes(probe.read_bytes() + b"\n# changed\n")
        bad_probe.chmod(0o755)
        _, request3, audit3 = prepared_request(
            args.problem, context, root / "batches_t3", "123e4567-e89b-42d3-a456-426614175003")
        expect_runtime(lambda: C3RealControlledQueryRunner(
            environment, bad_probe, image_id).run(request3, audit3, context),
            "PROBE_IMPLEMENTATION_MISMATCH", "T3 probe mismatch")
        require(not audit3.exists(), "T3 started mismatched probe")
        print("PASS T3_probe_implementation_mismatch_pre_dispatch")

        changed_environment, _ = fake_environment(args.problem, context, probe)
        changed = copy.deepcopy(runtime["parameters"])
        changed["planner"]["GridBased.tolerance"]["value"] += 0.25
        changed_environment.parameters = lambda: changed
        _, request4, audit4 = prepared_request(
            args.problem, context, root / "batches_t4", "123e4567-e89b-42d3-a456-426614175004")
        expect_runtime(lambda: C3RealControlledQueryRunner(
            changed_environment, probe, image_id).run(request4, audit4, context),
            "PLANNER_CONFIGURATION_MISMATCH", "T4 planner configuration")
        require(not audit4.exists(), "T4 started probe after configuration mismatch")
        print("PASS T4_planner_configuration_mismatch_pre_dispatch")

        _, request_timeout, audit_timeout = prepared_request(
            args.problem, context, root / "batches_timeout", "123e4567-e89b-42d3-a456-426614175005")
        os.environ["TAG_CH2_C1_FAKE_SLEEP"] = "1"
        try:
            timeout_runner = C3RealControlledQueryRunner(
                environment, probe, image_id, outer_timeout=0.05)
            timeout_result = timeout_runner.run(request_timeout, audit_timeout, context)
        finally:
            os.environ.pop("TAG_CH2_C1_FAKE_SLEEP", None)
        pid = int((audit_timeout.parent / "probe_pid.txt").read_text())
        require(timeout_result.returncode == 124 and
                timeout_runner.last_execution.execution_status == "OUTER_TIMEOUT" and
                not process_group(pid) and not audit_timeout.exists(),
                "T1 outer timeout did not terminate the process group safely")
        print("PASS T1_outer_timeout_bounded_cleanup")
        require(result.execution_observation is runner.last_execution and
                timeout_result.execution_observation is timeout_runner.last_execution and
                result.execution_observation is not timeout_result.execution_observation and
                result.execution_observation.request_path.resolve() == request_path.resolve() and
                timeout_result.execution_observation.request_path.resolve() == request_timeout.resolve(),
                "G1-T8 per-call execution observations were overwritten or cross-bound")
        print("PASS G1_T8_per_call_execution_observation_isolation")

    print(json.dumps({"status": "PASS", "evidence_type": "SYNTHETIC_TEST",
                      "T1": "PASS", "T2": "PASS", "T3": "PASS", "T4": "PASS",
                      "real_action_submitted": False, "real_ros_verified": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
