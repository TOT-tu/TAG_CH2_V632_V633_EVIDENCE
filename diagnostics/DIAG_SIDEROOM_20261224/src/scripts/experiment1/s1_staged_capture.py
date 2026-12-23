#!/usr/bin/env python3
"""Pure S1 staged-capture rules shared by production and offline tests.

This module does not import ROS and does not decide which method should be
evaluated.  It only defines the frozen event ordering, bounded snapshot pool,
and stage-independent eligibility/selection rules for the new S1 capture
mode.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hashlib
import json
import math
import random
from typing import Any, Iterable


S1_CONFIGURATION_FAMILY = "TAG_CH2_S1_FULL_EXPLORATION_STAGED_C1_V1"
S1_CAPTURE_MODE = "FULL_EXPLORATION_STAGED_C1"
S1_POOL_SEED = 20261213


def canonical_configuration_id(config: dict[str, Any]) -> str:
    payload = {key: value for key, value in config.items() if key != "configuration_id"}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def stage_boundaries(event_count: int) -> dict[str, tuple[int, int]]:
    """Return inclusive 1-based event ranges using frozen ceil-third rules."""
    if type(event_count) is not int or event_count < 0:
        raise ValueError("EVENT_COUNT_INVALID")
    early_end = math.ceil(event_count / 3)
    middle_end = math.ceil(2 * event_count / 3)
    return {
        "Early": (1, early_end),
        "Middle": (early_end + 1, middle_end),
        "Late": (middle_end + 1, event_count),
    }


def event_stage(event_index: int, event_count: int) -> str:
    if type(event_index) is not int or event_index < 1 or event_index > event_count:
        raise ValueError("EVENT_INDEX_OUT_OF_RANGE")
    for stage, (lower, upper) in stage_boundaries(event_count).items():
        if lower <= event_index <= upper:
            return stage
    raise AssertionError("stage boundary implementation gap")


def candidate_batch_key(session_id: Any, batch_id: Any) -> str:
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("CANDIDATE_SESSION_ID_INVALID")
    if type(batch_id) not in (int, str) or str(batch_id) == "":
        raise ValueError("CANDIDATE_BATCH_ID_INVALID")
    return f"{session_id}\x1f{batch_id}"


class DecisionEventIndex:
    """Deduplicate repeated publication of one Candidate Batch identity."""

    def __init__(self) -> None:
        self._keys: set[str] = set()
        self.events: list[dict[str, Any]] = []

    def observe(self, event: dict[str, Any]) -> dict[str, Any] | None:
        key = candidate_batch_key(event.get("candidate_session_id"), event.get("candidate_batch_id"))
        if key in self._keys:
            return None
        self._keys.add(key)
        item = dict(event)
        item["decision_event_index"] = len(self.events) + 1
        item["candidate_batch_identity"] = key
        self.events.append(item)
        return item


@dataclass(frozen=True)
class SnapshotPoolDecision:
    event_index: int
    action: str
    reason: str
    evicted_event_index: int | None = None


class StagedSnapshotPool:
    """Deterministic bounded pool: early 2 + middle reservoir 18 + latest 4.

    The pool stores event identities only.  The production exporter owns the
    immutable C1 bundle and applies this same admission sequence before disk
    publication; this class is also used by the offline selector tests.
    """

    def __init__(self, *, early_reserved: int = 2, middle_capacity: int = 18,
                 latest_reserved: int = 4, seed: int = S1_POOL_SEED) -> None:
        if early_reserved < 0 or middle_capacity < 0 or latest_reserved < 0:
            raise ValueError("SNAPSHOT_POOL_CAPACITY_INVALID")
        self.early_reserved = early_reserved
        self.middle_capacity = middle_capacity
        self.latest_reserved = latest_reserved
        self.capacity = early_reserved + middle_capacity + latest_reserved
        self._rng = random.Random(seed)
        self._early: list[int] = []
        self._middle: list[int] = []
        # Number of items that have entered the middle reservoir stream.  This
        # is deliberately independent of the current reservoir length: once
        # the reservoir is full, standard reservoir sampling draws from the
        # complete stream prefix, not from ``len(_middle)``.
        self._middle_seen = 0
        self._latest: deque[int] = deque()
        self.decisions: list[SnapshotPoolDecision] = []

    def _admit_middle(self, event_index: int) -> None:
        self._middle_seen += 1
        if len(self._middle) < self.middle_capacity:
            self._middle.append(event_index)
            self.decisions.append(SnapshotPoolDecision(
                event_index, "RETAIN_MIDDLE", "MIDDLE_RESERVOIR_FREE_SLOT"))
            return
        draw = self._rng.randrange(self._middle_seen)
        if draw < self.middle_capacity:
            evicted = self._middle[draw]
            self._middle[draw] = event_index
            self.decisions.append(SnapshotPoolDecision(
                event_index, "REPLACE_MIDDLE", "MIDDLE_RESERVOIR_DRAW", evicted))
        else:
            self.decisions.append(SnapshotPoolDecision(
                event_index, "DISCARD", "MIDDLE_RESERVOIR_DRAW"))

    def observe(self, event_index: int) -> SnapshotPoolDecision:
        if type(event_index) is not int or event_index < 1:
            raise ValueError("EVENT_INDEX_INVALID")
        if event_index <= self.early_reserved:
            self._early.append(event_index)
            decision = SnapshotPoolDecision(event_index, "RETAIN_EARLY", "EARLY_RESERVED")
            self.decisions.append(decision)
            return decision
        self._latest.append(event_index)
        if len(self._latest) <= self.latest_reserved:
            decision = SnapshotPoolDecision(event_index, "RETAIN_LATEST", "LATEST_RESERVED")
            self.decisions.append(decision)
            return decision
        moved = self._latest.popleft()
        self._admit_middle(moved)
        decision = SnapshotPoolDecision(event_index, "RETAIN_LATEST", "LATEST_RESERVED")
        self.decisions.append(decision)
        return decision

    def retained_event_indices(self) -> list[int]:
        return sorted(set(self._early + self._middle + list(self._latest)))

    def manifest(self, event_count: int) -> dict[str, Any]:
        retained = self.retained_event_indices()
        return {
            "schema": "tag_ch2_s1_snapshot_pool_manifest_v1",
            "pool_capacity": self.capacity,
            "early_reserved": self.early_reserved,
            "middle_reservoir_capacity": self.middle_capacity,
            "middle_stream_seen": self._middle_seen,
            "latest_reserved": self.latest_reserved,
            "reservoir_seed": S1_POOL_SEED,
            "event_count": event_count,
            "retained_event_indices": retained,
            "retained_count": len(retained),
            "late_event_opportunity": any(
                event_count >= 3 and index > math.ceil(2 * event_count / 3)
                for index in retained
            ),
            "capacity_exceeded": event_count > self.capacity,
            "selection_basis": "EVENT_ORDER_ONLY",
            "method_results_used": False,
        }


def select_staged_problems(records: Iterable[dict[str, Any]],
                           event_count: int, *, per_stage_limit: int = 2,
                           min_candidate_count: int = 2,
                           max_candidate_count: int = 12) -> list[dict[str, Any]]:
    """Select earliest valid distinct-batch records independently per stage."""
    if per_stage_limit <= 0:
        raise ValueError("STAGE_SELECTION_LIMIT_INVALID")
    ordered = sorted(records, key=lambda row: int(row.get("decision_event_index", 10**9)))
    selected_by_stage: dict[str, int] = {name: 0 for name in stage_boundaries(event_count)}
    batches_by_stage: dict[str, set[str]] = {name: set() for name in selected_by_stage}
    output: list[dict[str, Any]] = []
    for source in ordered:
        item = dict(source)
        index = item.get("decision_event_index")
        stage = event_stage(index, event_count) if type(index) is int and 1 <= index <= event_count else None
        item["stage"] = stage or "UNCLASSIFIED"
        item["selection_status"] = "NOT_SELECTED"
        item["selection_reason"] = "NOT_ELIGIBLE"
        if stage is None:
            item["selection_reason"] = "EVENT_INDEX_NOT_IN_COMPLETE_SEQUENCE"
        elif not item.get("strict_loader_status") == "PASS":
            item["selection_reason"] = "STRICT_C1_LOADER_NOT_PASS"
        elif type(item.get("candidate_count")) is not int or not min_candidate_count <= item["candidate_count"] <= max_candidate_count:
            item["selection_reason"] = "CANDIDATE_COUNT_OUT_OF_SELECTION_RANGE"
        else:
            batch = str(item.get("candidate_batch_id", ""))
            if selected_by_stage[stage] >= per_stage_limit:
                item["selection_reason"] = "STAGE_SELECTION_LIMIT_REACHED"
            elif batch in batches_by_stage[stage]:
                item["selection_reason"] = "SAME_CANDIDATE_BATCH_IN_STAGE"
            else:
                selected_by_stage[stage] += 1
                batches_by_stage[stage].add(batch)
                item["selection_status"] = "SELECTED"
                item["selection_reason"] = "EARLIEST_ELIGIBLE_IN_STAGE"
                item["selected_rank_in_stage"] = selected_by_stage[stage]
        for field in (
            "reference_result", "reference_cost", "risk_score", "sensitivity",
            "critical_perturbation", "first_goal_flip", "planner_result",
        ):
            item.pop(field, None)
        output.append(item)
    return output


def validate_s1_config(config: dict[str, Any]) -> None:
    if config.get("configuration_family") != S1_CONFIGURATION_FAMILY:
        raise ValueError("S1_CONFIGURATION_FAMILY_INVALID")
    if config.get("configuration_id") != canonical_configuration_id(config):
        raise ValueError("S1_CONFIGURATION_ID_INVALID")
    if config.get("configuration_version") in {"V2", "V3"}:
        parameters = config.get("runtime_parameter_contract", {}).get("frontier_explorer", {})
        expected_parameters = dict(return_to_start_on_complete=True, autostart=False,
            control_service_enabled=True, tag_ch2_candidate_export_enabled=True,
            dp_solver_candidate_limit=12, dp_planning_horizon=8, tag_ch2_decision_mode='original_mrtsp')
        if config.get("configuration_version") == "V3":
            expected_parameters["tag_ch2_max_navigate_submissions"] = 30
        if any(type(parameters.get(k)) is not type(v) or parameters[k] != v
               for k, v in expected_parameters.items()):
            raise ValueError("RETURN_CONFIGURATION_GATE_FAIL")
        if config.get("stage_definition", {}).get("basis") not in {
                "NONEMPTY_DECISION_ORDINAL_V2", "NONEMPTY_DECISION_ORDINAL_V3"}:
            raise ValueError("S1_STAGED_STAGE_BASIS_INVALID")
    limits = config.get("capture_limits", {})
    expected = {
        "full_exploration_wall_limit_s": 900,
        "max_navigate_goals": 30,
        "max_selected_problems": 6,
        "max_frozen_snapshot_pool": 24,
    }
    for key, value in expected.items():
        if limits.get(key) != value:
            raise ValueError(f"S1_{key.upper()}_INVALID")
    pool = config.get("snapshot_pool", {})
    if (pool.get("early_reserved"), pool.get("middle_reservoir_capacity"), pool.get("latest_reserved")) != (2, 18, 4):
        raise ValueError("S1_SNAPSHOT_POOL_RULE_INVALID")
    if config.get("planning", {}).get("configured_planning_horizon") != 8:
        raise ValueError("S1_K_CONFIGURATION_INVALID")
    if set(config.get("scenes", {})) != {"bookstore", "corridor"}:
        raise ValueError("S1_SCENE_SET_INVALID")
    baseline_readiness = config.get("readiness_only_baseline") is True
    if baseline_readiness and config.get("configuration_version") != "S0_BASELINE_READINESS":
        raise ValueError("S0_BASELINE_CONFIGURATION_VERSION_INVALID")
    for scene, entry in config["scenes"].items():
        pose = entry.get("start_pose", {})
        expected_start_id = (config.get("readiness_start_id") or f"{scene.upper()}_S0") \
            if baseline_readiness and scene == "bookstore" else (
                "BOOKSTORE_S1_R1" if config.get("configuration_version") == "V3" and scene == "bookstore"
                else f"{scene.upper()}_S1")
        if entry.get("start_id") != expected_start_id:
            raise ValueError(f"S1_{scene.upper()}_START_ID_INVALID")
        if any(type(pose.get(name)) not in (int, float) for name in ("x", "y", "z", "yaw")):
            raise ValueError(f"S1_{scene.upper()}_START_POSE_INVALID")
        if entry.get("start_geometry_validation") != "STATIC_CLEARANCE_REVIEW_PASS_RUNTIME_READINESS_REQUIRED":
            raise ValueError(f"S1_{scene.upper()}_GEOMETRY_STATUS_INVALID")
        if config.get("configuration_version") == "V3" and scene == "bookstore":
            expected_pose = {"x": -4.956198621824216, "y": 5.530404044356381,
                             "z": 0.11, "yaw": -2.653717756491}
            if entry.get("start_id") != "BOOKSTORE_S1_R1" or entry.get("start_pose") != expected_pose:
                raise ValueError("BOOKSTORE_S1_R1_POSE_IDENTITY_MISMATCH")


def select_staged_v2(records, decision_events, retained=None):
    """Versioned derived selection; preserve original event IDs, deduplicate globally."""
    events, keys, ordinal = [], set(), 0
    for event in decision_events:
        key = candidate_batch_key(event.get('candidate_session_id'), event.get('candidate_batch_id'))
        if key in keys:
            continue
        keys.add(key)
        item = dict(event)
        m = item.get('candidate_count', item.get('candidate_count_M'))
        if type(m) is not int or m < 0:
            raise ValueError('CANDIDATE_COUNT_INVALID')
        if m >= 1:
            ordinal += 1
        item['nonempty_decision_ordinal'] = ordinal if m >= 1 else None
        events.append(item)
    by_key = {candidate_batch_key(e['candidate_session_id'], e['candidate_batch_id']): e for e in events}
    counts = dict.fromkeys(('Early', 'Middle', 'Late'), 0)
    selected_ids, output = set(), []
    for record in sorted(records, key=lambda r: r['decision_event_index']):
        item = dict(record)
        event = by_key.get(candidate_batch_key(item['candidate_session_id'], item['candidate_batch_id']))
        index = event.get('nonempty_decision_ordinal') if event else None
        stage = event_stage(index, ordinal) if index else None
        item.update(nonempty_decision_ordinal=index, stage=stage, selection_status='NOT_SELECTED')
        reason = 'NOT_ELIGIBLE'
        if (not event or event['decision_event_index'] != item['decision_event_index']
                or event.get('candidate_count', event.get('candidate_count_M')) != item['candidate_count']):
            reason = 'EVENT_IDENTITY_MISMATCH'
        elif item.get('strict_loader_status') != 'PASS':
            reason = 'STRICT_C1_LOADER_NOT_PASS'
        elif item.get('fixed_problem_data_qualification', 'ELIGIBLE_FOR_CONTROLLED_OFFLINE_ANALYSIS') != 'ELIGIBLE_FOR_CONTROLLED_OFFLINE_ANALYSIS':
            reason = 'DATA_QUALIFICATION_NOT_GRANTED'
        elif not 2 <= item['candidate_count'] <= 12 or stage is None:
            reason = 'CANDIDATE_COUNT_OUT_OF_SELECTION_RANGE'
        elif retained is not None and item['decision_event_index'] not in retained:
            reason = 'NOT_RETAINED_BY_POOL'
        elif item['problem_id'] in selected_ids:
            reason = 'DUPLICATE_PROBLEM_ID'
        elif counts[stage] >= 2:
            reason = 'STAGE_SELECTION_LIMIT_REACHED'
        else:
            counts[stage] += 1
            selected_ids.add(item['problem_id'])
            item['selection_status'] = 'SELECTED'
            reason = 'EARLIEST_ELIGIBLE_IN_STAGE'
        item['selection_reason'] = reason
        output.append(item)
    return {'nonempty_event_count': ordinal, 'events': events, 'records': output,
            'selected_by_stage': counts, 'stage_boundaries': stage_boundaries(ordinal)}
