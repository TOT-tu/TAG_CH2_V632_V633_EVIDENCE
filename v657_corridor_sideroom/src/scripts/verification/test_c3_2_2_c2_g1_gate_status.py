#!/usr/bin/env python3
"""Isolated exit-code aggregation tests for the C3-2.2-C2-G1 gate."""
from __future__ import annotations

import json
import os
import argparse
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "scripts/verification/run_c3_2_2_c2_g1_checks.sh"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_case(name: str, problem_dir: Path, context_dir: Path, g1_rc: int,
             c1_rc: int, expected_rc: int, expected_g1: str,
             expected_c1: str) -> dict:
    with tempfile.TemporaryDirectory(prefix=f"tag_ch2_gate_{name}_") as temp:
        temp_path = Path(temp)
        stub = temp_path / "stub"
        stub.mkdir()
        (stub / "python3").write_text(
            "#!/usr/bin/bash\n"
            "if [[ \"$1\" != '-m' && \"$*\" == *'test_c3_real_evidence_integration.py'* ]]; then\n"
            f"  echo 'GATE_STUB G1_TESTS rc={g1_rc}' >&2; exit {g1_rc}\n"
            "fi\n"
            "if [[ \"$*\" == *'-m py_compile'* ]]; then\n"
            "  echo 'GATE_STUB PYTHON_COMPILE rc=0' >&2; exit 0\n"
            "fi\n"
            "exec /usr/bin/python3 \"$@\"\n")
        (stub / "bash").write_text(
            "#!/usr/bin/bash\n"
            "if [[ \"$1\" == *'run_c3_2_2_c1_checks.sh' ]]; then\n"
            f"  echo 'GATE_STUB C1_REGRESSION rc={c1_rc}' >&2; exit {c1_rc}\n"
            "fi\n"
            "exec /usr/bin/bash \"$@\"\n")
        (stub / "python3").chmod(0o755)
        (stub / "bash").chmod(0o755)
        result_path = temp_path / "result.json"
        environment = dict(os.environ)
        environment["PATH"] = f"{stub}:{environment['PATH']}"
        completed = subprocess.run(
            ["/usr/bin/bash", str(GATE), str(problem_dir), str(context_dir), str(result_path)],
            env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, check=False)
        require(completed.returncode == expected_rc,
                f"{name}: exit {completed.returncode}, expected {expected_rc}\n{completed.stdout}")
        payload = json.loads(result_path.read_text())
        require(payload["test_exit_code"] == expected_rc,
                f"{name}: structured exit code mismatch")
        require(payload["steps"]["PYTHON_COMPILE"] == {"exit_code": 0, "status": "PASS"},
                f"{name}: Python step mismatch: {payload}")
        require(payload["steps"]["G1_TESTS"]["exit_code"] == g1_rc and
                payload["steps"]["G1_TESTS"]["status"] == expected_g1,
                f"{name}: G1 step mismatch")
        require(payload["steps"]["C1_REGRESSION"]["exit_code"] == c1_rc and
                payload["steps"]["C1_REGRESSION"]["status"] == expected_c1,
                f"{name}: C1 step mismatch")
        require(("GATE_STUB G1_TESTS" in payload["log_path"] or
                 "GATE_STUB G1_TESTS" in completed.stdout) and
                ("GATE_STUB C1_REGRESSION" in completed.stdout),
                f"{name}: injected step evidence missing from output")
        return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--result", type=Path, default=None)
    args = parser.parse_args()
    problem_dir = args.problem.resolve()
    context_dir = args.context.resolve()
    cases = {
        "GATE-N1": run_case("n1", problem_dir, context_dir, 77, 0, 77, "FAIL", "PASS"),
        "GATE-N2": run_case("n2", problem_dir, context_dir, 0, 51, 51, "PASS", "FAIL"),
        "GATE-P1": run_case("p1", problem_dir, context_dir, 0, 0, 0, "PASS", "PASS"),
    }
    result = {"status": "PASS", "evidence_type": "SYNTHETIC_TEST",
              "cases": {name: {"status": "PASS", "exit_code": payload["test_exit_code"]}
                        for name, payload in cases.items()}}
    if args.result is not None:
        args.result.parent.mkdir(parents=True, exist_ok=True)
        args.result.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
