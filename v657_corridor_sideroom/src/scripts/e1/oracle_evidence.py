"""V6 FULL Oracle evidence, scoped to one E1 episode directory."""
import json
from pathlib import Path
import sys


def read(path):
    if path.is_symlink():
        raise ValueError("symlink")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("object required")
    return value


def observation(root):
    try:
        row = read(root / "oracle_cleanup_status.json")
    except FileNotFoundError:
        return "MISSING"
    except (OSError, ValueError):
        return "INVALID"
    if row.get("schema") != "tag_ch2_oracle_cleanup_status_v1":
        return "INVALID"
    if row.get("status") != "ORACLE_IDLE_CONFIRMED":
        return "NOT_IDLE"
    return "IDLE" if row.get("active_decision") is False else "ACTIVE_OR_UNKNOWN"


def verify(root, run, state, prior):
    started = state == "SENT_CONFIRMED"
    if not started and state != "NOT_SENT":
        return "START_UNCERTAIN"
    if prior != "IDLE" and (started or prior != "MISSING"):
        return "PRE_" + prior
    final = observation(root)
    if final != "IDLE":
        return "FINAL_" + final
    closure = root / "decision_navigation_closure_summary.json"
    files = {p.name for p in root.glob("decision_*.json") if p.stem.removeprefix("decision_").isdigit()}
    if not started:
        return "UNEXPECTED_DECISIONS" if files or closure.exists() else "OK"
    try:
        report = read(closure)
        rows = report.get("decisions")
        if not isinstance(rows, list) or not rows:
            return "CLOSURE_EMPTY"
        gate = read(root / "prestart_start_gate_audit.json")
        completion = report.get("episode_completion")
        if (not run or gate.get("run_id") != run or not isinstance(completion, dict)
                or completion.get("expected_run_id") != run):
            return "RUN_MISMATCH"
        for item in rows:
            if not isinstance(item, dict) or type(item.get("decision_id")) is not int:
                return "DECISION_INVALID"
            name = f"decision_{item['decision_id']}.json"
            if name not in files:
                return "DECISION_SET_MISMATCH"
            files.remove(name)
            raw = read(root / name)
            for key in ("session_id", "batch_id", "decision_id"):
                if item.get(key) is None or raw.get(key) != item[key]:
                    return "DECISION_MISMATCH"
            if any(row.get("query_cleanup_confirmed") is not True for row in (raw, item)):
                return "DECISION_UNCONFIRMED"
    except (OSError, ValueError):
        return "EVIDENCE_UNREADABLE"
    return "DECISION_SET_MISMATCH" if files else "OK"


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    print(observation(directory) if len(sys.argv) == 2 else verify(directory, *sys.argv[2:]))
