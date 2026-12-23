#!/usr/bin/env python3
"""C3-2.1 offline T1-T10 contract and immutable-storage tests."""
from __future__ import annotations

import json
import multiprocessing
from pathlib import Path
import shutil
import tempfile
import copy

import sys
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "c3"))
import batch_attempt_contract as contract
from batch_attempt_contract import (ContractError, append_event, attempt_identity,
    build_attempt_manifest, create_batch_plan, publish_attempt, publish_batch,
    evidence_json_bytes, validate_attempt_contract, validate_batch, validate_batch_plan)
from c1_problem_reader import c1


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def expect_fail(fn, reason: str, label: str) -> None:
    try:
        fn()
    except (ContractError, ValueError, OSError) as error:
        require(reason in str(error), f"{label}: wrong failure {error}")
    else:
        raise RuntimeError(f"{label}: unexpectedly accepted")


def request_for(plan: dict, relation: dict, query_id: int) -> dict:
    identity = attempt_identity(plan, relation["relation_index"], relation["planned_sequence"], 1, query_id)
    return {"c3_attempt_binding_schema": "tag_ch2_c3_attempt_binding_v1",
            "batch_id": plan["batch_id"], "problem_id": plan["problem_id"],
            "reference_context_id": plan["reference_context_id"],
            "relation_index": relation["relation_index"],
            "source_node_id": relation["source_node_id"], "target_node_id": relation["target_node_id"],
            "relation_identity": relation["relation_identity"],
            "attempt_sequence": relation["planned_sequence"], "attempt_id": identity["attempt_id"],
            "query_id": query_id,
            "planner_id": "GridBased", "use_start": True}


def audit_for(plan: dict, relation: dict, query_id: int, status: str = "SUCCESS",
              terminal: str = "SUCCEEDED", code: int = 0, timeout_locked: bool = False,
              cleanup: int = 0) -> dict:
    identity = attempt_identity(plan, relation["relation_index"], relation["planned_sequence"], 1, query_id)
    return {"c3_attempt_binding_schema": "tag_ch2_c3_attempt_binding_v1",
            "batch_id": plan["batch_id"], "problem_id": plan["problem_id"],
            "reference_context_id": plan["reference_context_id"],
            "relation_index": relation["relation_index"],
            "source_node_id": relation["source_node_id"], "target_node_id": relation["target_node_id"],
            "relation_identity": relation["relation_identity"],
            "attempt_sequence": relation["planned_sequence"], "attempt_id": identity["attempt_id"],
            "query_id": query_id,
            "query_validity": "L2_QUERY_VALID" if status == "SUCCESS" else "L2_BASELINE_VERIFIED",
            "baseline_before": {"equal": True}, "post_query_costmap": {"mutation_classification": "NO_CHANGE"},
            "restore": {"first_equal_h0": True, "second_equal_h0": True},
            "action": {"observed_action_terminal": terminal, "observed_planner_error_code": code,
                       "timeout_locked": timeout_locked, "effective_query_status": status,
                       "goal_sent": True, "goal_accepted": True, "action_terminal_confirmed": True,
                       "cleanup_status": cleanup, "cancel_requested": cleanup == 3,
                       "cancel_response_received": cleanup == 3,
                       "cancel_response_accepted": cleanup == 3}}


def make_attempt(plan: dict, sequence: int, status: str = "SUCCESS", terminal: str = "SUCCEEDED",
                 code: int = 0, timeout_locked: bool = False, cleanup: int = 0,
                 query_id: int | None = None) -> tuple[dict, dict, dict]:
    relation = plan["ordered_relations"][sequence]
    if query_id is None:
        query_id = sequence + 1
    request = request_for(plan, relation, query_id)
    audit = audit_for(plan, relation, query_id, status, terminal, code, timeout_locked, cleanup)
    manifest = build_attempt_manifest(plan, relation["relation_index"], sequence, query_id,
                                      request, audit, evidence_type="SYNTHETIC_TEST",
                                      failure_reason="" if status == "SUCCESS" else status)
    return manifest, request, audit


def race_worker(plan: dict, parent: str, queue) -> None:
    try:
        publish_batch(plan, Path(parent)); queue.put(0)
    except Exception:
        queue.put(1)


