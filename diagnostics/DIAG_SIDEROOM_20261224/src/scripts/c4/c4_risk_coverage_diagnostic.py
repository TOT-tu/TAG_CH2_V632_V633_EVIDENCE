#!/usr/bin/env python3
"""Offline risk-coverage diagnostic over the existing fixed C1 Problems.

This tool is deliberately diagnostic-only.  It reads immutable C1 exports with
the strict loader and invokes the existing C++ risk worker; it does not create
reference data, alter qualification, or start ROS.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import statistics
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT / "scripts/c2"))
from c1_problem_reader import plain, read_c1_problem

STATUSES = ("VALID", "TRUNCATED", "EMPTY_CORRIDOR", "NO_VALID_COST")
EXPECTED_M = {1: 2, 2: 5, 5: 5, 6: 3, 7: 6}


def require(value: bool, message: str) -> None:
    if not value:
        raise ValueError(message)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def json_save(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True,
                               ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def finite(value: float) -> float:
    value = float(value)
    require(math.isfinite(value), "NONFINITE_VALUE")
    return value


def map_local(point: tuple[float, float], geometry: dict) -> tuple[float, float]:
    dx = point[0] - float(geometry["origin_x"])
    dy = point[1] - float(geometry["origin_y"])
    yaw = float(geometry.get("origin_yaw", 0.0))
    c, s = math.cos(yaw), math.sin(yaw)
    return c * dx + s * dy, -s * dx + c * dy


def boundary_distance(point: tuple[float, float], geometry: dict) -> tuple[float, bool]:
    x, y = map_local(point, geometry)
    width = float(geometry["width"]) * float(geometry["resolution"])
    height = float(geometry["height"]) * float(geometry["resolution"])
    return min(x, y, width - x, height - y), 0.0 <= x <= width and 0.0 <= y <= height


def relation_rows(problem) -> list[dict]:
    rows = [plain(row) for row in problem.loaded["relations"]]
    rows.sort(key=lambda row: (int(row["source_node_id"]), int(row["target_node_id"])))
    m = len(problem.loaded["candidates"]["candidates"])
    expected = {(0, j) for j in range(1, m + 1)} | {
        (i, j) for i in range(1, m + 1) for j in range(1, m + 1) if i != j}
    actual = {(int(row["source_node_id"]), int(row["target_node_id"])) for row in rows}
    require(len(rows) == m * m and actual == expected, "LEGAL_RELATION_COVERAGE_INVALID")
    return rows


def worker_request(path: Path, problem, rows: list[dict]) -> None:
    maps = plain(problem.loaded["maps"])
    occ = maps["occupancy"]["geometry"]
    cost = maps["cost"]["geometry"]
    values = plain(problem.loaded["configuration"])["values"]

    def geometry(label: str, item: dict) -> str:
        return f"{label} {item['width']} {item['height']} {finite(item['resolution']):.17g} " \
            f"{finite(item['origin_x']):.17g} {finite(item['origin_y']):.17g} " \
            f"{finite(item.get('origin_yaw', 0.0)):.17g}"

    lines = ["TAG_CH2_RISK_WORKER_V1", geometry("OCC", occ), geometry("COST", cost),
             "RISK " + " ".join((f"{finite(values['corridor_half_width_m']):.17g}",
                                  str(int(values["occupied_threshold"])),
                                  f"{finite(values['risk_weight_occupied']):.17g}",
                                  f"{finite(values['risk_weight_unknown']):.17g}",
                                  f"{finite(values['risk_weight_navigation_cost']):.17g}")),
             f"EDGE_COUNT {len(rows)}"]
    for row in rows:
        lines.append("EDGE {} {} {:.17g} {:.17g} {:.17g} {:.17g}".format(
            int(row["source_node_id"]), int(row["target_node_id"]),
            finite(row["requested_start_x"]), finite(row["requested_start_y"]),
            finite(row["requested_goal_x"]), finite(row["requested_goal_y"])))
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def optional(value: str) -> float | None:
    return None if value == "-" else finite(value)


def optional_count(value: str) -> int | None:
    return None if value == "-" else int(value)


def invoke_worker(worker: Path, request: Path, problem, rows: list[dict], docker_image: str | None) -> tuple[list[dict], str]:
    command = [str(worker), str(request), str(problem.directory / "occupancy_grid.bin"),
               str(problem.directory / "raw_costmap.bin")]
    if docker_image:
        require(str(request).startswith("/home/robot/") and str(worker).startswith("/home/robot/"),
                "DOCKER_PATH_MUST_BE_UNDER_HOME_ROBOT")
        command = ["docker", "run", "--rm", "--network", "none", "-v",
                   "/home/robot:/home/robot", docker_image] + command
    completed = subprocess.run(command,
                               text=True, capture_output=True, check=False)
    require(completed.returncode == 0, "WORKER_FAILED:" + completed.stderr.strip())
    lines = completed.stdout.splitlines()
    require(lines and lines[0] == "TAG_CH2_RISK_RESULT_V1", "BAD_WORKER_HEADER")
    require(len(lines) == len(rows) + 1, "WORKER_RESULT_COUNT_MISMATCH")
    output = []
    for expected, line in zip(rows, lines[1:]):
        fields = line.split()
        require(len(fields) == 15 and fields[0] == "RESULT", "BAD_WORKER_RESULT")
        source, target = int(fields[1]), int(fields[2])
        require((source, target) == (int(expected["source_node_id"]),
                                     int(expected["target_node_id"])), "WORKER_EDGE_ORDER_MISMATCH")
        status = fields[3]
        require(status in STATUSES, "BAD_FEATURE_STATUS")
        output.append({
            "source_node_id": source, "target_node_id": target,
            "feature_status": status,
            "corridor_cell_count": int(fields[4]),
            "occupied_cell_count": optional_count(fields[5]),
            "unknown_cell_count": optional_count(fields[6]),
            "occupied_ratio": optional(fields[7]),
            "unknown_ratio": optional(fields[8]),
            "valid_cost_sample_count": int(fields[9]),
            "cost_sample_coverage": optional(fields[10]),
            "cost_exposure": optional(fields[11]),
            "risk_score": optional(fields[12]),
            "failure_reason": "" if fields[14] == "-" else fields[14],
        })
    return output, completed.stdout


def category(row: dict) -> str:
    if row["episode_id"] == "EP02" and row["attempt_id"] == "EP02_ATTEMPT_01":
        return "IDENTITY_CONFLICT_TECHNICAL_DIAGNOSTIC"
    if row["episode_id"] == "EP02" and row["attempt_id"] == "EP02_ATTEMPT_RETRY_02":
        return "AUTHORIZED_RETRY_TECHNICAL_DIAGNOSTIC"
    return "EXISTING_FIXED_PROBLEM"


def median_or_none(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def generate_charts(output: Path, details: list[dict], problem_summary: list[dict], by_m: list[dict]) -> None:
    """Render diagnostic figures from the generated records, never from hand-entered values."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    statuses = list(STATUSES)
    x = np.arange(len(by_m))
    bottom = np.zeros(len(by_m))
    fig, ax = plt.subplots(figsize=(8, 5))
    for status in statuses:
        values = [sum(1 for row in details if int(row["M"]) == item["M"] and
                      row["actual_cpp_feature_status"] == status) for item in by_m]
        ax.bar(x, values, bottom=bottom, label=status)
        bottom += values
    ax.set_xticks(x, [str(item["M"]) for item in by_m]); ax.set_xlabel("M")
    ax.set_ylabel("directed relations"); ax.set_title("Risk status by candidate scale")
    ax.legend(); fig.tight_layout(); fig.savefig(output / "risk_status_by_M.png", dpi=140); plt.close(fig)

    ordered = sorted(problem_summary, key=lambda row: (int(row["M"]), row["problem_id"]))
    fig, ax = plt.subplots(figsize=(12, 5))
    colors = ["tab:green" if row["complete_risk_input"] else "tab:orange" for row in ordered]
    ax.bar(np.arange(len(ordered)), [row["valid_ratio"] for row in ordered], color=colors)
    ax.set_ylim(0, 1.05); ax.set_ylabel("VALID relation ratio"); ax.set_xlabel("Problem (ordered by M)")
    ax.set_title("Problem-level risk coverage (green=complete, orange=partial)")
    ax.set_xticks(np.arange(len(ordered)), [f"M{row['M']}:{row['problem_id'][:6]}" for row in ordered], rotation=75)
    fig.tight_layout(); fig.savefig(output / "problem_valid_ratio.png", dpi=140); plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 5))
    margins = [float(row["boundary_margin_m"]) for row in details]
    colors = ["tab:red" if row["actual_cpp_feature_status"] == "TRUNCATED" else "tab:blue" for row in details]
    ax.scatter(margins, np.arange(len(details)), c=colors, s=8)
    ax.axvline(0.0, color="black", linestyle="--", linewidth=1)
    ax.set_xlabel("minimum endpoint boundary margin (m)"); ax.set_ylabel("directed relation index")
    ax.set_title("Boundary margin versus C++ TRUNCATED status")
    fig.tight_layout(); fig.savefig(output / "boundary_margin_vs_truncation.png", dpi=140); plt.close(fig)

    coverage = [float(row["cost_sample_coverage"]) for row in details
                if row["actual_cpp_feature_status"] == "VALID" and row["cost_sample_coverage"] is not None]
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.hist(coverage, bins=20, range=(0, 1), color="tab:purple", edgecolor="white")
    ax.set_xlabel("valid cost sample coverage"); ax.set_ylabel("VALID relations")
    ax.set_title("Costmap coverage distribution (TRUNCATED excluded)")
    fig.tight_layout(); fig.savefig(output / "costmap_coverage_distribution.png", dpi=140); plt.close(fig)

    ep01 = next((row for row in problem_summary if row["M"] == 5 and row["episode_id"] == "EP01"), None)
    if ep01:
        source = Path(ep01["problem_source"])
        maps = json.loads((source / "map_identity.json").read_text(encoding="utf-8"))
        geometry = maps["occupancy"]["geometry"]
        raw = np.frombuffer((source / "occupancy_grid.bin").read_bytes(), dtype=np.uint8)
        grid = raw.reshape((int(geometry["height"]), int(geometry["width"]))).astype(float)
        grid[grid == 255] = np.nan
        fig, ax = plt.subplots(figsize=(9, 7))
        extent = [float(geometry["origin_x"]), float(geometry["origin_x"]) + float(geometry["width"]) * float(geometry["resolution"]),
                  float(geometry["origin_y"]), float(geometry["origin_y"]) + float(geometry["height"]) * float(geometry["resolution"])]
        ax.imshow(grid, origin="lower", extent=extent, cmap="gray_r", vmin=0, vmax=100, alpha=0.8)
        subset = [row for row in details if row["problem_id"] == ep01["problem_id"]]
        for row in subset:
            color = "tab:red" if row["actual_cpp_feature_status"] == "TRUNCATED" else "tab:green"
            ax.plot([float(row["source_x"]), float(row["target_x"])],
                    [float(row["source_y"]), float(row["target_y"])], color=color, alpha=0.20, linewidth=0.6)
        points = {(float(row["source_x"]), float(row["source_y"])) for row in subset} | \
            {(float(row["target_x"]), float(row["target_y"])) for row in subset}
        if points:
            px, py = zip(*points); ax.scatter(px, py, c="tab:blue", s=16, label="candidate/robot")
        ax.set_title("EP01 M=5 frozen occupancy and directed risk status")
        ax.set_xlabel("map x (m)"); ax.set_ylabel("map y (m)"); fig.tight_layout()
        fig.savefig(output / "EP01_M5_spatial_risk_status.png", dpi=150); plt.close(fig)


