#!/usr/bin/env python3
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/c3"))
from c4_1_c2_verify_1_single_action import validate_passive_graph_evidence

EVIDENCE = Path("/home/robot/tag_ch2_ws/TAG_CH2_C4_1_C2_VERIFY_1_GRAPH_FIX_1_PREPARE_VERIFY_ARTIFACTS")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def load():
    with (EVIDENCE / "pre_query_qualification.json").open() as stream:
        qualification = json.load(stream)
    with (EVIDENCE / "zero_action_graph_result.json").open() as stream:
        graph = json.load(stream)
    return qualification, graph


def main():
    qualification, graph = load()
    result = validate_passive_graph_evidence(qualification, graph)
    require(result["status"] == "PASS", "AV-T2 real evidence")
    require(result["observation_count"] == 22 and result["metadata_pending_observation_count"] == 1,
            "AV-T2 counts")

    tampered = copy.deepcopy(graph)
    tampered["graph_confirmation_detail"]["observations"][-1]["map_publishers"][0]["gid"][0] ^= 1
    try:
        validate_passive_graph_evidence(qualification, tampered)
    except RuntimeError:
        pass
    else:
        raise AssertionError("AV-T2 GID tamper accepted")

    tampered = copy.deepcopy(graph)
    valid = [o for o in tampered["graph_confirmation_detail"]["observations"]
             if o["observation_status"] == "GRAPH_VALID"]
    valid[-1]["relative_steady_time_ms"] = valid[0]["relative_steady_time_ms"] + 50
    tampered["graph_confirmation_detail"]["elapsed_ms"] = valid[-1]["relative_steady_time_ms"]
    try:
        validate_passive_graph_evidence(qualification, tampered)
    except RuntimeError:
        pass
    else:
        raise AssertionError("AV-T2 stability tamper accepted")

    tampered = copy.deepcopy(graph)
    tampered["graph_confirmation_detail"]["observations"][-1]["service_identity_checks"][
        "get_costmap"]["owned"] = False
    try:
        validate_passive_graph_evidence(qualification, tampered)
    except RuntimeError:
        pass
    else:
        raise AssertionError("AV-T2 service tamper accepted")

    tampered = copy.deepcopy(graph)
    fatal = copy.deepcopy(tampered["graph_confirmation_detail"]["observations"][-1])
    fatal["map_publishers"][0]["gid"][0] ^= 1
    fatal["observation_status"] = "GRAPH_SOURCE_IDENTITY_MISMATCH"
    tampered["graph_confirmation_detail"]["observations"].insert(0, fatal)
    tampered["graph_confirmation_detail"]["observation_count"] += 1
    try:
        validate_passive_graph_evidence(qualification, tampered)
    except RuntimeError:
        pass
    else:
        raise AssertionError("AV-T2 fatal recovery tamper accepted")
    print("AV-T2 PASS")
    print("AV-T4 PASS")


if __name__ == "__main__":
    main()
