#!/usr/bin/env python3
"""Schema helpers for immutable Episode/Decision/Relation pilot records."""
from __future__ import annotations
import json
from pathlib import Path

TERMINATION_REASONS = {"TARGET_COVERAGE_REACHED", "FRONTIER_EXHAUSTED", "TIME_LIMIT_REACHED", "REDECISION_EXHAUSTED", "SAFETY_BLOCKED", "RESOURCE_LIMIT_REACHED", "INFRASTRUCTURE_FAILURE", "EXTERNAL_STOP"}

def make_episode(**values: object) -> dict:
    required = ("episode_id", "scene_id", "algorithm_id", "seed", "configuration_digest", "termination_reason", "evidence_classification")
    missing = [key for key in required if key not in values]
    if missing: raise ValueError("EPISODE_REQUIRED_FIELDS:" + ",".join(missing))
    if values["termination_reason"] not in TERMINATION_REASONS: raise ValueError("TERMINATION_REASON_INVALID")
    result = {"schema":"tag_ch2_e2_episode_v1", "time_unit":"sim_seconds", "wall_time_unit":"monotonic_seconds", "distance_unit":"meters", **values}
    return result

def save_episode(path: Path, episode: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True); path.write_text(json.dumps(episode, indent=2, sort_keys=True) + "\n", encoding="utf-8")
