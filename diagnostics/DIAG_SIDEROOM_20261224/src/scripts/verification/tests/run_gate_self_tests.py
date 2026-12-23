#!/usr/bin/env python3
"""Exercise missing, failing, and stale-evidence behavior without ROS builds."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def write_config(path: Path, stage: str, build: Path, required: str, watched: Path) -> None:
    document = {
        "stage_id": stage,
        "build_type": "Debug",
        "packages": ["fixture"],
        "required_ctest": {"fixture": [required]},
        "required_cases": [],
        "environment": {"type": "local_ctest", "build_dirs": {"fixture": str(build)}},
        "fingerprint_paths": [{"repo": "absolute", "path": str(watched)}],
    }
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def run_gate(gate: Path, config: Path, output: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(gate), "--config", str(config), "--output-dir", str(output)],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)


def result(output: Path) -> dict[str, object]:
    return json.loads((output / "verification_result.json").read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    root = args.output_dir.resolve() if args.output_dir else Path(
        tempfile.mkdtemp(prefix="tag_ch2_gate_self_tests_"))
    root.mkdir(parents=True, exist_ok=True)
    gate = Path(__file__).resolve().parents[1] / "verify_stage.py"
    watched = root / "watched.txt"
    watched.write_text("revision-1\n", encoding="utf-8")
    build = root / "fixture_build"
    build.mkdir()
    counter = root / "counter.txt"
    pass_script = root / "pass.sh"
    fail_script = root / "fail.sh"
    pass_script.write_text(f"#!/bin/sh\necho run >> '{counter}'\nexit 0\n", encoding="utf-8")
    fail_script.write_text("#!/bin/sh\nexit 7\n", encoding="utf-8")
    pass_script.chmod(0o755)
    fail_script.chmod(0o755)
    (build / "CTestTestfile.cmake").write_text(
        f'add_test(pass_test "{pass_script}")\nadd_test(fail_test "{fail_script}")\n',
        encoding="utf-8")

    checks: dict[str, object] = {}

    g2_config = root / "g2.json"
    write_config(g2_config, "fixture_missing", build, "does_not_exist", watched)
    g2_output = root / "g2_result"
    g2 = run_gate(gate, g2_config, g2_output)
    g2_result = result(g2_output)
    assert g2.returncode != 0
    assert g2_result["status"] == "FAIL"
    assert g2_result["missing_test_names"] == ["fixture:does_not_exist"]
    assert any(item["code"] == "MISSING_REQUIRED_TEST" for item in g2_result["failures"])
    checks["G2"] = {"status": "PASS", "gate_exit_code": g2.returncode,
                    "result": str(g2_output / "verification_result.json")}

    g3_config = root / "g3.json"
    write_config(g3_config, "fixture_failure", build, "fail_test", watched)
    g3_output = root / "g3_result"
    g3 = run_gate(gate, g3_config, g3_output)
    g3_result = result(g3_output)
    assert g3.returncode != 0
    assert g3_result["status"] == "FAIL"
    assert g3_result["failed_tests"] == 1
    assert g3_result["tests"][0]["name"] == "fail_test"
    assert g3_result["tests"][0]["exit_code"] != 0
    checks["G3"] = {"status": "PASS", "gate_exit_code": g3.returncode,
                    "result": str(g3_output / "verification_result.json")}

    g4_config = root / "g4.json"
    write_config(g4_config, "fixture_identity", build, "pass_test", watched)
    first_output = root / "g4_first_pass"
    first = run_gate(gate, g4_config, first_output)
    first_result = result(first_output)
    assert first.returncode == 0 and first_result["status"] == "PASS"
    watched.write_text("revision-2\n", encoding="utf-8")
    second_output = root / "g4_second_pass"
    second = run_gate(gate, g4_config, second_output)
    second_result = result(second_output)
    assert second.returncode == 0 and second_result["status"] == "PASS"
    assert first_result["content_fingerprint_start"] != second_result["content_fingerprint_start"]
    assert counter.read_text(encoding="utf-8").splitlines() == ["run", "run"]

    pass_script.write_text(
        f"#!/bin/sh\necho run >> '{counter}'\nsleep 1\nexit 0\n", encoding="utf-8")
    changing_output = root / "g4_changed_during_run"
    process = subprocess.Popen(
        [sys.executable, str(gate), "--config", str(g4_config),
         "--output-dir", str(changing_output)],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    time.sleep(0.25)
    watched.write_text("revision-3-during-run\n", encoding="utf-8")
    stdout, _ = process.communicate(timeout=10)
    (root / "g4_changed_during_run.log").write_text(stdout, encoding="utf-8")
    changing_result = result(changing_output)
    assert process.returncode != 0 and changing_result["status"] == "FAIL"
    assert changing_result["source_changed_during_verification"] is True
    assert any(item["code"] == "SOURCE_CHANGED_DURING_VERIFICATION"
               for item in changing_result["failures"])
    assert counter.read_text(encoding="utf-8").splitlines() == ["run", "run", "run"]
    checks["G4"] = {
        "status": "PASS",
        "first_pass": str(first_output / "verification_result.json"),
        "second_pass": str(second_output / "verification_result.json"),
        "changed_during_run": str(changing_output / "verification_result.json"),
        "test_execution_count": 3,
    }

    summary = {"status": "PASS", "checks": checks}
    (root / "self_test_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"gate self-tests PASS: {root / 'self_test_summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
