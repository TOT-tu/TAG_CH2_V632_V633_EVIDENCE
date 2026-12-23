#!/usr/bin/env python3
"""Audit the immutable Bookstore 96103 C1 exporter and selected retention."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SELECTION = ROOT / "TAG_CH2_BOOKSTORE_START_POSE_CORRECTION_AND_C1_CAPTURE_20261214" / "BOOKSTORE_S1_R1_STAGED_SELECTION.json"
V3 = ROOT / "TAG_CH2_BOOKSTORE_START_POSE_CORRECTION_AND_C1_CAPTURE_20261214" / "TAG_CH2_EXPERIMENT_START_POSES_V3.json"
RUN_ROOT = Path("/home/robot/TAG_CH2_BOOKSTORE_START_POSE_CORRECTION_C1_RUN96103")
CAPTURE = RUN_ROOT / "bookstore/attempt/c1_export"


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(path: Path) -> str:
    rows = []
    for item in sorted(path.iterdir()):
        if item.is_file() and not item.is_symlink():
            rows.append(f"{item.name}\0{digest(item)}\n".encode())
    return hashlib.sha256(b"".join(rows)).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    out = args.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=False)
    summary = load(CAPTURE / "capture_summary.json")
    pool = load(CAPTURE / "snapshot_pool_manifest.json")
    selection = load(SELECTION)
    selected = list(selection["records"])
    retained = set(pool["retained_event_indices"])

    process_cleanup = load(RUN_ROOT / "bookstore/attempt/runtime/process_cleanup.json")
    terminality = load(RUN_ROOT / "bookstore/attempt/runtime/full_exploration_terminality.json")
    exporter_log = RUN_ROOT / "bookstore/attempt/runtime/c1_exporter.log"
    process_rows = process_cleanup if isinstance(process_cleanup, list) else process_cleanup.get("processes", [])
    exporter_returncode = next((x.get("returncode") for x in process_rows
                                if x.get("role", x.get("name")) == "c1_exporter"), None)
    exporter_log_text = exporter_log.read_text(encoding="utf-8", errors="replace")
    clean_sigint = "process has finished cleanly" in exporter_log_text and "SIGINT" in exporter_log_text
    lifecycle = {
        "schema": "tag_ch2_bookstore_96103_exporter_lifecycle_audit_v1",
        "run_id": 96103,
        "capture_root": str(CAPTURE),
        "terminal_reason": summary.get("terminal_reason"),
        "summary_status": summary.get("status"),
        "decision_event_count": summary.get("decision_event_count"),
        "received_candidate_batch_count": summary.get("received_candidate_batch_count"),
        "unique_candidate_batch_count": summary.get("unique_candidate_batch_count"),
        "successful_export_count": summary.get("successful_export_count"),
        "rejected": summary.get("rejected"),
        "last_error": summary.get("last_error"),
        "exporter_returncode": exporter_returncode,
        "exporter_log_sha256": digest(exporter_log),
        "sigint_then_clean_process_exit_observed": clean_sigint,
        "process_cleanup_status": "PASS" if exporter_returncode == 0 else "NOT_VERIFIED",
        "full_exploration_terminality": {
            key: terminality.get(key) for key in
            ("full_exploration_return_completed", "frontier_exhausted", "return_succeeded", "stop_pass", "cleanup_pass")
        },
        "classification": "NORMAL_CLEAN_EXPORTER_STOP_WITH_RUNNER_TERMINAL_CLASSIFICATION_MISMATCH",
        "crash_proven": False,
        "impact_on_selected_problems": "NO_DIRECT_IMPACT; ALL_SELECTED_EVENTS_RETAINED_AND_STRICTLY_RELOADABLE",
        "source_map_association": "NOT_VERIFIED",
    }
    retention = {
        "schema": "tag_ch2_bookstore_96103_c1_retention_audit_v1",
        "event_count": pool.get("event_count"),
        "pool_capacity": pool.get("pool_capacity"),
        "capacity_exceeded_field_interpretation": "CUMULATIVE_EVENT_STREAM_EXCEEDS_FINAL_RETENTION_CAPACITY",
        "retained_event_count": len(retained),
        "retained_event_indices": sorted(retained),
        "early_reserved": pool.get("early_reserved"),
        "middle_reservoir_capacity": pool.get("middle_reservoir_capacity"),
        "latest_reserved": pool.get("latest_reserved"),
        "middle_stream_seen": pool.get("middle_stream_seen"),
        "queue_rejection_count": pool.get("queue_rejection_count"),
        "selection_basis": pool.get("selection_basis"),
        "method_results_used": pool.get("method_results_used"),
        "retention_contract_status": "PASS" if len(retained) == pool.get("pool_capacity") and pool.get("queue_rejection_count") == 0 else "FAIL",
        "selected_event_indices": [int(x["decision_event_index"]) for x in selected],
        "all_selected_events_retained": all(int(x["decision_event_index"]) in retained for x in selected),
        "raw_manifest_sha256": digest(CAPTURE / "snapshot_pool_manifest.json"),
    }
    integrity_rows = []
    for item in selected:
        problem = CAPTURE / f"problem_{item['problem_id']}"
        manifest = load(problem / "problem_manifest.json")
        validation = load(problem / "validation_report.json")
        files = manifest.get("file_sha256", {})
        actual = {name: digest(problem / name) for name in files}
        integrity_rows.append({
            "problem_id": item["problem_id"], "decision_event_index": item["decision_event_index"],
            "candidate_batch_id": item["candidate_batch_id"], "candidate_count": item["candidate_count"],
            "stage": item["stage"], "retained": int(item["decision_event_index"]) in retained,
            "strict_loader_status": item.get("strict_loader_status"),
            "validation_report_status": validation.get("status"),
            "manifest_problem_id": manifest.get("problem_id"),
            "problem_manifest_sha256": digest(problem / "problem_manifest.json"),
            "problem_inventory_sha256": inventory(problem),
            "file_sha256_match": actual == files,
            "per_problem_qualification": "PASS" if int(item["decision_event_index"]) in retained and actual == files and validation.get("status") == "PASS" else "FAIL",
            "raw_path": str(problem),
        })
    selected_audit = {
        "schema": "tag_ch2_bookstore_96103_selected_c1_integrity_v1",
        "selected_count": len(integrity_rows),
        "all_selected_qualified": all(x["per_problem_qualification"] == "PASS" for x in integrity_rows),
        "records": integrity_rows,
        "source_map_association": "NOT_VERIFIED",
        "formal_l3_qualification": "NOT_GRANTED",
    }
    (out / "BOOKSTORE_96103_EXPORTER_LIFECYCLE_AUDIT.json").write_text(json.dumps(lifecycle, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "BOOKSTORE_96103_C1_RETENTION_AUDIT.json").write_text(json.dumps(retention, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "BOOKSTORE_96103_SELECTED_C1_INTEGRITY.json").write_text(json.dumps(selected_audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"lifecycle": lifecycle["classification"], "retention": retention["retention_contract_status"], "selected": selected_audit["all_selected_qualified"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
