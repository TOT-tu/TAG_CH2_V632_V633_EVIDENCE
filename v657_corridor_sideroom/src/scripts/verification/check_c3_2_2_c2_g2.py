#!/usr/bin/env python3
"""Strict offline acceptance checker for G2 evidence.

The same checks are used for positive evidence and isolated mutated fixtures.
This script never starts ROS, a planner, or an Action client.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

IMAGE = "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59"
G2_ALGORITHM = "e9364aa61663fdf27c3d31c8ae003c07daaae05c"
G2_FRONTIER = "37db975e0ec26cba504a194b0d5dad2a22d6d012"


class EvidenceError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise EvidenceError(message)


def sha(path: Path) -> str:
    require(path.is_file() and not path.is_symlink(), f"missing or unsafe file: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load(path: Path):
    require(path.is_file() and not path.is_symlink(), f"missing or unsafe JSON: {path}")
    try:
        with path.open() as stream:
            return json.load(stream)
    except (OSError, json.JSONDecodeError) as error:
        raise EvidenceError(f"invalid JSON {path}: {error}") from error


def context_path(run: Path, value: str) -> Path:
    prefix = "/evidence/"
    require(isinstance(value, str) and value.startswith(prefix), "context path is not evidence-mounted")
    candidate = (run.parent / value[len(prefix):]).resolve()
    require(candidate.is_dir() and not candidate.is_symlink(), "context directory missing or unsafe")
    require(candidate.is_relative_to(run.parent.resolve()), "context escapes evidence root")
    return candidate


def context_tools():
    repo = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo / "scripts" / "c2"))
    from c1_problem_reader import read_c1_problem
    import reference_context
    return read_c1_problem, reference_context


def verify_context_runtime(context: Path, problem_dir: Path, probe: Path) -> dict:
    read_c1_problem, reference_context = context_tools()
    problem = read_c1_problem(problem_dir)
    report = reference_context.validate_context(context, problem.directory, controlled=True)
    runtime = load(context / "planner_runtime_configuration.json")
    verify_implementation_identity(runtime, probe, reference_context)
    require(runtime["configuration_identity"] == reference_context.identity(runtime["parameters"]),
            "planner configuration identity mismatch")
    return {"report": report, "runtime": runtime, "problem_id": problem.problem_id}


def verify_implementation_identity(runtime: dict, probe: Path, reference_context) -> None:
    """The canonical T4 content-identity predicate used by positive/negative paths."""
    implementation = runtime["implementation"]
    require(reference_context.identity(implementation) == runtime["implementation_identity"],
            "planner implementation identity mismatch")
    require(implementation["image_id"] == IMAGE, "implementation image identity mismatch")
    require(implementation["binaries"].get(probe.name) == sha(probe), "probe binary identity mismatch")


def verify_ctest_debug(root: Path, log: Path) -> dict:
    require(log.is_file() and log.stat().st_size > 0, "CTest log missing")
    text = log.read_text(errors="replace")
    expected = {
        "tag_ch2_path_refinement": "100% tests passed, 0 tests failed out of 15",
        "tag_ch2_ros_adapter": "100% tests passed, 0 tests failed out of 18",
    }
    for package, summary in expected.items():
        require(f"/build/{package}" in text and summary in text,
                f"incomplete CTest evidence for {package}")
    build = root / "deployment_ws" / "build"
    caches = [build / "tag_ch2_path_refinement/CMakeCache.txt",
              build / "tag_ch2_ros_adapter/CMakeCache.txt"]
    compiles = [build / "tag_ch2_path_refinement/compile_commands.json",
                build / "tag_ch2_ros_adapter/compile_commands.json"]
    for cache in caches:
        require(cache.is_file() and "CMAKE_BUILD_TYPE:STRING=Debug" in cache.read_text(errors="replace"),
                f"Debug CMake configuration missing: {cache}")
    command_count = 0
    for database in compiles:
        commands = load(database)
        require(isinstance(commands, list) and commands, f"invalid compile database: {database}")
        for command in commands:
            require("-DNDEBUG" not in command.get("command", ""), f"NDEBUG found in {database}")
            command_count += 1
    require(command_count > 0, "no compile commands inspected")
    return {"status": "PASS", "packages": {"tag_ch2_path_refinement": "15/15",
                                               "tag_ch2_ros_adapter": "18/18"},
            "compile_commands": command_count}


def verify_evidence(root: Path, run_name: str, problem_dir: Path,
                    expected_algorithm: str, expected_frontier: str,
                    ctest_log: Path) -> tuple[dict, dict]:
    require(run_name and "/" not in run_name and "\\" not in run_name,
            "unsafe run directory")
    run = (root / run_name).resolve()
    require(run.is_dir() and not run.is_symlink() and run.parent == root.resolve(),
            "run directory missing or escapes evidence root")
    z = load(run / "zero_action_result.json")
    inspect = load(run.with_name(run.name + "_container_inspect.json"))[0]
    deployment = load(root / "deployment_identity.json")
    context = context_path(run, z["context_directory"])
    probe = root / "deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe"
    context_info = verify_context_runtime(context, problem_dir, probe)
    cost = load(context / "controlled_costmap_identity.json")
    manifest_sha = sha(context / "context_manifest.json")
    cost_sha = sha(context / "controlled_costmap.bin")
    probe_sha = sha(probe)
    require(inspect["Image"] == IMAGE and deployment["docker_container_image_id"] == IMAGE,
            "Docker image identity mismatch")
    require(deployment["docker_image_id"] == IMAGE and deployment["docker_container_id"] == inspect["Id"],
            "deployment/container identity mismatch")
    manifest = load(context / "context_manifest.json")
    require(deployment["reference_context_id"] == z["reference_context_id"] == manifest["reference_context_id"],
            "Context ID mismatch")
    require(deployment["context_manifest_sha256"] == manifest_sha and
            deployment["controlled_costmap_sha256"] == cost_sha, "Context file SHA mismatch")
    runtime = context_info["runtime"]
    require(deployment["probe_binary_sha256"] == probe_sha == runtime["implementation"]["binaries"][probe.name],
            "probe SHA mismatch")
    require(deployment["algorithm_git_sha"] == expected_algorithm == G2_ALGORITHM and
            deployment["frontier_git_sha"] == expected_frontier == G2_FRONTIER,
            "G2 source identity mismatch")
    require(deployment["deployment_status"] == "PASS", "deployment status is not PASS")
    require(z["pre_query_qualification"]["status"] == "PASS" and
            z["pre_query_qualification"]["planner_parameters_match"], "qualification failed")
    require(z["h0_preflight"]["status"] == "PASS" and
            z["h0_preflight"]["target_content_id"] == cost["content_id"], "H0 mismatch")
    require(z["c3_frozen_request_preflight"] == "PASS" and
            not z["batch_published"] and not z["attempt_published"], "C3 request was executed")
    require(z["real_action_submitted"] is False and z["compute_path_action_submitted"] is False and
            z["zero_action_code_path_verified"] is True and
            not list(run.glob("**/controlled_query_audit.json")) and
            not list(run.glob("**/batch_ledger.jsonl")), "zero-action evidence invalid")
    require(z.get("cleanup", {}).get("status") == "PASS", "cleanup is not PASS")
    ctest = verify_ctest_debug(root, ctest_log)
    rows = {name: True for name in ("T1_DOCKER_IDENTITY", "T2_DEBUG_BUILD", "T3_FORMAL_PROBE",
                                     "T4_IMPLEMENTATION_ID", "T5_CTEST_AND_ASSERTS",
                                     "T6_UNIQUE_PLANNER", "T7_NEW_CONTEXT", "T8_H0_STABLE",
                                     "T9_C3_REQUEST", "T10_ZERO_ACTION", "T11_CLEANUP",
                                     "T12_EVIDENCE_IDENTITY")}
    return rows, {"context": context, "manifest_sha": manifest_sha, "cost_sha": cost_sha,
                  "probe_sha": probe_sha, "problem_id": context_info["problem_id"], "ctest": ctest}


def negative_checks(root: Path, run_name: str, problem_dir: Path,
                    algorithm: str, frontier: str, ctest_log: Path) -> dict:
    """Run the formal verifier against seven isolated mutated evidence fixtures."""
    results = {}
    with tempfile.TemporaryDirectory(prefix="tagch2-g2-closeout-") as temp:
        def run_case(name: str, mutate) -> None:
            fixture = Path(temp) / name
            # The full build tree is not needed by mutation cases; exclude
            # root-owned compiler fixture directories. Required metadata is
            # still copied and checked by the formal verifier.
            shutil.copytree(root, fixture, symlinks=True,
                            ignore=shutil.ignore_patterns("c1_fixture_*"))
            original_run = fixture / run_name
            for writable in (fixture / "deployment_identity.json",
                             original_run / "zero_action_result.json",
                             _context_from_run(original_run) / "planner_runtime_configuration.json",
                             _context_from_run(original_run) / "controlled_costmap.bin"):
                writable.chmod(0o644)
            mutate(fixture, original_run)
            try:
                verify_evidence(fixture, run_name, problem_dir, algorithm, frontier,
                                fixture / ctest_log.name)
            except (EvidenceError, KeyError, OSError, ValueError):
                results[name] = {"status": "PASS", "formal_verifier_rejected": True}
            else:
                results[name] = {"status": "FAIL", "formal_verifier_rejected": False}

        run_case("N1_IMAGE_ID_MISMATCH", lambda f, r: _mutate_deployment(f, "docker_image_id", "sha256:" + "0" * 64))
        run_case("N2_IMPLEMENTATION_ID_MISMATCH",
                 lambda f, r: _mutate_runtime(r, "implementation_identity", "0" * 64))
        # Also exercise the content-identity predicate directly, so N2 cannot
        # pass merely because a later manifest hash check noticed the mutation.
        _, reference_context = context_tools()
        original_runtime = load(_context_from_run(root / run_name) / "planner_runtime_configuration.json")
        original_runtime["implementation_identity"] = "0" * 64
        try:
            verify_implementation_identity(
                original_runtime,
                root / "deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe",
                reference_context)
        except EvidenceError:
            results["N2_IMPLEMENTATION_ID_MISMATCH"]["direct_identity_rejected"] = True
        else:
            results["N2_IMPLEMENTATION_ID_MISMATCH"] = {"status": "FAIL", "formal_verifier_rejected": False,
                                                          "direct_identity_rejected": False}
        run_case("N3_H0_CONTENT_MISMATCH", _mutate_costmap)
        run_case("N4_CLEANUP_NOT_PASS", _mutate_cleanup)
        run_case("N5_MISSING_CTEST_EVIDENCE", lambda f, r: (f / ctest_log.name).write_text(""))
        run_case("N6_MISSING_COMPILE_COMMANDS", lambda f, r: (f / "deployment_ws/build/tag_ch2_ros_adapter/compile_commands.json").unlink())
        run_case("N7_MANIFEST_SHA_MISMATCH", lambda f, r: _mutate_deployment(f, "context_manifest_sha256", "0" * 64))
    require(len(results) == 7, "negative matrix incomplete")
    return results


def require_negative_gate(negatives: dict) -> None:
    """Fail the whole G2 verification if any required negative did not reject."""
    required = {f"N{i}_" for i in range(1, 8)}
    require(len(negatives) == 7, "G2_NEGATIVE_GATE_FAILED: count")
    require(all(any(name.startswith(prefix) for name in negatives) for prefix in required),
            "G2_NEGATIVE_GATE_FAILED: names")
    for name, result in negatives.items():
        require(result.get("status") == "PASS" and
                result.get("formal_verifier_rejected") is True,
                f"G2_NEGATIVE_GATE_FAILED: {name}")
    n2 = next(value for name, value in negatives.items() if name.startswith("N2_"))
    require(n2.get("direct_identity_rejected") is True,
            "G2_NEGATIVE_GATE_FAILED: N2 direct identity")


def _mutate_deployment(root: Path, field: str, value: str) -> None:
    path = root / "deployment_identity.json"
    data = load(path); data[field] = value
    path.write_text(json.dumps(data))


def _context_from_run(run: Path) -> Path:
    z = load(run / "zero_action_result.json")
    return context_path(run, z["context_directory"])


def _mutate_runtime(run: Path, field: str, value: str) -> None:
    path = _context_from_run(run) / "planner_runtime_configuration.json"
    data = load(path); data[field] = value
    path.write_text(json.dumps(data))


def _mutate_costmap(root: Path, run: Path) -> None:
    path = _context_from_run(run) / "controlled_costmap.bin"
    data = bytearray(path.read_bytes()); data[0] ^= 1
    path.write_bytes(data)


def _mutate_cleanup(root: Path, run: Path) -> None:
    path = run / "zero_action_result.json"
    data = load(path); data["cleanup"]["status"] = "FAIL"
    path.write_text(json.dumps(data))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--run-directory", required=True)
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--algorithm-sha", required=True)
    parser.add_argument("--frontier-sha", required=True)
    parser.add_argument("--ctest-log", type=Path, required=True)
    args = parser.parse_args()
    root = args.evidence.resolve()
    require(root.is_dir() and not root.is_symlink(), "evidence root missing or unsafe")
    rows, info = verify_evidence(root, args.run_directory, args.problem.resolve(),
                                 args.algorithm_sha, args.frontier_sha, args.ctest_log.resolve())
    negatives = negative_checks(root, args.run_directory, args.problem.resolve(),
                                args.algorithm_sha, args.frontier_sha, args.ctest_log.resolve())
    require_negative_gate(negatives)
    result = {
        "task_id": "TAG_CH2-C3-2-2-C2-G2-CLOSEOUT-1", "status": "COMPLETE",
        "g2_execution_source_sha": G2_ALGORITHM,
        "closeout_validator_source_sha256": sha(Path(__file__).resolve()),
        "problem_id": info["problem_id"],
        "reference_context_id": load(info["context"] / "context_manifest.json")["reference_context_id"],
        "run_directory": args.run_directory,
        "T1_T12_results": {k: {"status": "PASS" if v else "FAIL"} for k, v in rows.items()},
        "negative_check_results": negatives,
        "ctest_evidence": str(args.ctest_log.resolve()),
        "compile_configuration_evidence": str(root / "deployment_ws/build"),
        "context_manifest_sha256": info["manifest_sha"], "costmap_sha256": info["cost_sha"],
        "probe_sha256": info["probe_sha"], "algorithm_git_sha_at_g2": G2_ALGORITHM,
        "frontier_git_sha_at_g2": G2_FRONTIER,
        "verification_command": " ".join(sys.argv), "verification_exit_code": 0,
        "original_evidence_modified": False, "real_action_submitted": False, "l3_granted": False,
        "ctest": info["ctest"],
    }
    out = root / "g2_closeout1_test_result.json"
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (EvidenceError, KeyError, OSError, ValueError) as error:
        print(f"G2_CLOSEOUT_VERIFY_FAIL: {error}", file=sys.stderr)
        raise SystemExit(1)
