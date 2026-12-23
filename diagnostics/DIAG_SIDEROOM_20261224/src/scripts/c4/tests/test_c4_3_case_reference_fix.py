#!/usr/bin/env python3
"""CR5 G1-G5 production-path gates; no ROS or Action calls."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "c3"), str(ROOT / "c4"), str(ROOT / "c3" / "tests")]
from c3_batch_coordinator import C3BatchCoordinator, CoordinatorError
from c3_c3_full_m2_action import run_coordinator_after_prepare
from reference_authorization_ledger import acquire
from reference_authorization_record import build_record
from test_c3_batch_coordinator import FakeRunner


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


class SlowRunner(FakeRunner):
    def run(self, request_path, audit_path, context_dir):
        time.sleep(0.01)
        return super().run(request_path, audit_path, context_dir)


def expect_error(call, category: str) -> None:
    try:
        call()
    except Exception as error:
        actual = getattr(error, "category", str(error))
        require(actual == category, f"expected {category}, got {error}")
        return
    raise RuntimeError(f"expected rejection {category}")


def write_executable(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\nset -eu\n" + body, encoding="utf-8")
    path.chmod(0o755)


def g1_authorization(root: Path, m7_problem: Path, m7_authorization: Path,
                     m7_manifest_sha: str) -> dict:
    authorization = root / "frozen_authorization.json"
    value = {
        "task_id": "TAG_CH2-C4-3-CASE-REFERENCE-AND-RISK-5",
        "problem_id": "p", "problem_manifest_sha256": "a" * 64,
        "episode_id": "EP01", "run_id": 43002, "batch_id": "3",
        "max_action_submissions": 49, "query_loop_deadline_s": 4800.0,
    }
    authorization.write_text(json.dumps(value), encoding="utf-8")
    record = build_record(authorization, 49, 4800.0)
    require(record["task_id"] == value["task_id"] and record["max_action_submissions"] == 49,
            "validated identity/budget did not reach the production ledger record")
    ledger = root / "ledger.json"
    ledger.write_text('{"schema":"tag_ch2_reference_authorization_ledger_v1","records":[]}\n')
    acquire(ledger, record, require_existing=True)
    changed = dict(record, task_id="ANOTHER-TASK", batch_id="another", max_action_submissions=36)
    expect_error(lambda: acquire(ledger, changed, require_existing=True),
                 "AUTHORIZATION_ALREADY_CONSUMED")
    expect_error(lambda: acquire(root / "missing.json", record, require_existing=True),
                 "AUTHORIZATION_LEDGER_MISSING")
    require(not (root / "missing.json").exists(), "missing formal registry was auto-created")
    corrupt = root / "corrupt.json"; corrupt.write_text("not-json", encoding="utf-8")
    expect_error(lambda: acquire(corrupt, record, require_existing=True),
                 "Expecting value: line 1 column 1 (char 0)")
    # The formal shell's preflight path must consume and freeze the same
    # authorization bytes used by execute mode; it submits no Action.
    preflight = root / "m7_preflight"
    completed = subprocess.run([
        ROOT / "c4" / "run_c4_3_single_case_reference.sh",
        "--problem", m7_problem, "--authorization", m7_authorization,
        "--manifest-sha", m7_manifest_sha, "--output", preflight, "--preflight"],
        cwd=ROOT.parent, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    require(completed.returncode == 0, f"formal M7 preflight failed: {completed.stderr}")
    require((preflight / "pre_query_case_authorization.json").read_bytes() ==
            m7_authorization.read_bytes(), "formal preflight did not freeze exact authorization bytes")
    require((preflight / "authorized_action_budget.txt").read_text().strip() == "49" and
            (preflight / "authorized_batch_deadline_s.txt").read_text().strip() == "4800",
            "formal M7 budget/deadline did not reach the production entrypoint")
    return {"status": "PASS", "production_paths": [
        "run_c4_3_single_case_reference.sh --preflight",
        "reference_authorization_record.build_record", "reference_authorization_ledger.acquire"],
        "m7_budget": 49, "m7_deadline_s": 4800.0}


def g2_budget_deadline(root: Path, problem: Path, context: Path) -> dict:
    invalid = C3BatchCoordinator.create_new(
        problem, context, root / "invalid_deadline", FakeRunner(),
        "123e4567-e89b-42d3-a456-426614170001")
    expect_error(lambda: run_coordinator_after_prepare(
        invalid, graph_passed=True, h0_after_passed=True,
        planner_active=True, final_identity_passed=True,
        max_action_submissions=invalid.plan["legal_relation_count"] - 1),
        "ACTION_BUDGET_MISMATCH")
    runner = SlowRunner()
    coordinator = C3BatchCoordinator.create_new(
        problem, context, root / "deadline", runner,
        "123e4567-e89b-42d3-a456-426614170002", deadline_s=0.001)
    result = run_coordinator_after_prepare(
        coordinator, graph_passed=True, h0_after_passed=True,
        planner_active=True, final_identity_passed=True,
        max_action_submissions=coordinator.plan["legal_relation_count"])
    require(result["deadline_exhausted"] is True and result["completed"] is False,
            "deadline did not stop the actual coordinator")
    require(coordinator.runner_invocation_count <= 1,
            "runner was called again after deadline exhaustion")
    return {"status": "PASS", "legal_relation_count": coordinator.plan["legal_relation_count"],
            "runner_invocation_count": coordinator.runner_invocation_count}


def g3_cleanup(root: Path) -> dict:
    bindir = root / "g3_bin"; bindir.mkdir(); state = root / "g3_state"
    docker = bindir / "docker"
    write_executable(docker, '''
case "$1 $2" in
  "container ls")
    [[ "${DOCKER_QUERY_FAIL:-0}" != 1 ]] || exit 9
    [[ ! -f "${DOCKER_STATE}" ]] || printf 'abc123 %s\\n' "${DOCKER_NAME}"
    ;;
  "rm -f") rm -f "${DOCKER_STATE}" ;;
  *) exit 8 ;;
esac
''')
    env = dict(os.environ, PATH=str(bindir) + ":" + os.environ["PATH"],
               DOCKER_STATE=str(state), DOCKER_NAME="formal_container")
    script = ROOT / "c4" / "docker_cleanup_guard.sh"
    status_file = root / "cleanup_status.txt"
    absent = subprocess.run([script, "formal_container", "--status-file", status_file], env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    require(absent.returncode == 0 and "CONFIRMED_ABSENT" in absent.stdout and
            status_file.read_text().strip() == "PASS",
            f"successful absence query failed: {absent.stderr}")
    status_file.unlink()
    failed = subprocess.run([script, "formal_container"], env=dict(env, DOCKER_QUERY_FAIL="1"),
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    require(failed.returncode != 0 and "QUERY_FAILED" in failed.stderr,
            "empty output from a failed Docker query was accepted")
    require(not status_file.exists(), "failed query created a cleanup PASS status")
    state.write_text("present")
    removed = subprocess.run([script, "formal_container", "--status-file", status_file], env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    require(removed.returncode == 0 and not state.exists() and "REMOVED" in removed.stdout and
            status_file.read_text().strip() == "PASS",
            f"container removal was not confirmed: {removed.stderr}")
    return {"status": "PASS", "production_entrypoint": str(script)}


def g4_risk(root: Path) -> dict:
    test_root = Path(tempfile.mkdtemp(prefix="tag_ch2_cr5_g4_", dir="/home/robot"))
    try:
        output = test_root / "output"; output.mkdir()
        protected = test_root / "protected"; protected.mkdir()
        child = output / "protected_child"; child.mkdir()
        bindir = root / "g4_bin"; bindir.mkdir(); log = root / "docker_args.txt"
        write_executable(bindir / "docker", '''
if [[ "$1 $2" == "image inspect" ]]; then
  printf '%s\\n' 'sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59'; exit 0
fi
printf '%s\\n' "$*" > "${DOCKER_ARGS_LOG}"
''')
        base = dict(os.environ, PATH=str(bindir) + ":" + os.environ["PATH"],
                    DOCKER_ARGS_LOG=str(log),
                    TAG_CH2_RISK_TOOL="/tmp/tag_ch2_risk_export_worker",
                    TAG_CH2_RISK_OUTPUT_DIR=str(output),
                    TAG_CH2_RISK_IMAGE_ID="sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59")
        script = ROOT / "c4" / "run_c4_risk_tools_in_container.sh"
        inside = subprocess.run([script], env=dict(base, TAG_CH2_RISK_PROTECTED_INPUTS=str(test_root)),
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        require(inside.returncode != 0 and "OVERLAPS" in inside.stderr,
                "output-inside-input overlap was accepted")
        contains = subprocess.run([script], env=dict(base, TAG_CH2_RISK_PROTECTED_INPUTS=str(child)),
                                  text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        require(contains.returncode != 0 and "OVERLAPS" in contains.stderr,
                "input-inside-output overlap was accepted")
        valid = subprocess.run([script], env=dict(base, TAG_CH2_RISK_PROTECTED_INPUTS=str(protected)),
                               text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        require(valid.returncode == 0, f"valid risk invocation failed: {valid.stderr}")
        arguments = log.read_text()
        image_id = "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59"
        require(image_id in arguments and "autonomous-exploration-benchmark:jazzy-harmonic" not in arguments,
                "docker run did not use the verified image ID")
        return {"status": "PASS", "production_entrypoint": str(script),
                "docker_run_image": image_id}
    finally:
        shutil.rmtree(test_root)


def g5_evidence_failure(root: Path, problem: Path, context: Path) -> dict:
    runner = FakeRunner(mode="negative_success_cost")
    coordinator = C3BatchCoordinator.create_new(
        problem, context, root / "evidence_failure", runner,
        "123e4567-e89b-42d3-a456-426614170003", deadline_s=10.0)
    expect_error(coordinator.run, "SUCCESS_EVIDENCE_INVALID")
    state = __import__("batch_attempt_contract").validate_batch(coordinator.batch_dir)
    require(state["recovery_required"] and state["committed_attempt_count"] == 0,
            "evidence failure did not propagate to the formal batch state")
    return {"status": "PASS", "failure_category": "SUCCESS_EVIDENCE_INVALID",
            "committed_attempt_count": 0}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--m7-problem", type=Path, required=True)
    parser.add_argument("--m7-authorization", type=Path, required=True)
    parser.add_argument("--m7-manifest-sha", required=True)
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tag_ch2_cr5_gates_") as temporary:
        root = Path(temporary)
        results = {
            "schema": "tag_ch2_cr5_production_gate_test_v1",
            "evidence_type": "SYNTHETIC_TEST",
            "real_action_submitted": False,
            "G1": g1_authorization(root, args.m7_problem, args.m7_authorization,
                                    args.m7_manifest_sha),
            "G2": g2_budget_deadline(root, args.problem, args.context),
            "G3": g3_cleanup(root),
            "G4": g4_risk(root),
            "G5": g5_evidence_failure(root, args.problem, args.context),
        }
    results["status"] = "PASS" if all(results[key]["status"] == "PASS" for key in ("G1","G2","G3","G4","G5")) else "FAIL"
    payload = json.dumps(results, indent=2, sort_keys=True) + "\n"
    if args.result:
        args.result.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if results["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
