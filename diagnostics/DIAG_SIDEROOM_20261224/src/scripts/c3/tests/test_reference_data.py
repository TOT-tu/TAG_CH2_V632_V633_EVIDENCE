#!/usr/bin/env python3
"""C3-1 closeout T1-T6: evidence, semantics, and atomic publication."""
from __future__ import annotations

import argparse
import copy
import csv
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

import sys
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "c3")); sys.path.insert(0, str(ROOT / "verification"))
from reference_data import ValidationError, independent_path_cost, sha_bytes
from validate_c3_reference import validate_dataset, validate_full, validate_validation_report


def require(condition: bool, message: str) -> None:
    if not condition: raise RuntimeError(message)


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def expect_fail(command: list[str], label: str, reason: str) -> None:
    result = run(command)
    require(result.returncode != 0, f"{label} unexpectedly passed\n{result.stdout}")
    require(reason in result.stdout, f"{label} wrong failure category; expected {reason!r}\n{result.stdout}")


def mutate_json(path: Path, fn) -> None:
    value = json.loads(path.read_text()); fn(value); path.write_text(json.dumps(value, indent=2) + "\n")


def refresh_hash(dataset: Path, name: str) -> None:
    manifest = json.loads((dataset / "reference_manifest.json").read_text())
    manifest["file_sha256"][name] = sha_bytes((dataset / name).read_bytes())
    (dataset / "reference_manifest.json").write_text(json.dumps(manifest, separators=(",", ":"), sort_keys=True) + "\n")


def cli(kind: str, directory: Path, args) -> list[str]:
    command = ["python3", str(ROOT / "verification/validate_c3_reference.py"), kind, "--directory", str(directory)]
    if kind == "full": command += ["--problem", str(args.problem), "--context", str(args.context), "--evidence", str(args.evidence)]
    return command


def evidence_cli(evidence: Path, args) -> list[str]:
    return ["python3", str(ROOT / "verification/validate_c3_reference.py"), "evidence",
            "--problem", str(args.problem), "--context", str(args.context), "--evidence", str(evidence)]


def make_failed_fixture(source: Path, target: Path) -> None:
    shutil.copytree(source, target)
    mutate_json(target / "run/run_result.json", lambda value: value.update(evidence_type="SYNTHETIC_TEST"))
    audit = target / "run/query_0/controlled_query_audit.json"
    def change(value):
        action = value["action"]
        action.update(status="NO_VALID_PATH", query_validity="L2_BASELINE_VERIFIED",
                      raw_action_terminal="ABORTED", planner_error_code=208,
                      reason="planner reported no valid path", raw_path=[], path_point_count=0,
                      path_validity="INVALID", path_polyline_length_m=None,
                      path_start=None, path_goal=None, start_endpoint_deviation_m=None,
                      goal_endpoint_deviation_m=None, refined_length_m=None,
                      reference_cost=None, unified_cost=None)
    mutate_json(audit, change)


def golden_and_boundaries(golden_binary: Path) -> None:
    golden = json.loads(subprocess.check_output([str(golden_binary)], text=True)); require(len(golden) >= 5, "missing C++ golden samples")
    for case in golden:
        request = {"start": {**case["start"], "frame_id": "map"}, "goal": {**case["goal"], "frame_id": "map"}, "target_information_gain": case["gain"]}
        action = {"path_frame_id": "map", "raw_path": case["path"]}
        config = {"cost_epsilon": case["epsilon"], "distance_weight": case["distance_weight"], "sensor_range_m": case["sensor_range"], "gain_exponent": case["gain_exponent"]}
        metrics = independent_path_cost(request, action, config)
        for field, cpp_field in (("lower_length_m", "lower_length"), ("refined_length_m", "refined_length"), ("lower_cost", "lower_cost"), ("reference_cost", "refined_cost")):
            require(abs(metrics[field] - case[cpp_field]) <= 1e-9 + 1e-9 * max(1.0, abs(case[cpp_field])), f"golden mismatch {case['name']} {field}")
    valid = {"start":{"x":0.0,"y":0.0,"frame_id":"map"}, "goal":{"x":0.0,"y":0.0,"frame_id":"map"}, "target_information_gain":1.0}
    cfg = {"cost_epsilon":1e-9,"distance_weight":1.0,"sensor_range_m":0.0,"gain_exponent":0.0}
    independent_path_cost(valid, {"path_frame_id":"map","raw_path":[{"x":0.0,"y":0.0}]}, cfg)
    bad = copy.deepcopy(valid); bad["goal"] = {"x":1.0,"y":0.0,"frame_id":"map"}
    try: independent_path_cost(bad, {"path_frame_id":"map","raw_path":[{"x":0.0,"y":0.0}]}, cfg)
    except ValidationError: pass
    else: raise RuntimeError("degenerate path accepted")


