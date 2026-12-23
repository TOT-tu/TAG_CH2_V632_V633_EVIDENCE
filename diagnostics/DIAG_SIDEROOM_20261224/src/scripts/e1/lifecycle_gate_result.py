#!/usr/bin/env python3
"""Shared production/verification of persistent lifecycle gate hand-off."""
from __future__ import annotations
import argparse, json, re
from pathlib import Path

NODES = ("/planner_server", "/controller_server", "/bt_navigator")
SCHEMA = "tag_ch2_persistent_lifecycle_gate_v1"

class GateResultInvalid(ValueError):
    pass

def validate_summary(summary_path: str | Path, run_id: str) -> dict:
    path = Path(summary_path)
    if not path.is_file():
        raise GateResultInvalid("SUMMARY_MISSING")
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise GateResultInvalid(f"SUMMARY_INVALID_JSON:{type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise GateResultInvalid("SUMMARY_TOP_LEVEL_NOT_OBJECT")
    if data.get("schema") != SCHEMA:
        raise GateResultInvalid("SUMMARY_SCHEMA_MISMATCH")
    if data.get("run_id") != run_id:
        raise GateResultInvalid("SUMMARY_RUN_ID_MISMATCH")
    if data.get("mode") != "persistent" or data.get("status") != "PASS":
        raise GateResultInvalid("SUMMARY_STATUS_NOT_PASS")
    phases = data.get("phase_results")
    if not isinstance(phases, dict) or phases.get("INITIAL_WAIT") is not True or phases.get("FINAL_CONFIRMATION") is not True:
        raise GateResultInvalid("SUMMARY_PHASE_RESULTS_INVALID")
    rounds = data.get("rounds")
    if not isinstance(rounds, list):
        raise GateResultInvalid("SUMMARY_ROUNDS_INVALID")
    finals = [r for r in rounds if isinstance(r, dict) and r.get("phase") == "FINAL_CONFIRMATION"]
    if not finals:
        raise GateResultInvalid("FINAL_ROUND_MISSING")
    final = finals[-1]
    if final.get("run_id") != run_id:
        raise GateResultInvalid("FINAL_ROUND_IDENTITY_INVALID")
    if not isinstance(final.get("verification_round_id"), str) or not final["verification_round_id"]:
        raise GateResultInvalid("FINAL_ROUND_IDENTITY_INVALID")
    if final.get("passed") is not True:
        raise GateResultInvalid("FINAL_ROUND_NOT_PASS")
    responses = final.get("responses")
    if not isinstance(responses, dict) or set(responses) != set(NODES):
        raise GateResultInvalid("FINAL_ROUND_NODES_INVALID")
    for node in NODES:
        response = responses[node]
        if (not isinstance(response, dict) or response.get("ok") is not True or
                response.get("state_id") != 3 or
                not isinstance(response.get("request_id"), str) or not response["request_id"]):
            raise GateResultInvalid(f"FINAL_ROUND_STATE_INVALID:{node}")
    return {"schema": "tag_ch2_persistent_lifecycle_gate_result_validation_v1", "run_id": run_id,
            "mode": "persistent", "status": "PASS", "state_source": "PERSISTENT_GET_STATE",
            "final_round": final, "first_all_active_monotonic_ns": data.get("first_all_active_monotonic_ns"),
            "first_all_active_wall_epoch_s": data.get("first_all_active_wall_epoch_s")}

def diagnose_failure(path: Path, run_id: str) -> dict:
    """Evidence only. Never supplies state to the admission gate."""
    result = dict(schema="tag_ch2_nav2_startup_failure_v1", run_id=run_id,
                  get_state="UNAVAILABLE", benchmark="UNAVAILABLE", root_cause="UNKNOWN")
    try:
        data = json.loads(path.read_text())
        rounds = data["rounds"]
        if (data["schema"] != SCHEMA or data["run_id"] != run_id or
                data["mode"] != "persistent" or data["status"] != "FAIL" or
                not isinstance(rounds, list) or not rounds):
            raise ValueError
        counts = dict(incomplete=0, all_active=0, complete_non_active=0)
        for row in rounds:
            responses = row["responses"]
            if (row["run_id"] != run_id or not isinstance(responses, dict)
                    or not set(responses).issubset(NODES)):
                raise ValueError
            states = {}
            for node, response in responses.items():
                if response["ok"] is True:
                    if type(response["state_id"]) is not int or not response["request_id"]:
                        raise ValueError
                    states[node] = response["state_id"]
            if len(states) != len(NODES):
                counts["incomplete"] += 1
            elif set(states.values()) == {3}:
                counts["all_active"] += 1
            else:
                counts["complete_non_active"] += 1
        result.update(get_state="OBSERVED", rounds=len(rounds), counts=counts,
                      last_states=states, last_phase=row["phase"])
    except OSError:
        pass
    except (KeyError, TypeError, ValueError):
        result["get_state"] = "INVALID"
    try:
        failures = []
        last_transition = None
        with path.with_name("benchmark.log").open(errors="replace") as log:
            for number, line in enumerate(log, 1):
                match = re.search(r"failed to send response to (/[\w/]+/change_state) \(timeout\)", line)
                if match:
                    failures.append(dict(service=match[1], line=number))
                if "lifecycle_manager" in line and re.search(r"(Configuring|Activating) \w+", line):
                    last_transition = dict(line=number, text=line.strip()[:400])
        result.update(benchmark="READ", change_state_send_timeouts=failures,
                      last_manager_transition=last_transition)
    except OSError:
        pass
    return result


def main():
    p=argparse.ArgumentParser(); p.add_argument("validate", nargs="?"); p.add_argument("summary"); p.add_argument("--run-id", required=True); p.add_argument("--output", required=True); args=p.parse_args()
    if args.validate == "diagnose":
        result = diagnose_failure(Path(args.summary), args.run_id)
        Path(args.output).write_text(json.dumps(result, indent=2) + "\n")
        return 0
    try:
        result=validate_summary(args.summary, args.run_id)
    except GateResultInvalid as exc:
        Path(args.output).write_text(json.dumps({"schema":"tag_ch2_persistent_lifecycle_gate_result_validation_v1","run_id":args.run_id,"status":"INVALID","reason":str(exc)},indent=2)+"\n")
        print(f"PERSISTENT_GATE_RESULT_INVALID: {exc}", file=__import__('sys').stderr)
        return 1
    Path(args.output).write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    print("PERSISTENT_GATE_RESULT_VALID")
    return 0

if __name__ == "__main__": raise SystemExit(main())
