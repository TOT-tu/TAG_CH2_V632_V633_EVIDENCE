#!/usr/bin/env python3
"""Offline T1-T6 for C4-2-A source binding."""
from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3"),
                str(ROOT / "scripts/c4"), str(ROOT / "scripts/verification")]

from c1_problem_reader import read_c1_problem
from c4_2_risk_source_preflight import (
    inventory, preflight, validate_output_path, validate_risk_configuration)


PROBLEM_ID = "2c5ed321703c1576d290413717d6f6baf66afc16bedbc63f6e9e6a51fecc7478"
CONTEXT_ID = "0920e0f836a0fe42e225b65ffbe6a8a1984b2bf114b56241d0043fb5b6f84b9c"
MATRIX_ID = "cd5b9de54e422c4b65ba9c2a89636d93527cb17542e16cb3a55ebcd093ec43ae"
BATCH_ID = "d77dd6dc-a5e3-4039-9ef8-f6d40c31f076"


def rejected(callable_, marker: str) -> None:
    try:
        callable_()
    except Exception as error:
        assert marker in str(error), (marker, str(error))
    else:
        raise AssertionError(f"expected rejection: {marker}")


def main() -> int:
    p = argparse.ArgumentParser()
    for name in ("problem", "context", "dataset", "qualification", "algorithm-repo"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--full-evidence-root", type=Path, required=True)
    p.add_argument("--probe", type=Path, required=True)
    p.add_argument("--result", type=Path, required=True)
    args = p.parse_args()
    sources = (args.problem, args.context, args.dataset, args.qualification)
    before = {str(path.resolve()): inventory(path) for path in sources}
    ns = SimpleNamespace(problem=args.problem, context=args.context, dataset=args.dataset,
                         qualification=args.qualification, algorithm_repo=args.algorithm_repo,
                         problem_id=PROBLEM_ID, reference_context_id=CONTEXT_ID,
                         reference_matrix_id=MATRIX_ID, batch_id=BATCH_ID,
                         full_evidence_root=args.full_evidence_root, probe=args.probe)
    result = preflight(ns)
    assert result["problem_id"] == PROBLEM_ID and result["reference_context_id"] == CONTEXT_ID
    assert result["reference_matrix_id"] == MATRIX_ID and result["legal_relation_count"] == 4
    assert result["candidate_count"] == 2 and result["planning_horizon"] == 2
    assert result["l3_qualification"]["l3_recheck_level"] == "STRUCTURE_VERIFIED"
    assert result["l3_qualification"]["full_evidence_status"] == "FULL_EVIDENCE_RECHECK_NOT_PERFORMED"
    assert result["l3_qualification"]["full_evidence_error"]["classification"] == "EXTERNAL_EVIDENCE_INACCESSIBLE"
    print("T1 PASS")

    assert result["risk_A"]["policy"] == "ORIGINAL_FROZEN_INPUT"
    assert result["risk_B"]["policy"] == "CONTROLLED_INPUT_VARIANT"
    assert result["risk_A"]["costmap_source"].endswith("/raw_costmap.bin")
    assert result["risk_B"]["costmap_source"].endswith("/controlled_costmap.bin")
    assert result["risk_A"]["costmap_content_id"] != result["risk_B"]["costmap_content_id"]
    print("T2 PASS")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bad_problem = root / "problem"; shutil.copytree(args.problem, bad_problem)
        raw = bad_problem / "raw_costmap.bin"; raw.chmod(0o600)
        data = bytearray(raw.read_bytes()); data[0] ^= 1; raw.write_bytes(data)
        rejected(lambda: read_c1_problem(bad_problem), "file hash mismatch")
        bad_context = root / "context"; shutil.copytree(args.context, bad_context)
        identity = bad_context / "controlled_costmap_identity.json"
        identity.chmod(0o600)
        value = json.loads(identity.read_text()); value["content_id"] = "0" * 64
        identity.write_text(json.dumps(value))
        broken = copy.copy(ns); broken.context = bad_context
        rejected(lambda: preflight(broken), "context file hash")
    print("T3 PASS")

    edges = [(item["source_node_id"], item["target_node_id"])
             for item in result["directed_relation_bindings"]]
    assert edges == [(0, 1), (0, 2), (1, 2), (2, 1)]
    assert len({item["relation_identity"] for item in result["directed_relation_bindings"]}) == 4
    assert all(item["endpoint_binding_status"] == "PASS" for item in result["directed_relation_bindings"])
    print("T4 PASS")

    values = dict(read_c1_problem(args.problem).loaded["configuration"]["values"])
    assert validate_risk_configuration(values)["status"] == "PASS"
    for mutation, marker in (({"corridor_half_width_m": 0.0}, "INVALID_CORRIDOR_HALF_WIDTH"),
                             ({"occupied_threshold": 101}, "INVALID_OCCUPIED_THRESHOLD"),
                             ({"risk_weight_occupied": -0.1}, "INVALID_RISK_WEIGHT"),
                             ({"risk_weight_occupied": 0.9}, "INVALID_RISK_WEIGHT_SUM")):
        invalid = {**values, **mutation}
        rejected(lambda invalid=invalid: validate_risk_configuration(invalid), marker)
    print("T5 PASS")

    after = {str(path.resolve()): inventory(path) for path in sources}
    assert before == after == result["source_integrity"]["after"]
    print("T6 PASS")

    # P-T2: only an explicit full PASS may upgrade the recheck level.
    def full_pass(*_args, **_kwargs):
        return {"status": "PASS", "verification_level": "FULL_EVIDENCE_VERIFIED",
                "full_evidence_status": "PASS", "qualification_status": "REFERENCE_DATA_VALID"}
    upgraded = preflight(ns, full_validator=full_pass)
    assert upgraded["l3_qualification"]["l3_recheck_level"] == "FULL_EVIDENCE_VERIFIED"
    assert upgraded["l3_qualification"]["full_evidence_status"] == "PASS"
    print("P-T2 PASS")

    # P-T3/P-T4: access failures downgrade only inside the declared external root;
    # protected-source access and semantic verification errors remain fatal.
    permitted_path = args.full_evidence_root / "run/batches/batch_x/batch_manifest.json"
    def inaccessible(*_args, **_kwargs):
        raise PermissionError(13, "permission denied", str(permitted_path))
    limited = preflight(ns, full_validator=inaccessible)
    assert limited["l3_qualification"]["l3_recheck_level"] == "STRUCTURE_VERIFIED"
    assert limited["l3_qualification"]["full_evidence_error"]["path"] == str(permitted_path)
    def protected_inaccessible(*_args, **_kwargs):
        raise PermissionError(13, "permission denied", str(args.problem / "problem_manifest.json"))
    rejected(lambda: preflight(ns, full_validator=protected_inaccessible), "permission denied")
    for marker in ("CERTIFICATE_SOURCE_RECOMPUTATION_MISMATCH",
                   "EVIDENCE_INDEX_SOURCE_INVENTORY_MISMATCH"):
        def semantic_failure(*_args, marker=marker, **_kwargs):
            raise ValueError(marker)
        rejected(lambda semantic_failure=semantic_failure:
                 preflight(ns, full_validator=semantic_failure), marker)
    print("P-T3 PASS\nP-T4 PASS")

    # P-T5: full inputs are a strict pair; neither input remains a silent skip.
    missing_probe = copy.copy(ns); missing_probe.probe = None
    missing_root = copy.copy(ns); missing_root.full_evidence_root = None
    rejected(lambda: preflight(missing_probe), "FULL_EVIDENCE_PARAMETERS_INCOMPLETE")
    rejected(lambda: preflight(missing_root), "FULL_EVIDENCE_PARAMETERS_INCOMPLETE")
    structure_only = copy.copy(ns); structure_only.full_evidence_root = None; structure_only.probe = None
    assert preflight(structure_only)["l3_qualification"]["l3_recheck_level"] == "STRUCTURE_VERIFIED"
    print("P-T5 PASS")

    # P-T6: existing, dangling, direct and symlink-mediated protected outputs reject before writes.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp); protected = (args.problem, args.context, args.dataset, args.qualification)
        for source in protected:
            candidate = source / "c4_2_forbidden_output"
            rejected(lambda candidate=candidate: validate_output_path(candidate, protected),
                     "OUTPUT_INSIDE_PROTECTED_SOURCE")
            assert not candidate.exists()
        link = root / "source_link"; link.symlink_to(args.problem, target_is_directory=True)
        rejected(lambda: validate_output_path(link / "nested", protected),
                 "OUTPUT_INSIDE_PROTECTED_SOURCE")
        existing = root / "existing"; existing.mkdir()
        rejected(lambda: validate_output_path(existing, protected), "OUTPUT_ALREADY_EXISTS")
        dangling = root / "dangling"; dangling.symlink_to(root / "missing")
        rejected(lambda: validate_output_path(dangling, protected), "OUTPUT_ALREADY_EXISTS")
        safe = root / "safe"; assert validate_output_path(safe, protected) == safe.resolve(strict=False)
        assert not safe.exists()
    print("P-T6 PASS")

    final = {str(path.resolve()): inventory(path) for path in sources}
    assert before == final
    print("P-T7 PASS")
    args.result.write_text(json.dumps({"schema": "tag_ch2_c4_2_a_test_result_v1",
        "status": "PASS", "tests": {**{f"T{i}": "PASS" for i in range(1, 7)},
                                         **{f"P-T{i}": "PASS" for i in range(1, 8)}},
        "problem_id": PROBLEM_ID, "reference_context_id": CONTEXT_ID,
        "reference_matrix_id": MATRIX_ID, "batch_id": BATCH_ID,
        "l3_recheck_level": result["l3_qualification"]["l3_recheck_level"],
        "full_evidence_status": result["l3_qualification"]["full_evidence_status"],
        "original_sources_unchanged": True}, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