def main() -> int:
    parser = argparse.ArgumentParser()
    for name in ("problem", "context", "evidence", "golden"): parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_1_closeout_") as temporary:
        root = Path(temporary); sample = root / "C2_SAMPLE_DERIVED"
        build = ["python3", str(ROOT / "c3/build_reference_dataset.py"), "--problem", str(args.problem),
                 "--context", str(args.context), "--evidence", str(args.evidence), "--output", str(sample)]

        # T1: valid structure, full evidence, stable identity, four paths, golden parity, no L3.
        first = run(build); require(first.returncode == 0, f"T1 build failed: {first.stdout}")
        structure = validate_dataset(sample); full = validate_full(sample, args.problem, args.context, args.evidence)
        report = validate_validation_report(sample)
        require(structure["verification_level"] == "STRUCTURE_VERIFIED" and full["verification_level"] == "FULL_EVIDENCE_VERIFIED", "T1 layered validation failed")
        require(full["relation_count"] == 4 and full["l3_qualification"] == "NOT_GRANTED_IN_C3_1", "T1 qualification/count failed")
        require(full["reference_matrix_id"] == "9251eb3412af0561e386f59be98ec877160325c6c3984abf3716180eac5f6d6a", "T1 matrix identity drift")
        require(report["reference_matrix_id"] == full["reference_matrix_id"], "T1 validation report identity mismatch")
        golden_and_boundaries(args.golden)

        # T2: file integrity, provenance binding, audit/path binding.
        broken = root / "T2_hash"; shutil.copytree(sample, broken); mutate_json(broken / "provenance.json", lambda v: v.update(selection_policy="tampered"))
        expect_fail(cli("structure", broken, args), "T2 provenance hash", "manifest SHA-256 mismatch: provenance.json")
        broken = root / "T2_binding"; shutil.copytree(sample, broken); mutate_json(broken / "provenance.json", lambda v: v["attempts"][0].update(selected_attempt_id="tampered")); refresh_hash(broken, "provenance.json")
        expect_fail(cli("full", broken, args), "T2 attempt binding", "provenance/edge binding mismatch")
        broken = root / "T2_path"; shutil.copytree(sample, broken); mutate_json(broken / "provenance.json", lambda v: v["attempts"][0].update(path_xy_sha256="0" * 64)); refresh_hash(broken, "provenance.json")
        expect_fail(cli("structure", broken, args), "T2 path hash", "provenance/edge binding mismatch")
        altered = root / "T2_audit"; shutil.copytree(args.evidence, altered); mutate_json(altered / "run/query_0/controlled_query_audit.json", lambda v: v["action"].update(planner_message="content hash changed"))
        altered_command = cli("full", sample, args); altered_command[-1] = str(altered)
        expect_fail(altered_command, "T2 raw audit hash", "attempt_audit_sha256")
        missing_command = cli("full", sample, args); missing_command[-1] = str(root / "missing_evidence")
        expect_fail(missing_command, "T2 unavailable evidence", "EVIDENCE_UNAVAILABLE")

        # T3: exact request identity, Action contradictions, run registration, duplicates.
        copied = root / "T3_unified"; shutil.copytree(args.evidence, copied); mutate_json(copied / "run/controlled_request_0_1.json", lambda v: v["unified_cost"].update(w_d=1.0000000000000002))
        expect_fail(evidence_cli(copied, args), "T3 exact unified cost", "unified cost identity mismatch")
        copied = root / "T3_action"; shutil.copytree(args.evidence, copied); mutate_json(copied / "run/query_0/controlled_query_audit.json", lambda v: v["action"].update(planner_error_code=208, cleanup=2))
        expect_fail(evidence_cli(copied, args), "T3 Action contradiction", "Action cleanup is not complete")
        copied = root / "T3_run"; shutil.copytree(args.evidence, copied); mutate_json(copied / "run/run_result.json", lambda v: v["controlled_queries"][0].update(relation_index=1))
        expect_fail(evidence_cli(copied, args), "T3 run relation", "run/audit relation mismatch")
        copied = root / "T3_duplicate"; shutil.copytree(args.evidence, copied); shutil.copy2(copied / "run/controlled_request_0_1.json", copied / "run/controlled_request_duplicate.json")
        expect_fail(evidence_cli(copied, args), "T3 duplicate request", "duplicate controlled request")

        # Retain the original C3-1 evidence regressions alongside the closeout cases.
        copied = root / "T3_path"; shutil.copytree(args.evidence, copied); mutate_json(copied / "run/query_0/controlled_query_audit.json", lambda v: v["action"]["raw_path"][0].update(x=999.0))
        expect_fail(evidence_cli(copied, args), "T3 path mutation", "saved path_polyline_length_m mismatch")
        for label, mutation, reason in (
                ("gain", lambda v: v.update(target_information_gain=999), "target gain mismatch"),
                ("endpoint", lambda v: v["start"].update(x=999.0), "endpoint mismatch"),
                ("context", lambda v: v.update(reference_context_id="0" * 64), "request identity mismatch")):
            copied = root / f"T3_{label}"; shutil.copytree(args.evidence, copied); mutate_json(copied / "run/controlled_request_0_1.json", mutation)
            expect_fail(evidence_cli(copied, args), f"T3 {label}", reason)
        copied = root / "T3_missing_audit"; shutil.copytree(args.evidence, copied); (copied / "run/query_3/controlled_query_audit.json").unlink()
        expect_fail(evidence_cli(copied, args), "T3 missing audit", "registered audit is missing")
        copied = root / "T3_unregistered_audit"; shutil.copytree(args.evidence, copied); shutil.copytree(copied / "run/query_0", copied / "run/query_duplicate")
        expect_fail(evidence_cli(copied, args), "T3 unregistered audit", "unregistered or missing controlled query audit")
        copied = root / "T3_restore"; shutil.copytree(args.evidence, copied); mutate_json(copied / "run/query_0/controlled_query_audit.json", lambda v: v.pop("restore"))
        expect_fail(evidence_cli(copied, args), "T3 restore", "restore evidence incomplete")

        # T4 / CLOSEOUT-2 C2-2..C2-9: exact failure, cleanup, path, and evidence-level contracts.
        failed = root / "T4_failed"; make_failed_fixture(args.evidence, failed)
        okay = run(evidence_cli(failed, args)); require(okay.returncode == 0, f"T4 valid failed attempt rejected: {okay.stdout}")
        diagnostic = json.loads(okay.stdout)
        require(diagnostic["evidence_type"] == "SYNTHETIC_TEST" and diagnostic["formal_evidence_qualification"] == "NOT_GRANTED", "synthetic diagnostic evidence level was lost")
        wrong_code = root / "T4_wrong_code"; shutil.copytree(failed, wrong_code); mutate_json(wrong_code / "run/query_0/controlled_query_audit.json", lambda v: v["action"].update(planner_error_code=207))
        expect_fail(evidence_cli(wrong_code, args), "NO_VALID_PATH code 207", "final status/Planner error code mismatch")
        pending_cleanup = root / "T4_cleanup_1"; shutil.copytree(args.evidence, pending_cleanup); mutate_json(pending_cleanup / "run/query_0/controlled_query_audit.json", lambda v: v["action"].update(cleanup=1))
        expect_fail(evidence_cli(pending_cleanup, args), "SUCCESS cleanup pending", "Action cleanup is not complete: 1")
        confirmed_cleanup = root / "T4_cleanup_3"; shutil.copytree(failed, confirmed_cleanup)
        mutate_json(confirmed_cleanup / "run/query_0/controlled_query_audit.json", lambda v: v["action"].update(status="TIMEOUT", raw_action_terminal="CANCELED", planner_error_code=0, cleanup=3, reason="timeout locked; canceled terminal confirmed"))
        confirmed = run(evidence_cli(confirmed_cleanup, args)); require(confirmed.returncode == 0, f"confirmed cleanup fixture rejected: {confirmed.stdout}")
        forged = root / "T4_forged"; shutil.copytree(failed, forged); mutate_json(forged / "run/query_0/controlled_query_audit.json", lambda v: v["action"].update(status="SUCCESS"))
        expect_fail(evidence_cli(forged, args), "T4 forged success", "final status/Planner error code mismatch")
        residual = root / "T4_residual_path"; shutil.copytree(failed, residual); mutate_json(residual / "run/query_0/controlled_query_audit.json", lambda v: v["action"].update(path_point_count=3))
        expect_fail(evidence_cli(residual, args), "T4 residual path count", "failed Action retains successful path fields")
        synthetic_full = cli("full", sample, args); synthetic_full[-1] = str(failed)
        expect_fail(synthetic_full, "synthetic full evidence", "source evidence level is not REAL_ROS_VERIFIED")

        # T5: NOT_APPLICABLE numeric cell and failed edge finite cost are semantic failures.
        broken = root / "T5_matrix"; shutil.copytree(sample, broken)
        rows = list(csv.reader((broken / "reference_matrix.csv").open())); rows[1][1] = "1.0"
        with (broken / "reference_matrix.csv").open("w", newline="") as stream: csv.writer(stream, lineterminator="\n").writerows(rows)
        refresh_hash(broken, "reference_matrix.csv")
        expect_fail(cli("structure", broken, args), "T5 NOT_APPLICABLE finite", "reference matrix semantic/deterministic mismatch")
        broken = root / "T5_failed_cost"; shutil.copytree(sample, broken)
        with (broken / "edge_reference_costs.csv").open(newline="") as stream: rows = list(csv.DictReader(stream))
        rows[0]["final_status"] = "NO_VALID_PATH"; rows[0]["l2_query_validity"] = "L2_BASELINE_VERIFIED"; rows[0]["reference_cost"] = "1.0"; rows[0]["failure_reason"] = "failed"
        with (broken / "edge_reference_costs.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n"); writer.writeheader(); writer.writerows(rows)
        refresh_hash(broken, "edge_reference_costs.csv")
        expect_fail(cli("structure", broken, args), "T5 failed finite cost", "failed edge has finite cost or path evidence")

        # T6: no-replace publication, concurrency, full-evidence failure, no formal staging.
        before = sha_bytes((sample / "reference_manifest.json").read_bytes())
        expect_fail(build, "T6 existing target", "output exists; refusing overwrite")
        require(sha_bytes((sample / "reference_manifest.json").read_bytes()) == before, "T6 existing target changed")
        race = root / "race"; race_build = build[:-1] + [str(race)]
        p1 = subprocess.Popen(race_build, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        p2 = subprocess.Popen(race_build, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        o1, _ = p1.communicate(); o2, _ = p2.communicate()
        require(sorted((p1.returncode, p2.returncode)) == [0, 1], f"T6 race did not yield exactly one publisher: {p1.returncode}/{p2.returncode}\n{o1}\n{o2}")
        validate_full(race, args.problem, args.context, args.evidence)
        failed_target = root / "failed_target"; failed_build = build[:-3] + [str(failed), "--output", str(failed_target)]
        result = run(failed_build); require(result.returncode != 0 and "source evidence level is not REAL_ROS_VERIFIED" in result.stdout and not failed_target.exists(), "T6 synthetic evidence publication contract")
        invalid = root / "T6_invalid_evidence"; shutil.copytree(args.evidence, invalid); mutate_json(invalid / "run/query_0/controlled_query_audit.json", lambda v: v["action"].update(planner_error_code=208))
        invalid_target = root / "invalid_target"; invalid_build = build[:-3] + [str(invalid), "--output", str(invalid_target)]
        result = run(invalid_build); require(result.returncode != 0 and "final status/Planner error code mismatch" in result.stdout and not invalid_target.exists(), "T6 invalid full evidence created target")
        fake_stage = root / ".c2_sample_incomplete"; fake_stage.mkdir()
        expect_fail(cli("structure", fake_stage, args), "T6 staging not dataset", "missing required file")
        expect_fail(build + ["--formal"], "T6 formal publication disabled", "formal publishing is reserved for C3-3")

    print(json.dumps({"status":"PASS", "T1":"PASS", "T2":"PASS", "T3":"PASS", "T4":"PASS", "T5":"PASS", "T6":"PASS",
                      **{f"C2-{index}": "PASS" for index in range(1, 15)},
                      "matrix_id":"9251eb3412af0561e386f59be98ec877160325c6c3984abf3716180eac5f6d6a",
                      "l3_qualification":"NOT_GRANTED_IN_C3_1"}, sort_keys=True))
    return 0


if __name__ == "__main__": raise SystemExit(main())
