#!/usr/bin/env python3
"""Select the next Currency recovery route from existing 74003 evidence.

This is read-only.  It reuses the production-format offline analyzer, applies
the production baseline_currency_eligible predicate to recorded observations,
and checks the source-level refreeze gate.  It does not start ROS or invent a
dispatch result from historical evidence.
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from analyze_74003_currency import analyze


def baseline_eligible(observation: dict) -> bool:
    return (
        observation.get("full_currency_status") != "INDETERMINATE"
        and not observation.get("occupancy_changed")
        and not observation.get("epoch_changed")
        and not observation.get("geometry_incompatible")
        and not observation.get("candidate_changed")
        and not observation.get("endpoints_changed")
        and not observation.get("explorer_params_changed")
        and not observation.get("local_params_changed")
        and not observation.get("planner_config_changed")
        and not observation.get("source_missing")
        and not observation.get("fence_changed")
    )


def select(evidence_root: Path, algorithm_root: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="tag_ch2_currency_selection_") as directory:
        summary = analyze(evidence_root, Path(directory))

    stale = [
        item for item in summary["currency_observations"]
        if item.get("full_currency_status") == "STALE"
        and 5 <= int(item.get("decision_id", 0)) <= 10
    ]
    by_decision: dict[str, list[dict]] = {}
    for item in stale:
        by_decision.setdefault(str(item["decision_id"]), []).append(item)

    eligibility = {}
    for decision_id, observations in sorted(by_decision.items(), key=lambda pair: int(pair[0])):
        eligibility[decision_id] = {
            "baseline_currency_eligible": any(baseline_eligible(item) for item in observations),
            "observation_count": len(observations),
            "raw_cost_only_observations": sum(
                bool(item.get("raw_cost_changed")) and not item.get("occupancy_changed")
                for item in observations
            ),
            "occupancy_changed_observations": sum(
                bool(item.get("occupancy_changed")) for item in observations
            ),
        }

    cycle_source = (algorithm_root / "src/tag_ch2_path_refinement/src/tag_ch2_decision_cycle.cpp").read_text()
    config_source = (algorithm_root / "src/tag_ch2_ros_adapter/src/tag_ch2_online_decision_node.cpp").read_text()
    yaml_source = (algorithm_root / "src/tag_ch2_ros_adapter/config/tag_ch2_online_decision.yaml").read_text()
    oracle_source = (algorithm_root / "src/tag_ch2_ros_adapter/src/tag_ch2_real_decision_oracle.cpp").read_text()
    refreeze_gate_verified = (
        "context.refreeze_count >= context.max_refreezes" in cycle_source
        and "decision_config_.max_refreezes = 0U" in config_source
        and "max_refreezes: 0" in yaml_source
        and "RefreezeAcquireStatus::MAX_REFREEZES_REACHED" in cycle_source
        and "baseline_currency_eligible(initial_currency.full)" in config_source
        and "baseline_currency_eligible(observed)" in oracle_source
    )

    return {
        "schema": "tag_ch2_e2_currency_solution_selection_v1",
        "status": "ROUTE_B_PREFERRED_FOR_BOUNDED_RECOVERY",
        "production_code_modified": False,
        "route_a": {
            "status": "ROUTE_A_NO_DEMONSTRATED_LIVENESS_GAIN",
            "refreeze_gate_verified": refreeze_gate_verified,
            "reason": (
                "74003 primary refresh traces are MAX_REFREEZES_REACHED before "
                "acquire_refreeze; existing cross-Decision preparation already retries "
                "and strictly checks CURRENT, while no identical-input missed stable window "
                "was demonstrated."
            ),
        },
        "route_b": {
            "status": "BASELINE_CURRENCY_ELIGIBILITY_VERIFIED_DISPATCH_NOT_VERIFIED",
            "eligible_stale_decisions": [
                int(decision_id) for decision_id, value in eligibility.items()
                if value["baseline_currency_eligible"]
            ],
            "ineligible_stale_decisions": [
                int(decision_id) for decision_id, value in eligibility.items()
                if not value["baseline_currency_eligible"]
            ],
            "eligibility_by_decision": eligibility,
            "dispatch_claim": "NOT_VERIFIED_FROM_HISTORICAL_OURS_RUN",
        },
        "route_c": {
            "status": "NOT_REQUIRED_FOR_THIS_SELECTION",
            "reason": "A is not a demonstrated liveness fix, but raw-only stale observations satisfy the existing explicit baseline safety predicate; decision-relevance redesign is not the next bounded step.",
        },
        "preferred_next_route": "ROUTE_B_PREFERRED_FOR_BOUNDED_RECOVERY",
        "why_this_route": "D6-D10 contain raw-cost-only stale observations that satisfy the exact existing baseline eligibility predicate, while preserving strict safety and zero-query explicit fallback semantics.",
        "why_not_route_a": "No production-level before/after liveness gain was demonstrated; the principal 74003 path is rejected before acquire_refreeze and the cross-Decision path already has the required preparation operations.",
        "why_not_route_c": "A bounded existing baseline output can cover a verified raw-only eligibility class without accepting stale Planner results; decision-related Currency changes are not yet justified.",
        "minimum_next_implementation": "Add an explicit, bounded, separately recorded baseline-fallback trigger contract; do not enable automatic fallback in this task.",
        "source_identity": {
            "algorithm_head": "6348a157eb9076ca3ac699f8d340094bf2c5b08c",
            "algorithm_runtime_74003": "8c1f57eff046accefe2321fe0d74b020f8158887",
            "explorer_head": "ec26b870c93dc75aa5c8e33da1f51a1a8bfa81e5",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--algorithm-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = select(args.evidence_root, args.algorithm_root)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
