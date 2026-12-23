#!/usr/bin/env python3
"""Production-entrypoint counterexamples for TAG_CH2_DATASET_V1."""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(value)
    return value


assembly = module("dataset_assembly", HERE / "dataset_assembly.py")
prepare = module("d_eval_prepare_input", ROOT / "scripts/d_eval/d_eval_prepare_input.py")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")


def expect_failure(callable_, expected: str) -> None:
    try:
        callable_()
    except Exception as error:
        if expected not in str(error):
            raise AssertionError(f"expected {expected}, got {error}") from error
        return
    raise AssertionError(f"expected rejection: {expected}")


def rewrite_csv(path: Path, transform) -> None:
    with path.open(newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        rows = list(reader); fields = reader.fieldnames
    transform(rows)
    with path.open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fields, lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)


def prepare_dataset_copy(dataset: Path, target: Path) -> tuple[Path, dict, dict]:
    shutil.copytree(dataset, target)
    case_path = target / "d2/case_manifest.json"
    dataset_path = target / "dataset_manifest.json"
    cases = json.loads(case_path.read_text())
    manifest = json.loads(dataset_path.read_text())
    return case_path, cases, manifest


def bind_case_manifest(target: Path, case_path: Path, cases: dict, manifest: dict) -> Path:
    save(case_path, cases)
    manifest["file_sha256"]["d2/case_manifest.json"] = digest(case_path)
    dataset_path = target / "dataset_manifest.json"; save(dataset_path, manifest)
    return dataset_path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    partial = next(case for case in config["cases"] if case["case_id"] == "EP05_M6")
    technical = next(case for case in config["cases"] if case["case_id"] == "EP04_M7")

    with tempfile.TemporaryDirectory(prefix="tag_ch2_dataset_test_") as temp_name:
        temp = Path(temp_name)
        # FIX-T1: a technical archive with category A and VALID historical
        # rows is not research-qualified without an actual source replay.
        assert technical["mode"] == "technical"
        assert technical.get("d2_candidate") is False
        assert json.loads((args.dataset / "qualification/case_eligibility_report.json").read_text())["d2_core_candidates"] == ["EP03_M2", "EP05_M2", "EP06_M2"]
        # DA-T2: a modified derived relation result cannot replace replay of
        # the immutable Batch/Attempt production evidence.
        altered_verification = temp / "relation_verification.json"
        shutil.copy2(partial["relation_verification"], altered_verification)
        value = json.loads(altered_verification.read_text())
        success = next(row for row in value["relations"] if row["effective_query_status"] == "SUCCESS")
        success["independent_reference_cost"] += 1.0
        save(altered_verification, value)
        altered_case = dict(partial); altered_case["relation_verification"] = str(altered_verification)
        expect_failure(lambda: assembly.verify_partial(altered_case),
                       "RELATION_VERIFICATION_REPLAY_MISMATCH")

        # DA-T3: a wrong risk policy is rejected by the same production
        # assembler path used for the final dataset.
        altered_risk = temp / "risk"; shutil.copytree(partial["risk_diagnostic"], altered_risk)
        rewrite_csv(altered_risk / "relation_risk_A.csv",
                    lambda rows: rows[0].__setitem__("risk_input_policy", "CONTROLLED_INPUT_VARIANT"))
        altered_case = dict(partial); altered_case["risk_diagnostic"] = str(altered_risk)
        expect_failure(lambda: assembly.verify_partial(altered_case),
                       "PARTIAL_RISK_ROW_IDENTITY_INVALID")

        # The final production tables preserve all 11 trusted failures and
        # never coerce them into finite D1 rows.
        no_path = list(csv.DictReader((args.dataset / "d1/trusted_no_valid_path.csv").open()))
        finite = list(csv.DictReader((args.dataset / "d1/finite_relations_extended.csv").open()))
        assert len(no_path) == 11
        no_path_ids = {(r["case_id"], r["relation_identity"]) for r in no_path}
        assert not any((r["case_id"], r["relation_identity"]) in no_path_ids for r in finite)

        # DA-T5: every formal core case is accepted through the production
        # Dataset -> certificate -> prepared-input chain.
        case_manifest = args.dataset / "d2/case_manifest.json"
        dataset_manifest = args.dataset / "dataset_manifest.json"
        case_obj = json.loads(case_manifest.read_text())
        assert {c["case_id"] for c in case_obj["cases"]} == {
            "EP03_M2", "EP05_M2", "EP06_M2"}
        for case in case_obj["cases"]:
            result = prepare.prepare(ROOT / "TAG_CH2_C4_3_ACCEPTED_EVIDENCE_V1.json",
                temp / ("prepared_" + case["case_id"]), case_manifest,
                case["case_id"], dataset_manifest)
            assert result["status"] == "PASS"
            assert result["l3_qualification_status"] == "REFERENCE_DATA_VALID"
            assert result["risk_qualification_status"] == "PASS"

        core_id = "EP03_M2"
        # Modified reference CSV remains rejected even when a caller rewrites
        # only the outer Dataset Manifest binding.
        target = temp / "tampered_reference"
        case_path, cases, manifest = prepare_dataset_copy(args.dataset, target)
        case = next(c for c in cases["cases"] if c["case_id"] == core_id)
        copied_reference = temp / "reference_dataset"; shutil.copytree(case["reference_dataset"], copied_reference)
        rewrite_csv(copied_reference / "edge_reference_costs.csv",
                    lambda rows: rows[0].__setitem__("reference_cost", str(float(rows[0]["reference_cost"]) + 1.0)))
        case["reference_dataset"] = str(copied_reference)
        dataset_path = bind_case_manifest(target, case_path, cases, manifest)
        expect_failure(lambda: prepare.prepare(ROOT / "TAG_CH2_C4_3_ACCEPTED_EVIDENCE_V1.json",
            temp / "reject_reference", case_path, core_id, dataset_path),
            "CANDIDATE_FILE_BINDING_INVALID")

        # A/B files with updated outer hashes still fail their semantic policy
        # identity, so a checksum-only implementation cannot pass this test.
        target = temp / "swapped_risk"
        case_path, cases, manifest = prepare_dataset_copy(args.dataset, target)
        case = next(c for c in cases["cases"] if c["case_id"] == core_id)
        risk_dir = temp / "risk_export"; shutil.copytree(case["risk_export"], risk_dir)
        a = (risk_dir / "risk_features_A.csv").read_bytes()
        b = (risk_dir / "risk_features_B.csv").read_bytes()
        (risk_dir / "risk_features_A.csv").write_bytes(b)
        (risk_dir / "risk_features_B.csv").write_bytes(a)
        qualification = json.loads(Path(case["risk_qualification"]).read_text())
        qualification["input_file_sha256"]["risk_features_A.csv"] = digest(risk_dir / "risk_features_A.csv")
        qualification["input_file_sha256"]["risk_features_B.csv"] = digest(risk_dir / "risk_features_B.csv")
        qualification_path = temp / "risk_qualification.json"; save(qualification_path, qualification)
        case["risk_export"] = str(risk_dir); case["risk_qualification"] = str(qualification_path)
        dataset_path = bind_case_manifest(target, case_path, cases, manifest)
        expect_failure(lambda: prepare.prepare(ROOT / "TAG_CH2_C4_3_ACCEPTED_EVIDENCE_V1.json",
            temp / "reject_policy", case_path, core_id, dataset_path),
            "RISK_ROW_IDENTITY_INVALID")

    print("DA-T2 relation replay/tamper PASS")
    print("DA-T3 risk identity counterexample PASS")
    print("DA-T5 formal preparation and semantic counterexamples PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
