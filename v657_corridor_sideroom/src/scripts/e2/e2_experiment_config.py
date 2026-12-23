#!/usr/bin/env python3
"""Single source of truth for E2 pilot algorithm configurations."""
from __future__ import annotations
import json
from pathlib import Path

PILOT_COMMON = {"max_candidates": 12, "planning_horizon": 8, "use_sim_time": True}
SCENES = ("bookstore", "corridor")
_FULL_PLANCOST_COMMON = {
    **PILOT_COMMON, "mode": "tag_ch2_refinement", "query_budget": 16,
    "max_candidates": 4, "planning_horizon": 3, "dp_budget": 32, "phase1_alpha": 0.4,
    "distance_weight": 1.0, "sensor_range_m": 0.0, "gain_exponent": 0.0,
    "candidate_gain_exponent": 0.0,
    "relative_cost_slack": 0.1, "orientation_weight": 0.2,
    "full_plancost_max_decision_requests": 150,
    "full_plancost_episode_query_budget": 450,
}
ALGORITHMS = {
    "ORIGINAL_MRTSP": {**PILOT_COMMON, "mode": "original_mrtsp", "query_budget": None},
    "HEURISTIC_DP_ONLINE": {**PILOT_COMMON, "mode": "tag_ch2_refinement", "query_budget": 0, "dp_budget": 32, "phase1_alpha": 0.4},
    "TWO_STAGE_OURS_ONLINE": {**PILOT_COMMON, "mode": "tag_ch2_refinement", "query_budget": 3, "dp_budget": 32, "phase1_alpha": 0.4},
    "FULL_PLANCOST_DP_V1": dict(_FULL_PLANCOST_COMMON),
    "FULL_PLANCOST_DA_V1": dict(_FULL_PLANCOST_COMMON),
    "FULL_PLANCOST_DIRECTION_V1": dict(_FULL_PLANCOST_COMMON),
    "FULL_PLANCOST_DA_DIRECTION_V1": dict(_FULL_PLANCOST_COMMON),
}

def validate_config(config: dict) -> dict:
    if config.get("schema") != "tag_ch2_e2_pilot_configuration_v1": raise ValueError("E2_CONFIGURATION_SCHEMA_INVALID")
    if set(config.get("algorithms", {})) != set(ALGORITHMS): raise ValueError("E2_ALGORITHM_SET_INVALID")
    if tuple(config.get("scenes", SCENES)) != SCENES: raise ValueError("E2_SCENE_SET_INVALID")
    for algorithm_id, expected in ALGORITHMS.items():
        actual = config["algorithms"][algorithm_id]
        for key in ("mode", "max_candidates", "planning_horizon"):
            if actual.get(key) != expected[key]: raise ValueError(f"E2_PARAMETER_MISMATCH:{algorithm_id}:{key}")
        if algorithm_id.startswith("FULL_PLANCOST_"):
            key = "full_plancost_episode_query_budget"
            if type(actual.get(key)) is not int or actual[key] != expected[key]:
                raise ValueError(f"E2_PARAMETER_MISMATCH:{algorithm_id}:{key}")
        if actual.get("query_budget") != expected["query_budget"]: raise ValueError(f"E2_PARAMETER_MISMATCH:{algorithm_id}:query_budget")
        if algorithm_id != "ORIGINAL_MRTSP":
            for key in ("dp_budget", "phase1_alpha"):
                if actual.get(key) != expected[key]: raise ValueError(f"E2_PARAMETER_MISMATCH:{algorithm_id}:{key}")
        elif any(key in actual for key in ("dp_budget", "phase1_alpha")):
            raise ValueError("E2_ORIGINAL_INAPPLICABLE_PARAMETER")
    return config

def write_default(path: Path) -> None:
    payload = {"schema": "tag_ch2_e2_pilot_configuration_v1", "configuration_status": "PILOT_CONFIGURATION", "algorithms": ALGORITHMS, "scenes": list(SCENES),
               "coverage_target_percent": 90.0, "exploration_time_limit_s": None, "wall_time_safety_limit_s": None,
               "resource_limits": {"decision_requests": None, "planner_submissions": None, "navigate_submissions": None}}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
