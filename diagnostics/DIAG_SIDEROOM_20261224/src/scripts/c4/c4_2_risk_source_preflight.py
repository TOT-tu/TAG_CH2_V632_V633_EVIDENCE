#!/usr/bin/env python3
"""Offline C4-2 source binding preflight; never computes risk features."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3"),
                str(ROOT / "scripts/verification")]

from c1_problem_reader import c1, plain, read_c1_problem
from reference_context import content_payload, identity, validate_context
from validate_c3_l3_qualification import validate_package


TASK_ID = "TAG_CH2-C4-2-A"


def require(value: bool, message: str) -> None:
    if not value:
        raise ValueError(message)


def save(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False,
                               allow_nan=False) + "\n", encoding="utf-8")


def inventory(directory: Path) -> dict[str, str]:
    root = Path(directory).resolve()
    result = {}
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        require(not path.is_symlink(), f"UNSAFE_SOURCE_FILE:{path}")
        result[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _inside(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def validate_output_path(output: Path, protected_sources: tuple[Path, ...]) -> Path:
    """Reject existing outputs and paths resolving inside immutable sources."""
    output = Path(output)
    if os.path.lexists(output):
        raise ValueError("OUTPUT_ALREADY_EXISTS")
    resolved = output.resolve(strict=False)
    for source in protected_sources:
        protected = Path(source).resolve(strict=True)
        if resolved == protected or _inside(resolved, protected):
            raise ValueError("OUTPUT_INSIDE_PROTECTED_SOURCE")
    return resolved


def _external_evidence_access_failure(error: OSError, args: argparse.Namespace) -> bool:
    """Allow only explicit inaccessible files inside the declared evidence root."""
    if not isinstance(error, (PermissionError, FileNotFoundError)) or not error.filename:
        return False
    failed = Path(error.filename).resolve(strict=False)
    evidence = Path(args.full_evidence_root).resolve(strict=False)
    protected = tuple(Path(value).resolve(strict=True) for value in
                      (args.problem, args.context, args.dataset, args.qualification))
    return _inside(failed, evidence) and not any(
        failed == source or _inside(failed, source) for source in protected)


def validate_risk_configuration(values: dict) -> dict:
    names = ("risk_weight_occupied", "risk_weight_unknown", "risk_weight_navigation_cost")
    width = values.get("corridor_half_width_m")
    threshold = values.get("occupied_threshold")
    weights = {name: values.get(name) for name in names}
    require(type(width) in (int, float) and not isinstance(width, bool) and
            math.isfinite(width) and width > 0, "INVALID_CORRIDOR_HALF_WIDTH")
    require(type(threshold) is int and not isinstance(threshold, bool) and
            0 <= threshold <= 100, "INVALID_OCCUPIED_THRESHOLD")
    require(all(type(value) in (int, float) and not isinstance(value, bool) and
                math.isfinite(value) and value >= 0 for value in weights.values()),
            "INVALID_RISK_WEIGHT")
    total = sum(float(value) for value in weights.values())
    require(abs(total - 1.0) <= 1e-12, "INVALID_RISK_WEIGHT_SUM")
    return {"status": "PASS", "source": "C1/query_configuration.json",
            "corridor_half_width_m": width, "occupied_threshold": threshold,
            **weights, "weight_sum": total,
            "risk_configuration_id": "NOT_DEFINED_PENDING_C4_2_B"}


def map_binding(policy: str, occupancy_source: Path, costmap_source: Path,
                occupancy_meta: dict, occupancy_raw: bytes,
                costmap_meta: dict, costmap_raw: bytes) -> dict:
    occupancy_payload = content_payload(occupancy_meta, occupancy_raw, "occupancy")
    costmap_payload = content_payload(costmap_meta, costmap_raw, "costmap")
    return {"policy": policy, "occupancy_source": str(occupancy_source.resolve()),
            "costmap_source": str(costmap_source.resolve()),
            "occupancy_content_id": identity(occupancy_payload),
            "costmap_content_id": identity(costmap_payload),
            "occupancy_raw_sha256": c1.sha(occupancy_raw),
            "costmap_raw_sha256": c1.sha(costmap_raw),
            "occupancy_frame_id": occupancy_payload["frame_id"],
            "costmap_frame_id": costmap_payload["frame_id"],
            "occupancy_geometry": occupancy_payload["geometry"],
            "costmap_geometry": costmap_payload["geometry"],
            "occupancy_cell_count": len(occupancy_raw),
            "costmap_cell_count": len(costmap_raw), "source_validation": "PASS"}


def relation_bindings(problem) -> list[dict]:
    relations = [plain(value) for value in problem.loaded["relations"]]
    candidates = plain(problem.loaded["candidates"]["candidates"])
    m = len(candidates)
    expected = {(0, target) for target in range(1, m + 1)} | {
        (source, target) for source in range(1, m + 1)
        for target in range(1, m + 1) if source != target}
    actual = {(int(row["source_node_id"]), int(row["target_node_id"])) for row in relations}
    require(len(relations) == m * m and actual == expected, "LEGAL_RELATION_COVERAGE_INVALID")
    start_tolerance = float(problem.loaded["configuration"]["values"]["start_tolerance_m"])
    goal_tolerance = float(problem.loaded["configuration"]["values"]["goal_tolerance_m"])
    output = []
    for row in sorted(relations, key=lambda item: (int(item["source_node_id"]),
                                                   int(item["target_node_id"]))):
        start_delta = math.hypot(float(row["source_x"]) - float(row["requested_start_x"]),
                                 float(row["source_y"]) - float(row["requested_start_y"]))
        goal_delta = math.hypot(float(row["target_x"]) - float(row["requested_goal_x"]),
                                float(row["target_y"]) - float(row["requested_goal_y"]))
        require(start_delta <= start_tolerance and goal_delta <= goal_tolerance,
                "RELATION_REQUEST_ENDPOINT_MISMATCH")
        output.append({"source_node_id": int(row["source_node_id"]),
                       "target_node_id": int(row["target_node_id"]),
                       "relation_identity": c1.sha(c1.encoded(row)),
                       "source": {"x": float(row["source_x"]), "y": float(row["source_y"])},
                       "target": {"x": float(row["target_x"]), "y": float(row["target_y"])},
                       "requested_start": {"x": float(row["requested_start_x"]),
                                           "y": float(row["requested_start_y"])},
                       "requested_goal": {"x": float(row["requested_goal_x"]),
                                          "y": float(row["requested_goal_y"])},
                       "start_endpoint_delta_m": start_delta,
                       "goal_endpoint_delta_m": goal_delta,
                       "start_tolerance_m": start_tolerance,
                       "goal_tolerance_m": goal_tolerance,
                       "endpoint_binding_status": "PASS"})
    require(len({item["relation_identity"] for item in output}) == m * m,
            "RELATION_IDENTITY_NOT_UNIQUE")
    return output


def preflight(args: argparse.Namespace, full_validator=validate_package) -> dict:
    require((args.full_evidence_root is None) == (args.probe is None),
            "FULL_EVIDENCE_PARAMETERS_INCOMPLETE")
    sources = (args.problem, args.context, args.dataset, args.qualification)
    before = {str(path.resolve()): inventory(path) for path in sources}
    problem = read_c1_problem(args.problem)
    require(problem.problem_id == args.problem_id, "PROBLEM_ID_MISMATCH")
    context_report = validate_context(args.context, problem.directory, controlled=True)
    context_manifest = c1.strict_json(args.context / "context_manifest.json")
    require(context_manifest["reference_context_id"] == args.reference_context_id,
            "REFERENCE_CONTEXT_ID_MISMATCH")
    dataset_manifest = c1.strict_json(args.dataset / "reference_manifest.json")
    require(dataset_manifest["problem_id"] == problem.problem_id and
            dataset_manifest["reference_context_id"] == args.reference_context_id and
            dataset_manifest["reference_matrix_id"] == args.reference_matrix_id and
            dataset_manifest["batch_id"] == args.batch_id, "C3_DATASET_IDENTITY_MISMATCH")
    structure = validate_package(args.qualification, args.dataset, mode="structure")
    require(structure["qualification_status"] == "REFERENCE_DATA_VALID",
            "L3_QUALIFICATION_INVALID")
    l3 = {"structure": structure, "l3_recheck_level": "STRUCTURE_VERIFIED",
          "full_evidence_status": "FULL_EVIDENCE_RECHECK_NOT_PERFORMED"}
    if args.full_evidence_root is not None:
        try:
            full = full_validator(args.qualification, args.dataset, mode="full",
                                  problem=args.problem, context=args.context,
                                  evidence_root=args.full_evidence_root,
                                  batch_id=args.batch_id, algorithm_repo=args.algorithm_repo,
                                  probe=args.probe)
            require(full.get("status") == "PASS" and
                    full.get("verification_level") == "FULL_EVIDENCE_VERIFIED" and
                    full.get("full_evidence_status") == "PASS",
                    "FULL_EVIDENCE_RESULT_INVALID")
            l3.update({"full": full, "l3_recheck_level": "FULL_EVIDENCE_VERIFIED",
                       "full_evidence_status": "PASS"})
        except (PermissionError, FileNotFoundError) as error:
            if not _external_evidence_access_failure(error, args):
                raise
            l3["full_evidence_error"] = {
                "type": type(error).__name__, "path": str(error.filename),
                "reason": str(error), "classification": "EXTERNAL_EVIDENCE_INACCESSIBLE"}

    maps = plain(problem.loaded["maps"])
    risk_a = map_binding("ORIGINAL_FROZEN_INPUT", args.problem / "occupancy_grid.bin",
                         args.problem / "raw_costmap.bin", maps["occupancy"],
                         problem.occupancy, maps["cost"], problem.raw_costmap)
    controlled_occ = c1.strict_json(args.context / "controlled_occupancy_identity.json")
    controlled_cost = c1.strict_json(args.context / "controlled_costmap_identity.json")
    controlled_raw = (args.context / "controlled_costmap.bin").read_bytes()
    risk_b = map_binding("CONTROLLED_INPUT_VARIANT", args.problem / "occupancy_grid.bin",
                         args.context / "controlled_costmap.bin", controlled_occ["source_metadata"],
                         problem.occupancy, controlled_cost["metadata"], controlled_raw)
    require(risk_b["occupancy_content_id"] == controlled_occ["content_id"] and
            risk_b["costmap_content_id"] == controlled_cost["content_id"],
            "CONTROLLED_MAP_CONTENT_ID_MISMATCH")
    relations = relation_bindings(problem)
    dataset_relations = sorted(dataset_manifest["identity_payload"]["relations"],
                               key=lambda item: (item["source_node_id"], item["target_node_id"]))
    require([(item["source_node_id"], item["target_node_id"], item["relation_identity"])
             for item in relations] ==
            [(item["source_node_id"], item["target_node_id"], item["relation_identity"])
             for item in dataset_relations], "C3_RELATION_BINDING_MISMATCH")
    risk_config = validate_risk_configuration(plain(problem.loaded["configuration"]["values"]))
    after = {str(path.resolve()): inventory(path) for path in sources}
    require(before == after, "SOURCE_CHANGED_DURING_PREFLIGHT")
    algorithm_sha = subprocess.check_output(
        ["git", "-C", str(args.algorithm_repo), "rev-parse", "HEAD"], text=True).strip()
    return {"schema": "tag_ch2_c4_2_a_source_preflight_v1", "task_id": TASK_ID,
            "status": "PASS", "qualification": "SOURCE_PREFLIGHT_ONLY",
            "algorithm_git_sha": algorithm_sha,
            "preflight_source_sha256": c1.sha(Path(__file__).read_bytes()),
            "problem_id": problem.problem_id,
            "reference_context_id": args.reference_context_id,
            "reference_matrix_id": args.reference_matrix_id, "batch_id": args.batch_id,
            "candidate_count": len(problem.loaded["candidates"]["candidates"]),
            "planning_horizon": problem.manifest["effective_horizon"],
            "legal_relation_count": len(relations), "risk_A": risk_a, "risk_B": risk_b,
            "risk_configuration": risk_config, "directed_relation_bindings": relations,
            "l3_qualification": l3, "source_integrity": {"status": "PASS", "before": before,
                                                          "after": after},
            "context_validation": context_report, "blocking_issues": [],
            "risk_ready_A": "NOT_GRANTED", "risk_ready_B": "NOT_GRANTED"}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("problem", "context", "dataset", "qualification", "output", "algorithm-repo"):
        p.add_argument("--" + name, required=True, type=Path)
    p.add_argument("--problem-id", required=True); p.add_argument("--reference-context-id", required=True)
    p.add_argument("--reference-matrix-id", required=True); p.add_argument("--batch-id", required=True)
    p.add_argument("--full-evidence-root", type=Path); p.add_argument("--probe", type=Path)
    return p


def main() -> int:
    args = parser().parse_args()
    validate_output_path(args.output, (args.problem, args.context, args.dataset, args.qualification))
    result = preflight(args)
    args.output.mkdir(parents=True)
    save(args.output / "TAG_CH2_C4_2_A_SOURCE_PREFLIGHT.json", result)
    print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