def quantiles(values: list[float]) -> dict:
    if not values:
        return {"min": None, "q1": None, "median": None, "mean": None, "q3": None, "max": None}
    ordered = sorted(values)
    q1, _, q3 = statistics.quantiles(ordered, n=4, method="inclusive") if len(ordered) > 1 else (ordered[0], ordered[0], ordered[0])
    return {"min": ordered[0], "q1": q1, "median": statistics.median(ordered),
            "mean": statistics.mean(ordered), "q3": q3, "max": ordered[-1]}


def run(args: argparse.Namespace) -> dict:
    output = Path(args.output).resolve()
    require(not output.exists(), "OUTPUT_ALREADY_EXISTS")
    output.mkdir(parents=True)
    detail_path = output / "risk_coverage_relation_details.csv"
    detail_fields = [
        "episode_id", "attempt_id", "run_id", "case_category", "problem_id",
        "problem_manifest_sha256", "problem_source", "M", "K", "source_node_id",
        "target_node_id", "source_x", "source_y", "target_x", "target_y",
        "source_boundary_distance_m", "target_boundary_distance_m",
        "minimum_endpoint_boundary_distance_m", "corridor_half_width_m",
        "boundary_margin_m", "source_endpoint_inside_map", "target_endpoint_inside_map",
        "geometric_truncation_expected", "actual_cpp_feature_status",
        "geometry_status_agreement", "corridor_cell_count", "valid_cost_sample_count",
        "cost_sample_coverage", "cost_exposure", "risk_score", "failure_reason"
    ]
    all_details: list[dict] = []
    problem_summary: list[dict] = []
    execution_summary: defaultdict[str, list[dict]] = defaultdict(list)
    worker_sha = digest(Path(args.worker))
    inventory_rows = list(csv.DictReader(Path(args.inventory).open(newline="", encoding="utf-8")))
    require(len(inventory_rows) == 21, "INVENTORY_PROBLEM_COUNT_NOT_21")
    status_logs = {}
    request_parent = "/home/robot" if args.docker_image else None
    with tempfile.TemporaryDirectory(prefix="c4_risk_diag_requests_", dir=request_parent) as request_dir:
        for number, inv in enumerate(inventory_rows, start=1):
            base = {
                "episode_id": inv["episode_id"], "attempt_id": inv["attempt_id"],
                "run_id": inv["run_id"], "case_category": category(inv),
                "problem_id": inv["problem_id"], "problem_manifest_sha256": inv["problem_manifest_sha256"],
                "problem_source": inv["problem_source"], "M": int(inv["M"]), "K": int(inv["K"]),
            }
            expected_count = int(inv["M"]) ** 2
            try:
                problem = read_c1_problem(Path(inv["problem_source"]))
                require(problem.problem_id == inv["problem_id"], "PROBLEM_ID_MISMATCH")
                require(digest(problem.directory / "problem_manifest.json") == inv["problem_manifest_sha256"],
                        "PROBLEM_MANIFEST_SHA_MISMATCH")
                rows = relation_rows(problem)
                require(len(rows) == expected_count, "INVENTORY_RELATION_COUNT_MISMATCH")
                request = Path(request_dir) / f"request_{number}.txt"
                worker_request(request, problem, rows)
                results, stdout = invoke_worker(Path(args.worker), request, problem, rows, args.docker_image)
                status_logs[inv["problem_id"]] = hashlib.sha256(stdout.encode()).hexdigest()
                maps = plain(problem.loaded["maps"])
                geometry = maps["occupancy"]["geometry"]
                values = plain(problem.loaded["configuration"])["values"]
                half_width = float(values["corridor_half_width_m"])
                candidate_by_id = {int(c["candidate_id"]): plain(c)
                                   for c in problem.loaded["candidates"]["candidates"]}
                counts = Counter(result["feature_status"] for result in results)
                for row, result in zip(rows, results):
                    source_id, target_id = int(row["source_node_id"]), int(row["target_node_id"])
                    source = candidate_by_id[source_id] if source_id else plain(problem.loaded["candidates"]["robot_pose"])
                    target = candidate_by_id[target_id]
                    source_xy = (float(source.get("representative_position_x", source.get("robot_x"))),
                                 float(source.get("representative_position_y", source.get("robot_y"))))
                    target_xy = (float(target["representative_position_x"]), float(target["representative_position_y"]))
                    source_dist, source_inside = boundary_distance(source_xy, geometry)
                    target_dist, target_inside = boundary_distance(target_xy, geometry)
                    min_dist = min(source_dist, target_dist)
                    margin = min_dist - half_width
                    expected_trunc = (not source_inside or not target_inside or margin < 0.0)
                    actual = result["feature_status"]
                    detail = {**base,
                        "source_node_id": source_id, "target_node_id": target_id,
                        "source_x": source_xy[0], "source_y": source_xy[1],
                        "target_x": target_xy[0], "target_y": target_xy[1],
                        "source_boundary_distance_m": source_dist,
                        "target_boundary_distance_m": target_dist,
                        "minimum_endpoint_boundary_distance_m": min_dist,
                        "corridor_half_width_m": half_width,
                        "boundary_margin_m": margin,
                        "source_endpoint_inside_map": source_inside,
                        "target_endpoint_inside_map": target_inside,
                        "geometric_truncation_expected": expected_trunc,
                        "actual_cpp_feature_status": actual,
                        "geometry_status_agreement": (expected_trunc == (actual == "TRUNCATED")),
                        "corridor_cell_count": result["corridor_cell_count"],
                        "valid_cost_sample_count": result["valid_cost_sample_count"],
                        "cost_sample_coverage": result["cost_sample_coverage"],
                        "cost_exposure": result["cost_exposure"], "risk_score": result["risk_score"],
                        "failure_reason": result["failure_reason"]}
                    all_details.append(detail)
                diagnosed = len(results)
                valid = counts["VALID"]
                problem_summary.append({**base, "expected_relation_count": expected_count,
                    "diagnosed_relation_count": diagnosed, "valid_count": counts["VALID"],
                    "truncated_count": counts["TRUNCATED"], "empty_corridor_count": counts["EMPTY_CORRIDOR"],
                    "no_valid_cost_count": counts["NO_VALID_COST"], "not_run_count": expected_count - diagnosed,
                    "valid_ratio": valid / expected_count, "truncated_ratio": counts["TRUNCATED"] / expected_count,
                    "complete_risk_input": diagnosed == expected_count and valid == expected_count,
                    "worker_stdout_sha256": status_logs[inv["problem_id"]]})
            except Exception as error:  # preserve failed Problem and its missing relations
                problem_summary.append({**base, "expected_relation_count": expected_count,
                    "diagnosed_relation_count": 0, "valid_count": 0, "truncated_count": 0,
                    "empty_corridor_count": 0, "no_valid_cost_count": 0,
                    "not_run_count": expected_count, "valid_ratio": 0.0,
                    "truncated_ratio": 0.0, "complete_risk_input": False,
                    "diagnostic_error": f"{type(error).__name__}:{error}"})
            execution_summary[f'{inv["episode_id"]}:{inv["attempt_id"]}'].extend(
                [x for x in problem_summary if x["problem_id"] == inv["problem_id"]][-1:])

    with detail_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=detail_fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader(); writer.writerows(all_details)

    def write_rows(name: str, rows: list[dict]) -> None:
        if not rows:
            return
        fields = list(rows[0])
        with (output / name).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
            writer.writeheader(); writer.writerows(rows)

    write_rows("risk_coverage_problem_summary.csv", problem_summary)
    valid_details = [row for row in all_details if row["actual_cpp_feature_status"] == "VALID"]
    trunc_details = [row for row in all_details if row["actual_cpp_feature_status"] == "TRUNCATED"]
    write_rows("risk_truncation_nodes.csv", trunc_details)
    by_m = []
    for m in sorted(EXPECTED_M):
        subset = [x for x in problem_summary if x["M"] == m]
        ratios = [x["valid_ratio"] for x in subset if x["diagnosed_relation_count"] == x["expected_relation_count"]]
        relation_total = sum(x["diagnosed_relation_count"] for x in subset)
        relation_valid = sum(x["valid_count"] for x in subset)
        by_m.append({"M": m, "problem_count": len(subset),
            "complete_execution_problem_count": sum(x["not_run_count"] == 0 for x in subset),
            "complete_risk_problem_count": sum(x["complete_risk_input"] for x in subset),
            "complete_risk_problem_ratio": sum(x["complete_risk_input"] for x in subset) / len(subset),
            "valid_relation_count": relation_valid, "diagnosed_relation_count": relation_total,
            "valid_relation_ratio": relation_valid / (m * m * len(subset)),
            "truncated_relation_count": sum(x["truncated_count"] for x in subset),
            "other_invalid_count": sum(x["empty_corridor_count"] + x["no_valid_cost_count"] for x in subset),
            "valid_ratio_mean": statistics.mean(ratios) if ratios else None,
            "valid_ratio_median": median_or_none(ratios),
            "valid_ratio_min": min(ratios) if ratios else None,
            "valid_ratio_max": max(ratios) if ratios else None})
    write_rows("risk_coverage_by_M.csv", by_m)
    for key, subset in execution_summary.items():
        execution_summary[key] = subset
    by_execution = []
    for key, subset in execution_summary.items():
        by_execution.append({"execution": key, "problem_count": len(subset),
            "diagnosed_relation_count": sum(x["diagnosed_relation_count"] for x in subset),
            "valid_count": sum(x["valid_count"] for x in subset),
            "truncated_count": sum(x["truncated_count"] for x in subset),
            "other_invalid_count": sum(x["empty_corridor_count"] + x["no_valid_cost_count"] for x in subset),
            "not_run_count": sum(x["not_run_count"] for x in subset),
            "identity_annotation": "EP02_IDENTITY_CONFLICT" if key.startswith("EP02:EP02_ATTEMPT_01") else
                ("EP02_AUTHORIZED_RETRY" if key.startswith("EP02:EP02_ATTEMPT_RETRY_02") else "NONE")})
    write_rows("risk_coverage_by_execution.csv", by_execution)

    coverage = [float(x["cost_sample_coverage"]) for x in valid_details
                if x["cost_sample_coverage"] is not None]
    bins = {"[0,0.25)": 0, "[0.25,0.50)": 0, "[0.50,0.75)": 0, "[0.75,1.00]": 0}
    for value in coverage:
        if value < 0.25: bins["[0,0.25)"] += 1
        elif value < 0.50: bins["[0.25,0.50)"] += 1
        elif value < 0.75: bins["[0.50,0.75)"] += 1
        else: bins["[0.75,1.00]"] += 1
    cost_summary = {"valid_cost_coverage_count": len(coverage),
                    "distribution": quantiles(coverage), "interval_counts": bins,
                    "valid_but_low_cost_coverage_count": sum(v < 1.0 for v in coverage),
                    "truncated_count_not_included": len(trunc_details),
                    "no_valid_cost_count": sum(x["no_valid_cost_count"] for x in problem_summary)}
    json_save(output / "costmap_coverage_summary.json", cost_summary)
    write_rows("costmap_coverage_summary.csv", [{"metric": key, "value": value}
        for key, value in {"count": len(coverage), **quantiles(coverage), **bins}.items()])

    agreement = {"relation_count": len(all_details),
        "agreement_count": sum(bool(x["geometry_status_agreement"]) for x in all_details),
        "disagreement_count": sum(not bool(x["geometry_status_agreement"]) for x in all_details),
        "disagreements": [{"problem_id": x["problem_id"], "source_node_id": x["source_node_id"],
                           "target_node_id": x["target_node_id"],
                           "boundary_margin_m": x["boundary_margin_m"],
                           "actual_cpp_feature_status": x["actual_cpp_feature_status"]}
                          for x in all_details if not x["geometry_status_agreement"]]}
    valid_total = sum(x["valid_count"] for x in problem_summary)
    diagnosed_total = sum(x["diagnosed_relation_count"] for x in problem_summary)
    expected_total = sum(x["expected_relation_count"] for x in problem_summary)
    complete_problems = [x for x in problem_summary if x["complete_risk_input"]]
    summary = {"schema": "tag_ch2_c4_risk_coverage_diagnostic_v1",
        "task_id": "TAG_CH2-C4-RISK-COVERAGE-DIAGNOSTIC", "status": "PASS",
        "evidence_scope": "RISK_COVERAGE_DIAGNOSTIC",
        "risk_input_policy": "ORIGINAL_FROZEN_INPUT",
        "reference_qualification": "NOT_REQUIRED_FOR_DIAGNOSTIC",
        "formal_risk_qualification": "NOT_GRANTED", "dataset_admission": "NOT_GRANTED",
        "expected_problem_count": 21, "actual_diagnosed_problem_count": sum(
            x["diagnosed_relation_count"] > 0 for x in problem_summary),
        "expected_legal_relation_count": expected_total,
        "actual_diagnosed_relation_count": diagnosed_total,
        "valid_relation_count": valid_total,
        "truncated_relation_count": sum(x["truncated_count"] for x in problem_summary),
        "empty_corridor_count": sum(x["empty_corridor_count"] for x in problem_summary),
        "no_valid_cost_count": sum(x["no_valid_cost_count"] for x in problem_summary),
        "not_run_relation_count": expected_total - diagnosed_total,
        "complete_risk_problem_count": len(complete_problems),
        "complete_risk_problem_ids": [x["problem_id"] for x in complete_problems],
        "complete_risk_M5_cases": [x["problem_id"] for x in complete_problems if x["M"] == 5],
        "complete_risk_M6_cases": [x["problem_id"] for x in complete_problems if x["M"] == 6],
        "complete_risk_M7_cases": [x["problem_id"] for x in complete_problems if x["M"] == 7],
        "micro_valid_ratio": valid_total / diagnosed_total if diagnosed_total else None,
        "macro_valid_ratio": statistics.mean(x["valid_ratio"] for x in problem_summary),
        "boundary_truncation_agreement": agreement,
        "costmap_coverage": cost_summary,
        "problem_summary": problem_summary,
        "by_M": by_m, "by_execution": by_execution,
        "worker_sha256": worker_sha, "worker_stdout_sha256": status_logs,
        "real_ros_environment_starts": 0, "compute_path_submissions": 0,
        "navigate_to_pose_submissions": 0}
    json_save(output / "diagnostic_summary.json", summary)
    generate_charts(output, all_details, problem_summary, by_m)
    config = {"schema": "tag_ch2_c4_risk_coverage_diagnostic_configuration_v1",
        "task_id": summary["task_id"], "inventory": str(Path(args.inventory).resolve()),
        "inventory_sha256": digest(Path(args.inventory)), "worker": str(Path(args.worker).resolve()),
        "diagnostic_script": str(Path(__file__).resolve()),
        "diagnostic_script_sha256": digest(Path(__file__)),
        "worker_sha256": worker_sha, "algorithm_git_sha": subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
        "algorithm_worktree_status": subprocess.check_output(
            ["git", "-C", str(ROOT), "status", "--short", "--untracked-files=all"], text=True),
        "runtime_source_sha256": {name: digest(ROOT / name) for name in (
            "src/tag_ch2_path_refinement/include/tag_ch2_path_refinement/tag_ch2_offline_evaluator.hpp",
            "src/tag_ch2_path_refinement/src/tag_ch2_offline_evaluator.cpp",
            "src/tag_ch2_path_refinement/tools/tag_ch2_offline_strategy_evaluator.cpp",
            "src/tag_ch2_path_refinement/test/test_tag_ch2_query_selection.cpp")},
        "docker_image": args.docker_image or "NOT_USED",
        "docker_image_id": (subprocess.check_output(
            ["docker", "image", "inspect", args.docker_image, "--format", "{{.Id}}"],
            text=True).strip() if args.docker_image else "NOT_USED"),
        "worker_build_command": "cmake -S /src/src/tag_ch2_path_refinement -B /out/build -DCMAKE_BUILD_TYPE=Debug -DBUILD_TESTING=OFF && cmake --build /out/build --target tag_ch2_risk_export_worker -j2",
        "risk_configuration_source": "each_problem/query_configuration.json",
        "risk_input_policy": "ORIGINAL_FROZEN_INPUT", "real_ros": False,
        "new_reference_batches": 0, "problem_count": 21, "geometry_formula": "rotated_map_local_signed_boundary_distance_minus_half_width"}
    json_save(output / "diagnostic_configuration.json", config)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", type=Path, default=ROOT / "TAG_CH2_C4_3_SIMPLIFIED_PILOT_CASE_INVENTORY.csv")
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--docker-image")
    args = parser.parse_args()
    summary = run(args)
    print(json.dumps({"status": "PASS", "output": str(Path(args.output).resolve()),
                      "diagnosed_relations": summary["actual_diagnosed_relation_count"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({"status": "FAIL", "error": str(error)}, sort_keys=True))
        raise SystemExit(1)
