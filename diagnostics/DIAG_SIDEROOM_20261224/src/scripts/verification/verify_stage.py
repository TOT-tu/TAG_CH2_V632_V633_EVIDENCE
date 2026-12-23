#!/usr/bin/env python3
"""Run a configured TAG_CH2 acceptance gate and emit structured evidence."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


class GateFailure(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_fingerprint(paths: list[Path]) -> tuple[str, list[dict[str, object]]]:
    digest = hashlib.sha256()
    entries: list[dict[str, object]] = []
    files: list[Path] = []
    for item in paths:
        if not item.exists():
            digest.update(f"MISSING\0{item}\0".encode())
            entries.append({"path": str(item), "status": "MISSING"})
            continue
        if item.is_file():
            files.append(item)
        else:
            files.extend(
                path for path in item.rglob("*")
                if path.is_file() and ".git" not in path.parts and "__pycache__" not in path.parts
            )
    for path in sorted(set(files), key=lambda value: str(value)):
        value = sha256_file(path)
        digest.update(str(path).encode() + b"\0" + value.encode() + b"\0")
        entries.append({"path": str(path), "sha256": value, "size": path.stat().st_size})
    return digest.hexdigest(), entries


def run_command(command: list[str], log: Path, cwd: Path | None = None) -> tuple[int, str]:
    log.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(command, cwd=cwd, text=True, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, check=False)
    log.write_text(completed.stdout, encoding="utf-8")
    return completed.returncode, completed.stdout


def git_identity(repo: Path) -> dict[str, object]:
    def capture(*args: str) -> str:
        result = subprocess.run(["git", "-C", str(repo), *args], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        if result.returncode != 0:
            raise GateFailure("GIT_IDENTITY_FAILED", result.stdout.strip())
        return result.stdout.rstrip("\n")
    return {"path": str(repo), "head": capture("rev-parse", "HEAD"),
            "branch": capture("branch", "--show-current"),
            "status_porcelain": capture("status", "--porcelain=v1")}


def validate_config(config: object, expected_stage: str | None) -> dict[str, object]:
    if not isinstance(config, dict):
        raise GateFailure("INVALID_CONFIG", "stage configuration must be a JSON object")
    required = ("stage_id", "build_type", "packages", "required_ctest",
                "required_cases", "environment", "fingerprint_paths")
    missing = [key for key in required if key not in config]
    if missing:
        raise GateFailure("INVALID_CONFIG", f"missing fields: {', '.join(missing)}")
    if expected_stage and config["stage_id"] != expected_stage:
        raise GateFailure("INVALID_CONFIG", "stage_id does not match requested stage")
    if not isinstance(config["stage_id"], str) or not config["stage_id"]:
        raise GateFailure("INVALID_CONFIG", "stage_id must be a non-empty string")
    if config["build_type"] not in ("Debug", "RelWithDebInfo", "Release"):
        raise GateFailure("INVALID_CONFIG", "unsupported build_type")
    if not isinstance(config["packages"], list) or not all(isinstance(x, str) for x in config["packages"]):
        raise GateFailure("INVALID_CONFIG", "packages must be a string array")
    if not isinstance(config["required_ctest"], dict) or not config["required_ctest"]:
        raise GateFailure("INVALID_CONFIG", "required_ctest must be a non-empty object")
    for package, tests in config["required_ctest"].items():
        if not isinstance(package, str) or not isinstance(tests, list) or not tests or not all(
                isinstance(test, str) and test for test in tests):
            raise GateFailure("INVALID_CONFIG", "required_ctest entries must be non-empty string arrays")
    if not isinstance(config["required_cases"], list):
        raise GateFailure("INVALID_CONFIG", "required_cases must be an array")
    for case in config["required_cases"]:
        if not isinstance(case, dict) or not all(key in case for key in
                                               ("case_id", "producer_test", "verifier_test",
                                                "artifact", "assertions")):
            raise GateFailure("INVALID_CONFIG", "invalid required_cases entry")
    if not isinstance(config["environment"], dict) or config["environment"].get("type") not in (
            "docker_ros", "local_ctest"):
        raise GateFailure("INVALID_CONFIG", "environment.type must be docker_ros or local_ctest")
    if not isinstance(config["fingerprint_paths"], list) or not config["fingerprint_paths"]:
        raise GateFailure("INVALID_CONFIG", "fingerprint_paths must be a non-empty array")
    for entry in config["fingerprint_paths"]:
        if (not isinstance(entry, dict) or entry.get("repo") not in
                ("algorithm", "explorer", "absolute") or
                not isinstance(entry.get("path"), str) or not entry["path"]):
            raise GateFailure("INVALID_CONFIG", "invalid fingerprint_paths entry")
    return config


def parse_ctest_registry(text: str) -> dict[str, dict[str, object]]:
    start = text.find("{")
    if start < 0:
        raise GateFailure("CTEST_REGISTRY_INVALID", "ctest JSON registry was not produced")
    try:
        document = json.loads(text[start:])
    except json.JSONDecodeError as error:
        raise GateFailure("CTEST_REGISTRY_INVALID", str(error)) from error
    tests = document.get("tests")
    if not isinstance(tests, list):
        raise GateFailure("CTEST_REGISTRY_INVALID", "registry has no tests array")
    return {test["name"]: test for test in tests if isinstance(test, dict) and "name" in test}


def junit_result(path: Path, expected: str) -> dict[str, object]:
    if not path.exists():
        raise GateFailure("JUNIT_MISSING", f"missing JUnit result for {expected}")
    root = ET.parse(path).getroot()
    cases = root.findall(".//testcase")
    named = [case for case in cases if case.attrib.get("name") == expected]
    if not named:
        raise GateFailure("TEST_NOT_RUN", f"JUnit does not contain {expected}")
    failed = any(case.find("failure") is not None or case.find("error") is not None for case in named)
    return {"testcase_count": len(named), "failed": failed, "junit": str(path)}


def json_pointer(document: object, pointer: str) -> tuple[bool, object]:
    if pointer == "":
        return True, document
    if not pointer.startswith("/"):
        raise GateFailure("INVALID_CONFIG", f"JSON pointer must start with /: {pointer}")
    current = document
    for raw in pointer.split("/")[1:]:
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            try:
                index = int(token)
            except ValueError:
                return False, None
            if index < 0:
                index += len(current)
            if index < 0 or index >= len(current):
                return False, None
            current = current[index]
        elif isinstance(current, dict) and token in current:
            current = current[token]
        else:
            return False, None
    return True, current


def validate_case(case: dict[str, object], artifact: Path) -> list[dict[str, object]]:
    if not artifact.exists():
        raise GateFailure("CASE_ARTIFACT_MISSING", f"{case['case_id']}: {artifact}")
    try:
        document = json.loads(artifact.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise GateFailure("CASE_ARTIFACT_INVALID_JSON", f"{case['case_id']}: {error}") from error
    results = []
    for assertion in case["assertions"]:
        if not isinstance(assertion, dict) or "path" not in assertion or "op" not in assertion:
            raise GateFailure("INVALID_CONFIG", f"invalid assertion in {case['case_id']}")
        exists, value = json_pointer(document, assertion["path"])
        op = assertion["op"]
        expected = assertion.get("value")
        passed = False
        if op == "equals":
            passed = exists and value == expected
        elif op == "contains":
            passed = exists and isinstance(value, list) and expected in value
        elif op == "absent":
            passed = not exists
        elif op == "type":
            types = {"boolean": bool, "integer": int, "string": str, "array": list,
                     "object": dict, "null": type(None)}
            passed = exists and expected in types and isinstance(value, types[expected])
            if expected == "integer":
                passed = passed and not isinstance(value, bool)
        else:
            raise GateFailure("INVALID_CONFIG", f"unsupported assertion op: {op}")
        results.append({"path": assertion["path"], "op": op, "expected": expected,
                        "actual": value if exists else "<ABSENT>", "passed": passed})
        if not passed:
            raise GateFailure("REQUIRED_CASE_FAILED",
                              f"{case['case_id']} failed {op} at {assertion['path']}")
    return results


class Gate:
    def __init__(self, config: dict[str, object], config_path: Path, output: Path,
                 algorithm: Path, explorer: Path):
        self.config = config
        self.config_path = config_path
        self.output = output
        self.algorithm = algorithm
        self.explorer = explorer
        self.logs = output / "logs"
        self.commands: list[dict[str, object]] = []
        self.tests: list[dict[str, object]] = []
        self.cases: list[dict[str, object]] = []
        self.registrations: list[dict[str, object]] = []
        self.failures: list[dict[str, str]] = []
        self.registry: dict[str, dict[str, dict[str, object]]] = {}
        self.output.mkdir(parents=True, exist_ok=False)

    def watch_paths(self) -> list[Path]:
        roots = {"algorithm": self.algorithm, "explorer": self.explorer}
        result = []
        for entry in self.config["fingerprint_paths"]:
            if not isinstance(entry, dict) or "repo" not in entry or "path" not in entry:
                raise GateFailure("INVALID_CONFIG", "invalid fingerprint_paths entry")
            repo = entry["repo"]
            if repo == "absolute":
                result.append(Path(entry["path"]).resolve())
            elif repo in roots:
                result.append((roots[repo] / entry["path"]).resolve())
            else:
                raise GateFailure("INVALID_CONFIG", f"unknown fingerprint repo: {repo}")
        return result

    def record_command(self, label: str, command: list[str], log: Path,
                       cwd: Path | None = None) -> tuple[int, str]:
        code, output = run_command(command, log, cwd)
        self.commands.append({"label": label, "command": command, "cwd": str(cwd) if cwd else None,
                              "log": str(log), "exit_code": code})
        return code, output

    def docker_command(self, inner: str) -> list[str]:
        env = self.config["environment"]
        return ["docker", "run", "--rm",
                "-v", f"{self.algorithm}:/workspace/tag_ch2_ws:ro",
                "-v", f"{self.explorer}:/workspace/frontier_exploration_ros2:ro",
                "-v", f"{self.output}:/verification",
                env["image"], "bash", "-lc", inner]

    def build(self) -> None:
        env = self.config["environment"]
        if env["type"] == "local_ctest":
            return
        inspect_log = self.logs / "image_inspect.log"
        code, output = self.record_command("image_identity",
            ["docker", "image", "inspect", env["image"], "--format", "{{.Id}}"], inspect_log)
        if code != 0:
            raise GateFailure("ENVIRONMENT_UNAVAILABLE", "required Docker image is unavailable")
        actual = output.strip()
        if env.get("image_id") and actual != env["image_id"]:
            raise GateFailure("ENVIRONMENT_ID_MISMATCH", f"expected {env['image_id']}, got {actual}")
        packages = " ".join(self.config["packages"])
        build_type = self.config["build_type"]
        inner = (
            "set -eo pipefail; source /opt/ros/jazzy/setup.bash; "
            "source /opt/benchmark_ws/install/setup.bash; "
            "mkdir -p /verification/ws/src; "
            "ln -s /workspace/tag_ch2_ws/src/tag_ch2_path_refinement /verification/ws/src/tag_ch2_path_refinement; "
            "ln -s /workspace/tag_ch2_ws/src/tag_ch2_ros_adapter /verification/ws/src/tag_ch2_ros_adapter; "
            "ln -s /workspace/frontier_exploration_ros2 /verification/ws/src/frontier_exploration_ros2; "
            "cd /verification/ws; "
            "colcon --log-base /verification/log build --executor sequential "
            f"--packages-up-to {packages} --build-base /verification/build "
            "--install-base /verification/install "
            f"--cmake-args -DCMAKE_BUILD_TYPE={build_type} -DBUILD_TESTING=ON "
            "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"
        )
        code, _ = self.record_command("build", self.docker_command(inner), self.logs / "build.log")
        if code != 0:
            raise GateFailure("BUILD_FAILED", "configured package build failed")
        for package in self.config["required_ctest"]:
            cache = self.output / "build" / package / "CMakeCache.txt"
            if not cache.exists() or f"CMAKE_BUILD_TYPE:STRING={build_type}" not in cache.read_text(errors="replace"):
                raise GateFailure("BUILD_TYPE_MISMATCH", f"{package} is not {build_type}")
            commands = self.output / "build" / package / "compile_commands.json"
            if not commands.exists():
                raise GateFailure("COMPILE_COMMANDS_MISSING", str(commands))
            text = commands.read_text(errors="replace")
            if re.search(r"(?:^|[ ,])-D?NDEBUG(?:[ =]|$)|/DNDEBUG", text):
                raise GateFailure("NDEBUG_DEFINED", f"NDEBUG found in {package} compile commands")
        inner = ("source /opt/ros/jazzy/setup.bash; source /opt/benchmark_ws/install/setup.bash; "
                 "source /verification/install/setup.bash; "
                 "python3 -c 'import sys; assert sys.flags.optimize == 0; print(sys.flags.optimize)' ")
        code, _ = self.record_command("python_assertions", self.docker_command(inner),
                                      self.logs / "python_assertions.log")
        if code != 0:
            raise GateFailure("PYTHON_ASSERTIONS_DISABLED", "Python optimization disabled assertions")

    def ctest_command(self, package: str, arguments: str) -> list[str]:
        env = self.config["environment"]
        if env["type"] == "local_ctest":
            build_dir = Path(env["build_dirs"][package])
            return ["ctest", "--test-dir", str(build_dir), *arguments.split()]
        inner = ("source /opt/ros/jazzy/setup.bash; source /opt/benchmark_ws/install/setup.bash; "
                 "source /verification/install/setup.bash; "
                 f"ctest --test-dir /verification/build/{package} {arguments}")
        return self.docker_command(inner)

    def collect_registries(self) -> None:
        for package in self.config["required_ctest"]:
            code, output = self.record_command(
                f"registry:{package}", self.ctest_command(package, "--show-only=json-v1"),
                self.logs / f"registry_{package}.json")
            if code != 0:
                raise GateFailure("CTEST_REGISTRY_FAILED", package)
            self.registry[package] = parse_ctest_registry(output)
        missing = []
        for package, required in self.config["required_ctest"].items():
            missing.extend(f"{package}:{name}" for name in required if name not in self.registry[package])
        if missing:
            self.failures.append({"code": "MISSING_REQUIRED_TEST", "message": ", ".join(missing)})
            raise GateFailure("MISSING_REQUIRED_TEST", ", ".join(missing))
        if self.config["environment"]["type"] == "docker_ros":
            for package, required in self.config["required_ctest"].items():
                for name in required:
                    command = self.registry[package][name].get("command", [])
                    expected_prefix = f"/verification/build/{package}/"
                    compiled = bool(command) and str(command[0]).startswith(expected_prefix)
                    current_source_script = bool(command) and "python" in Path(str(command[0])).name and any(
                        str(argument).startswith("/verification/ws/src/") for argument in command[1:])
                    verified = compiled or current_source_script
                    self.registrations.append({"package": package, "name": name,
                                               "command": command,
                                               "current_workspace_origin": verified})
                    if not verified:
                        raise GateFailure("TEST_BINARY_ORIGIN_MISMATCH",
                                          f"{package}:{name} is not from this run workspace")

    def execute_tests(self) -> None:
        for package, required in self.config["required_ctest"].items():
            for name in required:
                junit_name = f"junit_{package}_{name}.xml"
                if self.config["environment"]["type"] == "local_ctest":
                    junit_path = self.output / junit_name
                    junit_argument = str(junit_path)
                else:
                    junit_path = self.output / junit_name
                    junit_argument = f"/verification/{junit_name}"
                expression = f"-R ^{re.escape(name)}$ --output-on-failure --output-junit {junit_argument}"
                code, _ = self.record_command(f"test:{package}:{name}",
                    self.ctest_command(package, expression), self.logs / f"test_{package}_{name}.log")
                record = {"package": package, "name": name, "exit_code": code,
                          "status": "PASS" if code == 0 else "FAIL"}
                self.tests.append(record)
                try:
                    structured = junit_result(junit_path, name)
                    record.update(structured)
                    if structured["failed"]:
                        record["status"] = "FAIL"
                except GateFailure as error:
                    record["status"] = "FAIL"
                    record["evidence_error"] = str(error)
                if record["status"] != "PASS":
                    raise GateFailure("REQUIRED_TEST_FAILED", f"{package}:{name}")

    def validate_cases(self) -> None:
        passed = {test["name"] for test in self.tests if test["status"] == "PASS"}
        for case in self.config["required_cases"]:
            if case["producer_test"] not in passed or case["verifier_test"] not in passed:
                raise GateFailure("REQUIRED_CASE_NOT_EXECUTED", str(case["case_id"]))
            artifact = self.output / "build" / case["artifact"]
            assertions = validate_case(case, artifact)
            self.cases.append({"case_id": case["case_id"], "status": "PASS",
                               "producer_test": case["producer_test"],
                               "verifier_test": case["verifier_test"],
                               "artifact": str(artifact), "artifact_sha256": sha256_file(artifact),
                               "assertions": assertions})

    def finish_report(self, status: str, start_identity: dict[str, object],
                      start_fingerprint: str, start_entries: list[dict[str, object]],
                      end_identity: dict[str, object], end_fingerprint: str,
                      end_entries: list[dict[str, object]]) -> dict[str, object]:
        required = sum(len(value) for value in self.config["required_ctest"].values())
        passed = sum(test.get("status") == "PASS" for test in self.tests)
        failed = sum(test.get("status") == "FAIL" for test in self.tests)
        known = {(test["package"], test["name"]) for test in self.tests}
        missing_names = []
        for package, tests in self.config["required_ctest"].items():
            registry = self.registry.get(package, {})
            missing_names.extend(f"{package}:{name}" for name in tests if name not in registry)
        not_run = sum((package, name) not in known for package, tests in
                      self.config["required_ctest"].items() for name in tests)
        result = {
            "stage_id": self.config["stage_id"], "status": status,
            "run_id": self.output.name, "build_type": self.config["build_type"],
            "required_tests": required, "passed_tests": passed, "failed_tests": failed,
            "missing_tests": len(missing_names), "missing_test_names": missing_names,
            "not_run_tests": not_run,
            "required_cases": len(self.config["required_cases"]),
            "passed_cases": sum(case.get("status") == "PASS" for case in self.cases),
            "test_registrations": self.registrations,
            "tests": self.tests, "cases": self.cases, "failures": self.failures,
            "commands": self.commands, "logs_directory": str(self.logs),
            "source_identity_start": start_identity, "source_identity_end": end_identity,
            "content_fingerprint_start": start_fingerprint,
            "content_fingerprint_end": end_fingerprint,
            "source_changed_during_verification": start_fingerprint != end_fingerprint,
            "fingerprint_file_count_start": len(start_entries),
            "fingerprint_file_count_end": len(end_entries),
            "all_acceptance_conditions_met": status == "PASS",
        }
        (self.output / "verification_result.json").write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a TAG_CH2 stage acceptance gate")
    parser.add_argument("--stage", help="stage id from scripts/verification/stages")
    parser.add_argument("--config", type=Path, help="explicit stage configuration (test fixtures)")
    parser.add_argument("--output-dir", type=Path, help="new result directory")
    parser.add_argument("--algorithm-repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--explorer-repo", type=Path, default=Path("/home/robot/frontier_exploration_ros2"))
    args = parser.parse_args()
    if not args.stage and not args.config:
        parser.error("one of --stage or --config is required")
    if args.stage and args.config:
        parser.error("--stage and --config are mutually exclusive")
    if sys.flags.optimize != 0:
        print("Python assertions are disabled; refusing verification", file=sys.stderr)
        return 2
    script_dir = Path(__file__).resolve().parent
    config_path = args.config.resolve() if args.config else script_dir / "stages" / f"{args.stage}.json"
    if not config_path.exists():
        print(f"stage configuration not found: {config_path}", file=sys.stderr)
        return 2
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
        config = validate_config(raw, args.stage)
    except (json.JSONDecodeError, GateFailure) as error:
        print(f"invalid stage configuration: {error}", file=sys.stderr)
        return 2
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = args.output_dir.resolve() if args.output_dir else Path(tempfile.gettempdir()) / (
        "tag_ch2_verification") / config["stage_id"] / f"{timestamp}-{os.getpid()}"
    algorithm = args.algorithm_repo.resolve()
    explorer = args.explorer_repo.resolve()
    gate: Gate | None = None
    status = "FAIL"
    try:
        gate = Gate(config, config_path, output, algorithm, explorer)
        watch = gate.watch_paths()
        start_fingerprint, start_entries = tree_fingerprint(watch)
        start_identity = {"algorithm": git_identity(algorithm), "explorer": git_identity(explorer)}
        gate.build()
        gate.collect_registries()
        gate.execute_tests()
        gate.validate_cases()
    except GateFailure as error:
        if gate is not None and not any(item.get("code") == error.code for item in gate.failures):
            gate.failures.append({"code": error.code, "message": str(error)})
    except Exception as error:  # ensure interrupted setup still emits a machine result when possible
        if gate is not None:
            gate.failures.append({"code": "UNEXPECTED_ERROR", "message": repr(error)})
    finally:
        if gate is not None:
            end_fingerprint, end_entries = tree_fingerprint(gate.watch_paths())
            end_identity = {"algorithm": git_identity(algorithm), "explorer": git_identity(explorer)}
            if start_fingerprint != end_fingerprint:
                gate.failures.append({"code": "SOURCE_CHANGED_DURING_VERIFICATION",
                                      "message": "watched content changed during verification"})
            elif not gate.failures:
                status = "PASS"
            gate.finish_report(status, start_identity, start_fingerprint, start_entries,
                               end_identity, end_fingerprint, end_entries)
            print(f"{config['stage_id']}: {status}")
            print(f"result: {gate.output / 'verification_result.json'}")
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
