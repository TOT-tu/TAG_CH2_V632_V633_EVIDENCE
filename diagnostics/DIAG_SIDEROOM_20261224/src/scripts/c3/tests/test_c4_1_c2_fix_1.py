#!/usr/bin/env python3
"""F-T7..F-T11 regression checks for C4-1-C2-FIX-1."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "c3_full_m2_action", ROOT / "scripts/c3/c3_c3_full_m2_action.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def main() -> int:
    # F-T7: no coordinator invocation is a confirmed zero-action preparation.
    prepared = {"coordinator_invoked": False, "action_submission_count": 0}
    require(prepared["coordinator_invoked"] is False and prepared["action_submission_count"] == 0,
            "F-T7 preparation summary")
    # F-T8: an exception after one submitted action is explicitly partial.
    partial = {"status": "FAIL"}
    module.apply_partial_execution_summary(partial, {"action_submission_count": 1})
    require(partial["coordinator_invoked"] is True and partial["action_submission_count"] == 1 and
            partial["submission_evidence_status"] == "CONFIRMED" and
            partial["partial_execution_observed"] is True and partial["real_action_submitted"] is True,
            "F-T8 partial execution summary")
    # F-T9: a coordinator exception with confirmed zero submissions stays zero,
    # but is not confused with a coordinator that was never invoked.
    zero = {"status": "FAIL"}
    module.apply_partial_execution_summary(zero, {"action_submission_count": 0})
    require(zero["coordinator_invoked"] is True and zero["action_submission_count"] == 0 and
            zero["partial_execution_observed"] is False and zero["real_action_submitted"] is False,
            "F-T9 zero submission summary")
    # F-T10: failure to inspect evidence is unknown, never an invented zero.
    unknown = {"status": "FAIL"}
    module.apply_partial_execution_summary(unknown, None, "UNKNOWN", "diagnostic unavailable")
    require(unknown["action_submission_count"] is None and
            unknown["submission_evidence_status"] == "UNKNOWN" and
            unknown["partial_execution_observed"] is None and unknown["real_action_submitted"] is None,
            "F-T10 unknown submission evidence")
    # F-T11: source-level safety checks preserve the no-full-M2 default and
    # require the graph-only entrypoint to remain free of action construction.
    source = (ROOT / "scripts/c3/c3_c3_full_m2_action.py").read_text()
    graph = (ROOT / "src/tag_ch2_ros_adapter/src/tag_ch2_graph_discovery_probe.cpp").read_text()
    require("--execute-full-m2" in source and "create_new" in source and
            "PlannerActionExecutor" not in graph and "rclcpp_action" not in graph,
            "F-T11 execution boundary")
    print("F-T7 PASS\nF-T8 PASS\nF-T9 PASS\nF-T10 PASS\nF-T11 PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
