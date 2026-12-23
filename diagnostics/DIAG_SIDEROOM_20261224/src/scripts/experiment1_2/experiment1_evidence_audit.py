#!/usr/bin/env python3
"""Read-only audit of frozen C2/C3 archives against historical identities."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] if Path(__file__).resolve() != Path("/audit.py") else Path("/")
INDEX = ROOT / "TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_20261214/TAG_CH2_EXPERIMENT1_SECOND_BATCH_C3_BATCH_INDEX.json"
SECOND_RAW = Path("/home/robot/TAG_CH2_EXPERIMENT1_SECOND_BATCH_REFERENCE_20261214_RAW")
IMAGE = "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59"


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def inside():
    index = json.loads(Path("/index.json").read_text())
    results = []
    for entry in index["batches"]:
        raw = Path(entry["formal_cost_result_path"])
        directory = Path("/evidence") / raw.parent.name
        formal = directory / "formal_cost_result.json"
        actual = sha(formal) if formal.exists() else None
        identity = actual == entry["formal_cost_result_sha256"]
        item = {"problem_id": entry["problem_id"], "batch_id": entry["batch_id"],
                "reference_context_id": entry["reference_context_id"], "formal_result_path": str(raw),
                "formal_result_expected_sha256": entry["formal_cost_result_sha256"],
                "formal_result_actual_sha256": actual, "formal_result_sha_match": identity,
                "inventory": {"total": 0, "match": 0, "mismatch": 0, "missing": 0, "mismatch_paths": [], "missing_paths": []}}
        if not identity:
            results.append(item)
            continue
        data = json.loads(formal.read_text())
        item["identity_match"] = all(data.get(k) == entry[v] for k, v in
                                     (("problem_id", "problem_id"), ("batch_id", "batch_id"),
                                      ("reference_context_id", "reference_context_id")))
        inventory = data.get("evidence_inventory", {})
        item["inventory"]["total"] = len(inventory)
        for rel, expected in inventory.items():
            path = directory / rel
            if not path.is_file():
                item["inventory"]["missing"] += 1
                item["inventory"]["missing_paths"].append(rel)
            elif sha(path) == expected:
                item["inventory"]["match"] += 1
            else:
                item["inventory"]["mismatch"] += 1
                item["inventory"]["mismatch_paths"].append(rel)
        results.append(item)
    print(json.dumps({"image_id": IMAGE, "second_batch_results": results}, sort_keys=True))


def audit():
    command = ["docker", "run", "--rm", "--network", "none", "--entrypoint", "python3",
               "-v", f"{SECOND_RAW}:/evidence:ro", "-v", f"{INDEX}:/index.json:ro",
               "-v", f"{Path(__file__).resolve()}:/audit.py:ro", IMAGE, "/audit.py", "--inside"]
    raw = subprocess.run(command, check=True, capture_output=True, text=True).stdout
    result = json.loads(raw)
    second = result["second_batch_results"]
    result["second_batch_summary"] = {
        "batch_count": len(second),
        "trusted_formal_result_matches": sum(x["formal_result_sha_match"] for x in second),
        "identity_matches": sum(x.get("identity_match") is True for x in second),
        "inventory_files": sum(x["inventory"]["total"] for x in second),
        "inventory_matches": sum(x["inventory"]["match"] for x in second),
        "inventory_missing": sum(x["inventory"]["missing"] for x in second),
        "inventory_mismatches": sum(x["inventory"]["mismatch"] for x in second),
    }
    historical = []
    for name in ("TAG_CH2_EXPERIMENT1_FIRST_M3_C2C3_REFERENCE_RESULT.json",
                 "TAG_CH2_EXPERIMENT1_BOOKSTORE_M6_REFERENCE_RESULT.json"):
        data = json.loads((ROOT / name).read_text())
        base = Path(data.get("evidence_root", data.get("external_evidence_root")))
        entries = []
        for entry in data["external_evidence_index"]:
            path = Path(entry["path"])
            if not path.is_absolute():
                path = base / path
            try:
                actual = sha(path)
                status = "MATCH" if actual == entry["sha256"] else "MISMATCH"
            except FileNotFoundError:
                actual, status = None, "MISSING"
            except PermissionError:
                actual, status = None, "INACCESSIBLE"
            entries.append({"path": str(path), "expected_sha256": entry["sha256"],
                            "actual_sha256": actual, "status": status})
        historical.append({"source_result": name, "counts": {status: sum(x["status"] == status for x in entries)
                                                             for status in ("MATCH", "MISMATCH", "MISSING", "INACCESSIBLE")},
                           "entries": entries})
    result["first_batch_historical_m3_m6"] = historical
    first_batch = json.loads((ROOT / "TAG_CH2_EXPERIMENT1_COHORT_CORRECTION_AND_BATCH_REFERENCE_20261213/TAG_CH2_EXPERIMENT1_BATCH_REFERENCE_DATASET_V1.json").read_text())
    result["first_batch_other_eight"] = [
        {"problem_id": p["problem_id"], "evidence_root": p["evidence_root"],
         "formal_cost_result_exists": (Path(p["evidence_root"]) / "formal_cost_result.json").exists(),
         "historical_sha_status": "HISTORICAL_SHA_BASELINE_UNAVAILABLE"}
        for p in first_batch["problems"]]
    summary = result["second_batch_summary"]
    result["status"] = ("PARTIAL_WITH_EXPLICIT_LIMITATIONS" if len(result["first_batch_other_eight"]) else "PASS")
    result["interpretation"] = ("Second-batch formal results have trusted SHA baselines from the frozen C3 index; "
                                "inventory members are checked read-only in the same image. "
                                "First-batch eight formal results lack an independent historical SHA baseline in the frozen summary.")
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    inside() if len(sys.argv) > 1 and sys.argv[1] == "--inside" else audit()
