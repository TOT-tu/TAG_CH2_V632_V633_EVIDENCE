#!/usr/bin/env python3
"""Offline VERIFY-1 diagnosis and RunnerResult serialization tests."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/c2"), str(ROOT / "scripts/c3")]

from c4_1_c2_verify_1_single_action import execution_observation_to_json, save
from controlled_execution_observation import PreboundQueryExecution


FIELDS = ("node_name", "node_namespace", "topic_type", "reliability", "durability", "gid")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(publisher: dict, observed: dict | None) -> dict:
    if observed is None:
        return {field: {"status": "MISSING", "python": publisher.get(field), "cpp": None}
                for field in FIELDS}
    result = {}
    for field in FIELDS:
        left, right = publisher.get(field), observed.get(field)
        if field not in observed:
            status = "MISSING"
        elif field == "gid" and not isinstance(right, list):
            status = "UNCOMPARABLE"
        else:
            status = "MATCH" if left == right else "MISMATCH"
        item = {"status": status, "python": left, "cpp": right}
        if field == "gid" and isinstance(left, list) and isinstance(right, list):
            item["length_python"] = len(left); item["length_cpp"] = len(right)
            item["different_indices"] = [i for i, (a, b) in enumerate(zip(left, right)) if a != b]
            if len(left) != len(right):
                item["different_indices"].extend(range(min(len(left), len(right)), max(len(left), len(right))))
            item["python_hex"] = bytes(left).hex(); item["cpp_hex"] = bytes(right).hex()
        result[field] = item
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence-root", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    work = args.evidence_root / "run/diagnostic_request_bundle/work/291d7308e2c4c7c57ba6ffe8ee9b1e9c36a437390e3d1163f6b5ca3deb196b0f"
    qualification = work / "pre_query_qualification.json"
    audit_path = work / "controlled_query_audit.json"
    request = work / "controlled_request.json"
    before = {str(p): sha(p) for p in (qualification, audit_path, request)}
    q = json.loads(qualification.read_text()); audit = json.loads(audit_path.read_text())
    py_pub = q["graph"]["map_publishers"][0]
    observations = audit["graph_confirmation"]["observations"]
    cpp_pub = next(item for obs in observations for item in obs["map_publishers"])
    comparison = compare(py_pub, cpp_pub)
    assert comparison["node_name"]["status"] == "MISMATCH"
    assert comparison["node_namespace"]["status"] == "MISMATCH"
    for field in ("topic_type", "reliability", "durability", "gid"):
        assert comparison[field]["status"] == "MATCH"
    assert comparison["gid"]["different_indices"] == []
    assert audit["graph_confirmation"]["observation_count"] == 3
    assert audit["graph_confirmation"]["observations"][-1]["relative_steady_time_ms"] == 101
    assert audit["submission_count"] == 0

    # B-T1..B-T6: actual dataclass, production converter, save/reload, failure/error nesting.
    observation = PreboundQueryExecution(
        returncode=1, audit_path=Path("/tmp/audit.json"), log_path=Path("/tmp/probe.log"),
        qualification_path=Path("/tmp/qualification.json"), request_path=Path("/tmp/request.json"),
        probe_path=Path("/tmp/probe"), execution_status="NONZERO_EXIT",
        request_sha256="a" * 64, probe_sha256="b" * 64, reference_context_id="c" * 64,
        planner_configuration_identity="d" * 64, planner_implementation_identity="e" * 64,
        docker_image_id="sha256:" + "f" * 64, deployment_image_id="sha256:" + "f" * 64,
        runtime_configuration_checked=True, instance_ownership_checked=True,
        context_implementation_matched=True)
    original = copy.deepcopy(observation)
    converted = execution_observation_to_json(observation)
    assert all(isinstance(converted[name], str) for name in
               ("audit_path", "log_path", "qualification_path", "request_path", "probe_path"))
    assert isinstance(converted["returncode"], int) and isinstance(converted["runtime_configuration_checked"], bool)
    assert observation == original
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "run_result.json"
        payload = {"status": "FAIL", "error": "STOP_INVALID", "action_submission_count": 0,
                   "execution_observation": converted, "audit_status": "STOP_INVALID"}
        save(path, payload)
        loaded = json.loads(path.read_text())
        assert loaded == payload
        assert loaded["execution_observation"]["execution_status"] == "NONZERO_EXIT"
        assert loaded["action_submission_count"] == 0
    after = {str(p): sha(p) for p in (qualification, audit_path, request)}
    assert before == after

    result = {"schema": "tag_ch2_c4_1_c2_verify_1_diag_2_v1", "status": "PASS",
              "graph_identity_diagnosis": {
                  "python_publisher_count": len(q["graph"]["map_publishers"]),
                  "cpp_publisher_count": len(cpp_pub and [cpp_pub]),
                  "comparison": comparison,
                  "observation_count": audit["graph_confirmation"]["observation_count"],
                  "elapsed_ms": audit["graph_confirmation"]["elapsed_ms"],
                  "classification": "GRAPH_FAIL_FAST_ON_IDENTITY_MISMATCH",
                  "mismatch_fields": [f for f in FIELDS if comparison[f]["status"] == "MISMATCH"]},
              "serialization_tests": {"B-T1": "PASS", "B-T2": "PASS", "B-T3": "PASS",
                                      "B-T4": "PASS", "B-T5": "PASS", "B-T6": "PASS"},
              "original_sha256": before, "original_evidence_unchanged": True,
              "action_submission_count": audit["submission_count"]}
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / "TAG_CH2_C4_1_C2_VERIFY_1_DIAG_2_RESULT.json", result)
    save(args.output / "TAG_CH2_C4_1_C2_VERIFY_1_DIAG_2_GATE_EVIDENCE.json", {
        "status": "PASS", "test": "D2-T1..D2-T9", "command": "test_c4_1_c2_verify_1_diag_2.py",
        "original_evidence_unchanged": True})
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
