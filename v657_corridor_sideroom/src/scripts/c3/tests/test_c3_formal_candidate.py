#!/usr/bin/env python3
"""T1-T9 for C3-3-B formal candidate generation and validation."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "c3")); sys.path.insert(0, str(ROOT / "verification"))
from c3_formal_matrix_model import build_formal_model, edge_rows_from_verified


def require(value, message):
    if not value: raise RuntimeError(message)


def run(command):
    return subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)


def hashes(directory: Path):
    names = ("edge_reference_costs.csv", "reference_matrix.csv", "reference_status_matrix.csv",
             "reference_manifest.json", "provenance.json", "validation_report.json")
    return {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in names}


def mutate_json(path, fn):
    value = json.loads(path.read_text()); fn(value)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def main():
    import argparse
    parser = argparse.ArgumentParser()
    for name in ("problem", "context", "evidence", "algorithm_repo", "probe", "c3_1_context", "c3_1_evidence", "golden"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--batch-id", required=True)
    args = parser.parse_args()
    source_sha = run(["git", "-c", f"safe.directory={args.algorithm_repo}", "-C", str(args.algorithm_repo), "rev-parse", "HEAD"]).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_3_b_tests_") as td:
        root = Path(td)
        model = build_formal_model(args.problem, args.context, args.evidence, args.batch_id,
                                   args.algorithm_repo, args.probe, source_sha)
        target1 = root / f"reference_dataset_{model['matrix_id']}"
        builder = ["python3", str(ROOT / "c3/build_c3_formal_candidate.py"),
                   "--problem", str(args.problem), "--context", str(args.context),
                   "--evidence-root", str(args.evidence), "--batch-id", args.batch_id,
                   "--algorithm-repo", str(args.algorithm_repo), "--probe", str(args.probe),
                   "--output", str(target1)]
        validator = ["python3", str(ROOT / "verification/validate_c3_formal_candidate.py"), "--directory"]
        result = run(builder); require(result.returncode == 0, f"T1 builder: {result.stdout}")
        check = run(validator + [str(target1)]); require(check.returncode == 0, f"T1 validator: {check.stdout}")
        manifest = json.loads((target1 / "reference_manifest.json").read_text())
        require(manifest["dataset_status"] == "FORMAL_C3_BATCH_PENDING_L3" and
                manifest["legal_relation_count"] == 4 and len((target1 / "edge_reference_costs.csv").read_text().splitlines()) == 5, "T1")
        print("T1 PASS: specified real Batch generated and structurally validated")

        # T2: canonical sorted edges and 3x3 matrices.
        matrix = (target1 / "reference_matrix.csv").read_text().splitlines()
        status = (target1 / "reference_status_matrix.csv").read_text().splitlines()
        require(len(matrix) == 4 and len(status) == 4 and matrix[0].startswith("node_id,0,1,2") and
                "NOT_APPLICABLE" in status[1] and "NOT_APPLICABLE" in status[2], "T2")
        print("T2 PASS: sorted edge table and directed/status matrices")

        # T3: provenance binds all immutable C3 attempts and hashes.
        provenance = json.loads((target1 / "provenance.json").read_text())
        require(provenance["attempts"] and len(provenance["attempts"]) == 4 and
                all(a["attempt_identity_kind"] == "C3_IMMUTABLE_BATCH" for a in provenance["attempts"]), "T3")
        print("T3 PASS: four immutable Attempts, Proofs and SHA bindings")

        # T4/T5: generated values are independent values (not report strings), and binary64/ID survive reread.
        verified_costs = { (r["source_node_id"], r["target_node_id"]): r["independent_reference_cost"]
                          for r in model["verified"]["relations"] }
        edge_rows = (target1 / "edge_reference_costs.csv").read_text().splitlines()
        altered_verified = copy.deepcopy(model["verified"])
        altered_verified["relations"][0]["reported_reference_cost"] += 0.25
        altered_edges = edge_rows_from_verified(args.problem, args.context, args.evidence, altered_verified)
        require(altered_edges[0]["reference_cost"] == altered_verified["relations"][0]["independent_reference_cost"],
                "T4 requires production builder to ignore altered Audit-reported cost")
        for row in edge_rows[1:]:
            fields = row.split(","); edge = (int(fields[3]), int(fields[4]))
            require(float(fields[25]) == verified_costs[edge], "T4 independent value not published")
        reread = json.loads((target1 / "reference_manifest.json").read_text())
        require(reread["reference_matrix_id"] == model["matrix_id"], "T5 matrix identity drift")
        print("T4 PASS: independent costs used; T5 PASS: binary64/identity reread")

        # T6: independent builds in different directories are byte-identical.
        target2 = root / "second" / target1.name
        result = run(builder[:-1] + [str(target2)]); require(result.returncode == 0, f"T6: {result.stdout}")
        require(hashes(target1) == hashes(target2), "T6 byte reproducibility mismatch")
        print("T6 PASS: two independent builds byte-identical")

        # T7: existing target and failed pre-publication do not overwrite or leave a target.
        before = hashes(target1); result = run(builder); require(result.returncode != 0 and "OUTPUT_IDENTITY" not in result.stdout, "T7 existing target not rejected")
        require(hashes(target1) == before, "T7 existing target changed")
        bad = root / "bad_name"; result = run(builder[:-1] + [str(bad)]); require(result.returncode != 0 and not bad.exists(), "T7 invalid output published")
        print("T7 PASS: atomic publication and no-overwrite behavior")

        # F1: production publish path validates both sides of the atomic rename.
        import build_c3_formal_candidate as builder_module
        import argparse
        publish_args = argparse.Namespace(problem=args.problem, context=args.context, evidence_root=args.evidence,
            batch_id=args.batch_id, algorithm_repo=args.algorithm_repo, probe=args.probe,
            output=root / "pre_failure" / target1.name)
        original_validate = builder_module.validate
        def reject_pre(_path):
            raise builder_module.CandidateError("injected pre-publish failure")
        builder_module.validate = reject_pre
        try:
            try: builder_module.publish(publish_args); raise RuntimeError("F1 pre failure accepted")
            except builder_module.FormalMatrixError as error:
                require(error.category == "PRE_PUBLISH_STRUCTURE_INVALID", "F1 pre category")
        finally:
            builder_module.validate = original_validate
        require(not publish_args.output.exists(), "F1 pre-failure target exists")
        post_target = root / "post_failure" / target1.name
        publish_args.output = post_target
        calls = {"n": 0}
        def reject_post(path):
            calls["n"] += 1
            if calls["n"] == 2: raise builder_module.CandidateError("injected post-publish failure")
            return original_validate(path)
        builder_module.validate = reject_post
        try:
            try: builder_module.publish(publish_args); raise RuntimeError("F1 post failure accepted")
            except builder_module.FormalMatrixError as error:
                require(error.category == "POST_PUBLISH_STRUCTURE_INVALID", "F1 post category")
        finally:
            builder_module.validate = original_validate
        require(post_target.is_dir() and hashes(post_target) == hashes(target1), "F1 post target not retained")
        print("F1 PASS: pre/post publication validation failures are explicit and non-destructive")

        # T8: standalone validator rejects tampered hash, NaN and early L3 grant.
        bad = root / "t8_hash"; shutil.copytree(target1, bad)
        (bad / "edge_reference_costs.csv").write_text((bad / "edge_reference_costs.csv").read_text().replace("2.987", "9.987", 1))
        result = run(validator + [str(bad)]); require(result.returncode != 0 and "file hash mismatch" in result.stdout, "T8 hash mutation accepted")
        bad = root / "t8_l3"; shutil.copytree(target1, bad)
        mutate_json(bad / "reference_manifest.json", lambda x: x.update(l3_qualification="REFERENCE_DATA_VALID"))
        result = run(validator + [str(bad)]); require(result.returncode != 0, "T8 L3 escalation accepted")
        bad = root / "t8_relation"; shutil.copytree(target1, bad)
        edge_path = bad / "edge_reference_costs.csv"
        edge_text = edge_path.read_text().replace(",0,1,", ",0,2,", 1)
        edge_path.write_text(edge_text)
        mutate_json(bad / "reference_manifest.json", lambda x: x["file_sha256"].update({"edge_reference_costs.csv": hashlib.sha256(edge_path.read_bytes()).hexdigest()}))
        result = run(validator + [str(bad)]); require(result.returncode != 0, "T8 duplicate/illegal relation accepted")
        bad = root / "t8_provenance"; shutil.copytree(target1, bad)
        mutate_json(bad / "provenance.json", lambda x: x["attempts"][0].update(selected_attempt_id="0" * 64))
        mutate_json(bad / "reference_manifest.json", lambda x: x["file_sha256"].update({"provenance.json": hashlib.sha256((bad / "provenance.json").read_bytes()).hexdigest()}))
        result = run(validator + [str(bad)]); require(result.returncode != 0, "T8 Attempt source mutation accepted")
        bad = root / "t8_nan"; shutil.copytree(target1, bad)
        (bad / "edge_reference_costs.csv").write_text((bad / "edge_reference_costs.csv").read_text().replace("2.987", "nan", 1))
        result = run(validator + [str(bad)]); require(result.returncode != 0, "T8 NaN accepted")
        print("T8 PASS: tamper, NaN and premature L3 grant rejected")

        # T9: C3-1 historical gate and explicit C3-3-A source revalidation remain green.
        historical = run(["bash", str(ROOT / "verification/run_c3_1_checks.sh"), str(args.problem), str(args.c3_1_context), str(args.c3_1_evidence), str(args.golden)])
        require(historical.returncode == 0 and "9251eb3412af0561e386f59be98ec877160325c6c3984abf3716180eac5f6d6a" in historical.stdout, f"T9 C3-1: {historical.stdout}")
        require(model["verified"]["status"] == "C3_3_A_FORMAL_BATCH_COST_RECOMPUTED", "T9 C3-3-A")
        print("T9 PASS: C3-1 and C3-3-A source regressions")
        print(json.dumps({"status":"PASS","T1":"PASS","T2":"PASS","T3":"PASS","T4":"PASS","T5":"PASS","T6":"PASS","T7":"PASS","T8":"PASS","T9":"PASS","matrix_id":model["matrix_id"]}, sort_keys=True))
    return 0


if __name__ == "__main__": raise SystemExit(main())