def attempt_race_worker(batch: str, manifest: dict, request: dict, audit: dict, queue) -> None:
    try:
        publish_attempt(Path(batch), manifest, request, audit); queue.put(0)
    except Exception:
        queue.put(1)


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tag_ch2_c3_2_1_") as temporary:
        root = Path(temporary)
        plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174000")
        baseline = validate_batch_plan(plan, args.problem, args.context)
        require(baseline["relation_count"] == 4, "T1 M² relation count")
        edges = [(x["source_node_id"], x["target_node_id"]) for x in plan["ordered_relations"]]
        require(edges == sorted(edges) and (0, 1) in edges and (1, 0) not in edges, "T1 relation order/forward domain")
        require(len({x["relation_identity"] for x in plan["ordered_relations"]}) == 4, "T1 relation identities")
        # T2/T3: identities are deterministic, positive query IDs are unique, duplicate content is rejected.
        identities = [attempt_identity(plan, x["relation_index"], i) for i, x in enumerate(plan["ordered_relations"])]
        require(len({x["attempt_id"] for x in identities}) == 4 and len({x["query_id"] for x in identities}) == 4, "T2 identity uniqueness")
        batch = publish_batch(plan, root)
        manifest, request, audit = make_attempt(plan, 0)
        append_event(batch, "QUERY_INTENT", manifest["attempt_id"], manifest["relation_identity"])
        append_event(batch, "QUERY_SUBMISSION_OBSERVED", manifest["attempt_id"])
        publish_attempt(batch, manifest, request, audit)
        valid = validate_batch(batch)
        require(valid["committed_attempt_count"] == 1 and valid["relation_states"][manifest["relation_identity"]] == "COMMITTED", "T2 committed attempt")
        expect_fail(lambda: append_event(batch, "QUERY_INTENT", manifest["attempt_id"], manifest["relation_identity"]), "duplicate or late QUERY_INTENT", "T3 duplicate relation/attempt")
        duplicate_query = make_attempt(plan, 1, query_id=1)
        append_event(batch, "QUERY_INTENT", duplicate_query[0]["attempt_id"], duplicate_query[0]["relation_identity"])
        append_event(batch, "QUERY_SUBMISSION_OBSERVED", duplicate_query[0]["attempt_id"])
        expect_fail(lambda: publish_attempt(batch, duplicate_query[0], duplicate_query[1], duplicate_query[2]),
                    "attempt manifest does not match batch relation identity", "T3 duplicate query_id")
        # T4: request/audit identity and SHA binding.
        request_bytes = evidence_json_bytes(request)
        audit_bytes = evidence_json_bytes(audit)
        expect_fail(lambda: validate_attempt_contract({**manifest, "request_sha256": "0" * 64}, request, audit, request_bytes, audit_bytes), "request SHA-256 mismatch", "T4 request hash")
        bad_audit = dict(audit); bad_audit["query_id"] = 999
        expect_fail(lambda: validate_attempt_contract(manifest, request, bad_audit), "attempt query_id mismatch", "T4 query identity")
        # F2: hashes may be internally consistent while C3 attempt identities disagree.
        bad_request = {**request, "attempt_id": "f" * 64}
        bad_request_bytes = contract.evidence_json_bytes(bad_request)
        expect_fail(lambda: validate_attempt_contract(
            {**manifest, "request_sha256": contract.sha_bytes(bad_request_bytes)},
            bad_request, audit, bad_request_bytes, contract.evidence_json_bytes(audit)),
            "request attempt_id mismatch", "F2-N1 request attempt ID")
        sequence_request = {**request, "attempt_sequence": 1}
        sequence_audit = {**audit, "attempt_sequence": 1}
        sequence_request_bytes = contract.evidence_json_bytes(sequence_request)
        sequence_audit_bytes = contract.evidence_json_bytes(sequence_audit)
        expect_fail(lambda: validate_attempt_contract(
            {**manifest,
             "request_sha256": contract.sha_bytes(sequence_request_bytes),
             "audit_sha256": contract.sha_bytes(sequence_audit_bytes)},
            sequence_request, sequence_audit, sequence_request_bytes, sequence_audit_bytes),
            "request attempt_sequence mismatch", "F2-N2 sequence")
        wrong_both_request = {**request, "attempt_id": "e" * 64}
        wrong_both_audit = {**audit, "attempt_id": "e" * 64}
        wrong_both_request_bytes = contract.evidence_json_bytes(wrong_both_request)
        wrong_both_audit_bytes = contract.evidence_json_bytes(wrong_both_audit)
        expect_fail(lambda: validate_attempt_contract(
            {**manifest,
             "request_sha256": contract.sha_bytes(wrong_both_request_bytes),
             "audit_sha256": contract.sha_bytes(wrong_both_audit_bytes)},
            wrong_both_request, wrong_both_audit, wrong_both_request_bytes, wrong_both_audit_bytes),
            "request attempt_id mismatch", "F2-N3 synchronized wrong ID")
        missing_schema = dict(audit); missing_schema.pop("c3_attempt_binding_schema")
        missing_schema_bytes = contract.evidence_json_bytes(missing_schema)
        expect_fail(lambda: validate_attempt_contract(
            {**manifest, "audit_sha256": contract.sha_bytes(missing_schema_bytes)},
            request, missing_schema, contract.evidence_json_bytes(request), missing_schema_bytes),
            "audit C3 binding schema mismatch", "F2-N4 missing schema")
        print("PASS F2-N1_request_attempt_id_mismatch")
        print("PASS F2-N2_attempt_sequence_mismatch")
        print("PASS F2-N3_synchronized_wrong_attempt_id")
        print("PASS F2-N4_missing_C3_binding_schema")

        # T5: legal synthetic SUCCESS and NO_VALID_PATH contracts, plus the
        # two distinct timeout sources and their cleanup counterexamples.
        no_path_manifest, no_path_request, no_path_audit = make_attempt(plan, 1, "NO_VALID_PATH", "ABORTED", 208)
        require(validate_attempt_contract(no_path_manifest, no_path_request, no_path_audit)["status"] == "PASS", "T5 NO_VALID_PATH")
        planner_timeout = make_attempt(plan, 1, "TIMEOUT", "ABORTED", 207, False, 0)
        require(validate_attempt_contract(*planner_timeout)["effective_query_status"] == "TIMEOUT",
                "T7 planner-reported TIMEOUT")
        expect_fail(lambda: validate_attempt_contract(*make_attempt(plan, 1, "NO_VALID_PATH", "ABORTED", 208, False, 3)),
                    "NO_VALID_PATH contradicts raw Action", "T8 NO_VALID_PATH cleanup conflict")
        # T6: timeout lock wins over a late successful Action result.
        timeout_manifest, timeout_request, timeout_audit = make_attempt(plan, 2, "TIMEOUT", "SUCCEEDED", 0, True, 3)
        timeout_result = validate_attempt_contract(timeout_manifest, timeout_request, timeout_audit)
        require(timeout_result["effective_query_status"] == "TIMEOUT", "T6 timeout lock was downgraded")
        expect_fail(lambda: validate_attempt_contract(*make_attempt(plan, 2, "TIMEOUT", "SUCCEEDED", 0, True, 0)),
                    "client TIMEOUT requires confirmed cleanup", "T8 client timeout cleanup conflict")
        expect_fail(lambda: validate_attempt_contract({**timeout_manifest}, timeout_request,
            {**timeout_audit, "action": {**timeout_audit["action"], "effective_query_status": "SUCCESS"}}),
            "SUCCESS contradicts raw Action", "T6 timeout forged success")

        # T7: incomplete cleanup and missing terminal confirmation are never committed as trusted.
        for cleanup in (1, 2, 4):
            good = make_attempt(plan, 3)
            bad = (good[0], good[1], {**good[2], "action": {**good[2]["action"], "cleanup_status": cleanup}})
            expect_fail(lambda bad=bad: validate_attempt_contract(*bad), "attempt cleanup is not confirmed", f"T7 cleanup {cleanup}")
        unconfirmed = make_attempt(plan, 3)
        unconfirmed[2]["action"]["action_terminal_confirmed"] = False
        expect_fail(lambda: validate_attempt_contract(*unconfirmed), "Action terminal evidence is incomplete", "T7 terminal confirmation")

        # T8: no-overwrite and concurrent batch publication.
        expect_fail(lambda: publish_batch(plan, root), "immutable target already exists", "T8 existing batch")
        race_root = root / "race"; race_root.mkdir(); queue = multiprocessing.Queue()
        p1 = multiprocessing.Process(target=race_worker, args=(plan, str(race_root), queue)); p2 = multiprocessing.Process(target=race_worker, args=(plan, str(race_root), queue))
        p1.start(); p2.start(); p1.join(); p2.join(); results = sorted([queue.get(), queue.get()])
        require(results == [0, 1], f"T8 concurrent publication results: {results}")
        require(validate_batch(race_root / f"batch_{plan['batch_id']}")["status"] == "PASS", "T8 winner invalid")
        attempt_batch = publish_batch(create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174002"), root)
        am, ar, aa = make_attempt(create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174002"), 0)
        append_event(attempt_batch, "QUERY_INTENT", am["attempt_id"], am["relation_identity"])
        append_event(attempt_batch, "QUERY_SUBMISSION_OBSERVED", am["attempt_id"])
        race_queue = multiprocessing.Queue()
        p1 = multiprocessing.Process(target=attempt_race_worker, args=(str(attempt_batch), am, ar, aa, race_queue)); p2 = multiprocessing.Process(target=attempt_race_worker, args=(str(attempt_batch), am, ar, aa, race_queue))
        p1.start(); p2.start(); p1.join(); p2.join(); attempt_results = sorted([race_queue.get(), race_queue.get()])
        require(attempt_results == [0, 1], f"T8 concurrent attempt publication results: {attempt_results}")
        expect_fail(lambda: publish_attempt(attempt_batch, am, ar, aa), "immutable target already exists", "T8 attempt overwrite")
        require(validate_batch(attempt_batch)["committed_attempt_count"] == 1, "T8 attempt winner invalid")

        # T9: intent without commit is RECOVERY_REQUIRED; duplicate/corrupt ledger is rejected.
        interrupted_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174001")
        interrupted = publish_batch(interrupted_plan, root)
        im, ir, ia = make_attempt(interrupted_plan, 0)
        append_event(interrupted, "QUERY_INTENT", im["attempt_id"], im["relation_identity"])
        append_event(interrupted, "QUERY_SUBMISSION_OBSERVED", im["attempt_id"])
        recovery = validate_batch(interrupted)
        require(recovery["recovery_required"] and recovery["relation_states"][im["relation_identity"]] == "IN_FLIGHT", "T9 interruption not retained")
        corrupted = root / "corrupted"; shutil.copytree(interrupted, corrupted)
        with (corrupted / "batch_ledger.jsonl").open("ab") as stream: stream.write(b"{not-json\n")
        expect_fail(lambda: validate_batch(corrupted), "invalid ledger record", "T9 corrupt tail")
        ledger_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174003")
        ledger_batch = publish_batch(ledger_plan, root); lm, lr, la = make_attempt(ledger_plan, 0)
        append_event(ledger_batch, "QUERY_INTENT", lm["attempt_id"], lm["relation_identity"])
        append_event(ledger_batch, "QUERY_SUBMISSION_OBSERVED", lm["attempt_id"])
        publish_attempt(ledger_batch, lm, lr, la)
        duplicate = root / "duplicate"; shutil.copytree(ledger_batch, duplicate)
        with (duplicate / "batch_ledger.jsonl").open("ab") as stream: stream.write((duplicate / "batch_ledger.jsonl").read_bytes().splitlines()[1] + b"\n")
        expect_fail(lambda: validate_batch(duplicate), "ledger event sequence", "T9 duplicate event")

        # T10: synthetic evidence remains diagnostic only and never gains real qualification.
        require(manifest["evidence_type"] == "SYNTHETIC_TEST", "T10 synthetic evidence marker lost")
        require(validate_attempt_contract(manifest, request, audit)["formal_qualification"] == "NOT_GRANTED", "T10 synthetic evidence elevated")

        # C1: a stopped batch rejects new query intent for the terminal-state reason.
        stopped_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174010")
        stopped_batch = publish_batch(stopped_plan, root)
        stopped_attempt = make_attempt(stopped_plan, 0)
        append_event(stopped_batch, "BATCH_STOPPED")
        expect_fail(lambda: append_event(stopped_batch, "QUERY_INTENT", stopped_attempt[0]["attempt_id"],
                                         stopped_attempt[0]["relation_identity"]),
                    "BATCH_ALREADY_STOPPED", "C1 stopped query gate")
        stopped_history = root / "stopped_history"; shutil.copytree(stopped_batch, stopped_history)
        stopped_event = {"event_sequence": 2, "batch_id": stopped_plan["batch_id"],
                         "event_type": "QUERY_INTENT", "attempt_id": stopped_attempt[0]["attempt_id"],
                         "relation_identity": stopped_attempt[0]["relation_identity"]}
        with (stopped_history / "batch_ledger.jsonl").open("ab") as stream:
            stream.write(c1.encoded(c1.canonical(stopped_event)) + b"\n")
        expect_fail(lambda: validate_batch(stopped_history), "BATCH_ALREADY_STOPPED",
                    "C1 stopped history replay")

        # C3: the ledger itself enforces one in-flight query.
        serial_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174011")
        serial_batch = publish_batch(serial_plan, root)
        serial_a = make_attempt(serial_plan, 0); serial_b = make_attempt(serial_plan, 1)
        append_event(serial_batch, "QUERY_INTENT", serial_a[0]["attempt_id"], serial_a[0]["relation_identity"])
        append_event(serial_batch, "QUERY_SUBMISSION_OBSERVED", serial_a[0]["attempt_id"])
        expect_fail(lambda: append_event(serial_batch, "QUERY_SUBMISSION_OBSERVED", serial_a[0]["attempt_id"]),
                    "duplicate QUERY_SUBMISSION_OBSERVED", "C3 duplicate submission")
        expect_fail(lambda: append_event(serial_batch, "QUERY_INTENT", serial_b[0]["attempt_id"],
                                         serial_b[0]["relation_identity"]),
                    "SINGLE_IN_FLIGHT_VIOLATION", "C3 single in-flight")
        serial_history = root / "serial_history"; shutil.copytree(serial_batch, serial_history)
        second_intent = {"event_sequence": 3, "batch_id": serial_plan["batch_id"],
                         "event_type": "QUERY_INTENT", "attempt_id": serial_b[0]["attempt_id"],
                         "relation_identity": serial_b[0]["relation_identity"]}
        with (serial_history / "batch_ledger.jsonl").open("ab") as stream:
            stream.write(c1.encoded(c1.canonical(second_intent)) + b"\n")
        expect_fail(lambda: validate_batch(serial_history), "SINGLE_IN_FLIGHT_VIOLATION",
                    "C3 single in-flight history replay")

        # C4: stopping an incomplete batch is legal; completing it is not.
        incomplete_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174012")
        incomplete_batch = publish_batch(incomplete_plan, root)
        append_event(incomplete_batch, "BATCH_STOPPED")
        expect_fail(lambda: append_event(incomplete_batch, "BATCH_COMPLETED"),
                    "all planned relations COMMITTED", "C4 incomplete completion")
        incomplete_history = root / "incomplete_history"; shutil.copytree(incomplete_batch, incomplete_history)
        incomplete_complete = {"event_sequence": 2, "batch_id": incomplete_plan["batch_id"],
                               "event_type": "BATCH_COMPLETED"}
        with (incomplete_history / "batch_ledger.jsonl").open("ab") as stream:
            stream.write(c1.encoded(c1.canonical(incomplete_complete)) + b"\n")
        expect_fail(lambda: validate_batch(incomplete_history), "all planned relations COMMITTED",
                    "C4 incomplete completion history replay")
        partial_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174019")
        partial_batch = publish_batch(partial_plan, root)
        for sequence in range(partial_plan["legal_relation_count"] - 1):
            partial = make_attempt(partial_plan, sequence)
            append_event(partial_batch, "QUERY_INTENT", partial[0]["attempt_id"], partial[0]["relation_identity"])
            append_event(partial_batch, "QUERY_SUBMISSION_OBSERVED", partial[0]["attempt_id"])
            publish_attempt(partial_batch, *partial)
        append_event(partial_batch, "BATCH_STOPPED")
        expect_fail(lambda: append_event(partial_batch, "BATCH_COMPLETED"),
                    "all planned relations COMMITTED", "C4 three-of-four completion")

        # C5: every relation commits; a qualified NO_VALID_PATH is still a committed attempt.
        complete_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174013")
        complete_batch = publish_batch(complete_plan, root)
        for sequence in range(len(complete_plan["ordered_relations"])):
            values = (make_attempt(complete_plan, sequence, "NO_VALID_PATH", "ABORTED", 208)
                      if sequence == 1 else make_attempt(complete_plan, sequence))
            append_event(complete_batch, "QUERY_INTENT", values[0]["attempt_id"], values[0]["relation_identity"])
            append_event(complete_batch, "QUERY_SUBMISSION_OBSERVED", values[0]["attempt_id"])
            publish_attempt(complete_batch, *values)
        append_event(complete_batch, "BATCH_STOPPED")
        append_event(complete_batch, "BATCH_COMPLETED")
        completed = validate_batch(complete_batch)
        require(completed["status"] == "PASS" and completed["completed"] and
                completed["committed_attempt_count"] == complete_plan["legal_relation_count"],
                "C5 complete M² batch")

        # C2: no business event is legal after BATCH_COMPLETED.
        expect_fail(lambda: append_event(complete_batch, "QUERY_INTENT", "f" * 64,
                                         complete_plan["ordered_relations"][0]["relation_identity"]),
                    "BATCH_ALREADY_COMPLETED", "C2 completed event gate")
        completed_history = root / "completed_history"; shutil.copytree(complete_batch, completed_history)
        extra_event = {"event_sequence": len(contract._load_events(completed_history)),
                       "batch_id": complete_plan["batch_id"], "event_type": "BATCH_STOPPED"}
        with (completed_history / "batch_ledger.jsonl").open("ab") as stream:
            stream.write(c1.encoded(c1.canonical(extra_event)) + b"\n")
        expect_fail(lambda: validate_batch(completed_history), "BATCH_ALREADY_COMPLETED",
                    "C2 completed history replay")
        repeated_created_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174020")
        repeated_created = publish_batch(repeated_created_plan, root)
        second_created = {"event_sequence": 1, "batch_id": repeated_created_plan["batch_id"],
                          "event_type": "BATCH_CREATED"}
        with (repeated_created / "batch_ledger.jsonl").open("ab") as stream:
            stream.write(c1.encoded(c1.canonical(second_created)) + b"\n")
        expect_fail(lambda: validate_batch(repeated_created), "may only appear as the first",
                    "C2 repeated BATCH_CREATED")

        # C6: manifest/request/audit cannot collectively impersonate another problem or Context.
        source_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174014")
        source_batch = publish_batch(source_plan, root); sm, sr, sa = make_attempt(source_plan, 0)
        append_event(source_batch, "QUERY_INTENT", sm["attempt_id"], sm["relation_identity"])
        append_event(source_batch, "QUERY_SUBMISSION_OBSERVED", sm["attempt_id"])
        for field, fake in (("problem_id", "a" * 64), ("reference_context_id", "b" * 64)):
            tm, tr, ta = copy.deepcopy(sm), copy.deepcopy(sr), copy.deepcopy(sa)
            tm[field] = tr[field] = ta[field] = fake
            rb, ab = evidence_json_bytes(tr), evidence_json_bytes(ta)
            tm["request_sha256"] = contract.sha_bytes(rb); tm["audit_sha256"] = contract.sha_bytes(ab)
            expect_fail(lambda tm=tm, tr=tr, ta=ta, rb=rb, ab=ab:
                        publish_attempt(source_batch, tm, tr, ta, rb, ab),
                        "attempt batch source identity mismatch", f"C6 cross {field}")
        tampered_batch = root / "tampered_source"; shutil.copytree(complete_batch, tampered_batch)
        tampered_dir = next((tampered_batch / "attempts").iterdir())
        tampered_manifest = contract.strict_json(tampered_dir / "attempt_manifest.json")
        tampered_request = contract.strict_json(tampered_dir / "controlled_request.json")
        tampered_audit = contract.strict_json(tampered_dir / "controlled_query_audit.json")
        for value in (tampered_manifest, tampered_request, tampered_audit):
            value["problem_id"] = "d" * 64
        tampered_request_bytes = evidence_json_bytes(tampered_request)
        tampered_audit_bytes = evidence_json_bytes(tampered_audit)
        tampered_manifest["request_sha256"] = contract.sha_bytes(tampered_request_bytes)
        tampered_manifest["audit_sha256"] = contract.sha_bytes(tampered_audit_bytes)
        (tampered_dir / "controlled_request.json").write_bytes(tampered_request_bytes)
        (tampered_dir / "controlled_query_audit.json").write_bytes(tampered_audit_bytes)
        contract.write_json(tampered_dir / "attempt_manifest.json", tampered_manifest)
        expect_fail(lambda: validate_batch(tampered_batch), "does not match batch source identities",
                    "C6 persisted cross problem")

        # C7: ledger relation identity must bind to the same planned attempt.
        mismatch_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174015")
        mismatch_batch = publish_batch(mismatch_plan, root); mm = make_attempt(mismatch_plan, 0)
        expect_fail(lambda: append_event(mismatch_batch, "QUERY_INTENT", "c" * 64,
                                         mm[0]["relation_identity"]),
                    "not canonical for planned relation", "C7 forged intent identity")
        append_event(mismatch_batch, "QUERY_INTENT", mm[0]["attempt_id"], mm[0]["relation_identity"])
        expect_fail(lambda: publish_attempt(mismatch_batch, *mm),
                    "requires QUERY_SUBMISSION_OBSERVED", "C7 publication without submission")
        wrong_relation = mismatch_plan["ordered_relations"][1]["relation_identity"]
        bad_event = {"event_sequence": 2, "batch_id": mismatch_plan["batch_id"],
                     "event_type": "ATTEMPT_COMMITTED", "attempt_id": mm[0]["attempt_id"],
                     "relation_identity": wrong_relation}
        with (mismatch_batch / "batch_ledger.jsonl").open("ab") as stream:
            stream.write(c1.encoded(c1.canonical(bad_event)) + b"\n")
        expect_fail(lambda: validate_batch(mismatch_batch), "invalid or duplicate ATTEMPT_COMMITTED",
                    "C7 ledger relation mismatch")

        # C8: simulate interruption after immutable publication but before ledger commit.
        recovery_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174016")
        recovery_batch = publish_batch(recovery_plan, root); rm, rr, ra = make_attempt(recovery_plan, 0)
        append_event(recovery_batch, "QUERY_INTENT", rm["attempt_id"], rm["relation_identity"])
        append_event(recovery_batch, "QUERY_SUBMISSION_OBSERVED", rm["attempt_id"])
        saved_append = contract.append_event
        def interrupt_commit(*unused_args, **unused_kwargs):
            raise ContractError("simulated interruption before ledger commit")
        contract.append_event = interrupt_commit
        try:
            expect_fail(lambda: publish_attempt(recovery_batch, rm, rr, ra),
                        "simulated interruption", "C8 injected interruption")
        finally:
            contract.append_event = saved_append
        recovered = validate_batch(recovery_batch)
        require(recovered["status"] == "RECOVERY_REQUIRED" and recovered["recovery_required"] and
                recovered["orphan_published_attempt_ids"] == [rm["attempt_id"]] and
                (recovery_batch / "attempts" / rm["attempt_id"]).is_dir(), "C8 recovery classification")
        next_attempt = make_attempt(recovery_plan, 1)
        expect_fail(lambda: append_event(recovery_batch, "QUERY_INTENT", next_attempt[0]["attempt_id"],
                                         next_attempt[0]["relation_identity"]),
                    "RECOVERY_REQUIRED", "C8 next query blocked")
        expect_fail(lambda: publish_attempt(recovery_batch, rm, rr, ra),
                    "immutable target already exists", "C8 retry blocked")

        # C9: cancel evidence uses strict booleans and causal implications.
        for field, value in (("cancel_requested", 1), ("cancel_response_received", "true"),
                             ("cancel_response_accepted", None)):
            cm, cr, ca = make_attempt(complete_plan, 0)
            ca["action"][field] = value
            expect_fail(lambda cm=cm, cr=cr, ca=ca: validate_attempt_contract(cm, cr, ca),
                        "boolean field has invalid type", f"C9 {field} type")
        cm, cr, ca = make_attempt(complete_plan, 0)
        ca["action"].update(cancel_requested=False, cancel_response_received=True,
                            cancel_response_accepted=False)
        expect_fail(lambda: validate_attempt_contract(cm, cr, ca),
                    "received without cancel request", "C9 response causality")
        cm, cr, ca = make_attempt(complete_plan, 0)
        ca["action"].update(cancel_requested=True, cancel_response_received=False,
                            cancel_response_accepted=True)
        expect_fail(lambda: validate_attempt_contract(cm, cr, ca),
                    "accepted without response received", "C9 acceptance causality")

        # C10: schema V1 references are fixed and evidence symlinks are rejected.
        fm, fr, fa = make_attempt(complete_plan, 0)
        bad_reference = {**fm, "request_reference": "../other_request.json"}
        expect_fail(lambda: validate_attempt_contract(bad_reference, fr, fa),
                    "invalid request_reference", "C10 path escape")
        unsafe = root / "unsafe_reference"; shutil.copytree(complete_batch, unsafe)
        unsafe_attempt = next((unsafe / "attempts").iterdir())
        request_path = unsafe_attempt / "controlled_request.json"
        request_payload = request_path.read_bytes(); request_path.unlink()
        outside = root / "outside_request.json"; outside.write_bytes(request_payload)
        request_path.symlink_to(outside)
        expect_fail(lambda: validate_batch(unsafe), "evidence file is missing or unsafe", "C10 symlink")

        # C11: ordinary JSON floats remain floats in request and audit evidence.
        float_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174017")
        float_batch = publish_batch(float_plan, root); fm, fr, fa = make_attempt(float_plan, 0)
        fr["start"] = {"x": 1.25, "y": -0.5, "yaw": 0.7853981633974483}
        fr["unified_cost"] = {"w_d": 1.0, "r_s": 1.5, "gamma": 0.5, "epsilon": 1e-9}
        fa["path_xy"] = [[1.25, -0.5], [2.75, 3.5]]
        fm = build_attempt_manifest(float_plan, fr["relation_index"], 0, 1, fr, fa)
        append_event(float_batch, "QUERY_INTENT", fm["attempt_id"], fm["relation_identity"])
        append_event(float_batch, "QUERY_SUBMISSION_OBSERVED", fm["attempt_id"])
        float_dir = publish_attempt(float_batch, fm, fr, fa)
        persisted_request = json.loads((float_dir / "controlled_request.json").read_text())
        persisted_audit = json.loads((float_dir / "controlled_query_audit.json").read_text())
        require(type(persisted_request["start"]["x"]) is float and persisted_request["start"]["x"] == 1.25 and
                type(persisted_audit["path_xy"][0][0]) is float and
                b"__c1_f64__" not in (float_dir / "controlled_request.json").read_bytes() and
                b"__c1_f64__" not in (float_dir / "controlled_query_audit.json").read_bytes(),
                "C11 ordinary float preservation")

        # C12: supplied original JSON bytes, whitespace and SHA are immutable.
        raw_plan = create_batch_plan(args.problem, args.context, "123e4567-e89b-42d3-a456-426614174018")
        raw_batch = publish_batch(raw_plan, root); xm, xr, xa = make_attempt(raw_plan, 0)
        xr["start"] = {"x": 1.25, "y": -0.5, "yaw": 0.7853981633974483}
        xa["path_xy"] = [[1.25, -0.5], [2.75, 3.5]]
        raw_request = json.dumps(xr, ensure_ascii=False, indent=3, allow_nan=False).encode() + b"\n"
        raw_audit = json.dumps(xa, ensure_ascii=False, indent=2, allow_nan=False).encode() + b"\n"
        expect_fail(lambda: build_attempt_manifest(raw_plan, xr["relation_index"], 0, 1, xr, xa,
                                                   evidence_type="REAL_ROS_VERIFIED"),
                    "requires original request/audit bytes", "C12 real evidence requires bytes")
        xm = build_attempt_manifest(raw_plan, xr["relation_index"], 0, 1, xr, xa,
                                    request_bytes=raw_request, audit_bytes=raw_audit)
        append_event(raw_batch, "QUERY_INTENT", xm["attempt_id"], xm["relation_identity"])
        append_event(raw_batch, "QUERY_SUBMISSION_OBSERVED", xm["attempt_id"])
        raw_dir = publish_attempt(raw_batch, xm, xr, xa, raw_request, raw_audit)
        require((raw_dir / "controlled_request.json").read_bytes() == raw_request and
                (raw_dir / "controlled_query_audit.json").read_bytes() == raw_audit and
                xm["request_sha256"] == contract.sha_bytes(raw_request) and
                xm["audit_sha256"] == contract.sha_bytes(raw_audit), "C12 original bytes/SHA")

    print(json.dumps({"status": "PASS", "evidence_type": "SYNTHETIC_TEST",
                      **{f"T{i}": "PASS" for i in range(1, 11)},
                      **{f"C{i}": "PASS" for i in range(1, 13)},
                      "qualification": "C3_2_1_ATTEMPT_CONTRACT_CLOSED",
                      "real_ros_verified": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
