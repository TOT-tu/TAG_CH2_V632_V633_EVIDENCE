#!/usr/bin/env python3
"""Offline analysis of pre-truncation candidate pools across gain exponents alpha in {0, 0.5, 1}.

Reads production decision_<id>_traces.json and/or decision_<id>.json containing
schema `tag_ch2_candidate_pool_pre_truncation_v1`. Independently recomputes N, M,
received/rejected/truncated counts, truncation_applied, Euclidean distances, and
alpha=0 baseline pool; cross-checks audit vs trace when both files exist (never
silently overwriting); isolates any inconsistent record out of statistics; and
reports dual scopes:
  1) `all_nonempty_snapshot_batches`: all valid AVAILABLE snapshot rounds.
  2) `successful_published_decisions`: strictly valid AVAILABLE rounds with a
     complete matrix and published non-rejected selection (excluding rebuilds).
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


ALPHAS = (0.0, 0.5, 1.0)
DIST_TOL_M = 1.0e-4
TIE_EPS = 1.0e-12


def _candidate_identity(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        item.get("source_index"),
        item.get("pre_suppression_source_index"),
        item.get("source_id"),
    )


def _tie_eps(a: float, b: float) -> float:
    return TIE_EPS * max(1.0, abs(a), abs(b))


def _compute_score(item: dict[str, Any], alpha: float) -> float:
    dist = float(item["euclidean_distance_m"])
    size_raw = item.get("frontier_size")
    if isinstance(size_raw, bool) or not isinstance(size_raw, int) or size_raw <= 0:
        raise ValueError(f"NON_POSITIVE_FRONTIER_SIZE:{item.get('source_index')}:{size_raw}")
    if alpha == 0.0:
        return dist
    try:
        denom = float(size_raw) ** alpha
    except OverflowError as exc:
        raise ValueError(f"PREFILTER_POW_OVERFLOW:{item.get('source_index')}:{size_raw}^{alpha}") from exc
    if not math.isfinite(denom) or denom <= 0.0:
        raise ValueError(f"PREFILTER_POW_NON_FINITE:{item.get('source_index')}:{size_raw}^{alpha}")
    score = dist / denom
    if not math.isfinite(score) or (dist > 0.0 and score <= 0.0):
        raise ValueError(f"PREFILTER_SCORE_UNDERFLOW_OR_NON_FINITE:{item.get('source_index')}:{score}")
    return score


def _rank_candidates(valid_candidates: list[dict[str, Any]], alpha: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (ranked_list, cross_score_tie_pairs) matching C++ `prefilter_less`.

    Uses exact unrounded score ascending, with ties broken by verified canonical
    `sorted_rank` (which already encodes C++ `normalized_less` deterministic tie-breaking).
    """
    scored = []
    for item in valid_candidates:
        sc = _compute_score(item, alpha)
        scored.append((sc, item))

    scored.sort(key=lambda pair: (pair[0], int(pair[1]["sorted_rank"])))

    tie_pairs = []
    for i in range(len(scored)):
        for j in range(i + 1, len(scored)):
            s1, it1 = scored[i]
            s2, it2 = scored[j]
            if abs(s1 - s2) <= _tie_eps(s1, s2):
                d1 = float(it1["euclidean_distance_m"])
                d2 = float(it2["euclidean_distance_m"])
                tie_pairs.append({
                    "rank_a": i + 1,
                    "rank_b": j + 1,
                    "source_index_a": it1["source_index"],
                    "source_index_b": it2["source_index"],
                    "score_a": s1,
                    "score_b": s2,
                    "different_distances": abs(d1 - d2) > _tie_eps(d1, d2),
                })
    return [it for _, it in scored], tie_pairs


def _load_round_files(episode_dir: Path) -> list[tuple[int, Path | None, dict[str, Any] | None, Path | None, dict[str, Any] | None]]:
    trace_map: dict[int, tuple[Path, dict[str, Any]]] = {}
    audit_map: dict[int, tuple[Path, dict[str, Any]]] = {}
    for p in episode_dir.glob("decision_*_traces.json"):
        if p.name.startswith("decision_") and p.name.endswith("_traces.json"):
            mid = p.name[len("decision_"):-len("_traces.json")]
            if mid.isdigit():
                trace_map[int(mid)] = (p, json.loads(p.read_text()))
    for p in episode_dir.glob("decision_*.json"):
        mid = p.stem.removeprefix("decision_")
        if mid.isdigit():
            audit_map[int(mid)] = (p, json.loads(p.read_text()))
    all_ids = sorted(set(trace_map) | set(audit_map))
    out = []
    for did in all_ids:
        ap, ad = audit_map.get(did, (None, None))
        tp, td = trace_map.get(did, (None, None))
        out.append((did, ap, ad, tp, td))
    return out


def _validate_and_recompute_pre_truncation(
    file_decision_id: int,
    payload: dict[str, Any],
    pre: dict[str, Any],
) -> tuple[bool, list[str], dict[str, Any]]:
    """Independently recompute and validate all pre-truncation invariants."""
    errors: list[str] = []
    if payload.get("decision_id") != file_decision_id:
        errors.append(f"FILE_DECISION_ID_MISMATCH:{file_decision_id}!={payload.get('decision_id')}")
    if pre.get("decision_id") != file_decision_id:
        errors.append(f"PRE_DECISION_ID_MISMATCH:{file_decision_id}!={pre.get('decision_id')}")

    snap_status = pre.get("snapshot_status")
    if snap_status not in {"AVAILABLE", "EMPTY_POOL", "SNAPSHOT_MISSING"}:
        errors.append(f"INVALID_SNAPSHOT_STATUS:{snap_status}")
        return False, errors, {}

    if snap_status == "SNAPSHOT_MISSING":
        return len(errors) == 0, errors, {"snapshot_status": "SNAPSHOT_MISSING"}

    valid_cands = pre.get("valid_candidates")
    rej_cands = pre.get("rejected_candidates")
    if not isinstance(valid_cands, list) or not isinstance(rej_cands, list):
        errors.append("CANDIDATE_LISTS_NOT_ARRAYS")
        return False, errors, {}

    max_k = pre.get("max_candidates_limit")
    if not isinstance(max_k, int) or max_k <= 0:
        errors.append(f"INVALID_MAX_CANDIDATES_LIMIT:{max_k}")
        return False, errors, {}

    recomputed_n = len(valid_cands)
    recomputed_rej = len(rej_cands)
    recomputed_recv = recomputed_n + recomputed_rej
    recomputed_m = min(recomputed_n, max_k)
    recomputed_trunc_cnt = max(0, recomputed_n - max_k)
    recomputed_trunc_applied = recomputed_n > max_k

    # Check summary counts against recomputed values (never trust summary flags blindly!)
    if pre.get("received_count") != recomputed_recv:
        errors.append(f"SUMMARY_RECEIVED_COUNT_MISMATCH:{pre.get('received_count')}!={recomputed_recv}")
    if pre.get("rejected_count") != recomputed_rej:
        errors.append(f"SUMMARY_REJECTED_COUNT_MISMATCH:{pre.get('rejected_count')}!={recomputed_rej}")
    if pre.get("valid_count_before_truncation_n") != recomputed_n:
        errors.append(f"SUMMARY_VALID_N_MISMATCH:{pre.get('valid_count_before_truncation_n')}!={recomputed_n}")
    if pre.get("pooled_count_m") != recomputed_m:
        errors.append(f"SUMMARY_POOLED_M_MISMATCH:{pre.get('pooled_count_m')}!={recomputed_m}")
    if pre.get("truncated_count") != recomputed_trunc_cnt:
        errors.append(f"SUMMARY_TRUNCATED_COUNT_MISMATCH:{pre.get('truncated_count')}!={recomputed_trunc_cnt}")
    if pre.get("truncation_applied") is not recomputed_trunc_applied:
        errors.append(f"SUMMARY_TRUNCATION_APPLIED_MISMATCH:{pre.get('truncation_applied')}!={recomputed_trunc_applied}")

    if snap_status == "EMPTY_POOL":
        if recomputed_m != 0:
            errors.append(f"EMPTY_POOL_HAS_NONZERO_M:{recomputed_m}")
        # Still check source identity uniqueness among rejected items
        seen_ids = set()
        for rc in rej_cands:
            cid = _candidate_identity(rc)
            if cid in seen_ids:
                errors.append(f"DUPLICATE_CANDIDATE_IDENTITY:{cid}")
            seen_ids.add(cid)
        return len(errors) == 0, errors, {
            "snapshot_status": "EMPTY_POOL",
            "recomputed_n": recomputed_n,
            "recomputed_m": recomputed_m,
            "recomputed_rej": recomputed_rej,
        }

    if recomputed_m == 0:
        errors.append("AVAILABLE_STATUS_WITH_ZERO_M")
        return False, errors, {}

    # Detect V6.5 legacy vs V6.7 prefilter schema strictly (never silently fall back to 0 on partial V6.7).
    sort_params = pre.get("active_sorting_parameters")
    idx_bases = pre.get("index_bases")
    has_cge_param = isinstance(sort_params, dict) and ("candidate_gain_exponent" in sort_params)
    has_pf_base = isinstance(idx_bases, dict) and ("prefilter_rank_base" in idx_bases)
    cand_pf_keys = ("prefilter_rank", "prefilter_score", "prefilter_score_status")
    any_cand_pf = any(any(k in vc for k in cand_pf_keys) for vc in valid_cands)
    all_cand_pf = all(all(k in vc for k in cand_pf_keys) for vc in valid_cands)

    if not has_cge_param and not has_pf_base and not any_cand_pf:
        record_format = "V6_5_LEGACY"
        active_cge = 0.0
    elif has_cge_param and has_pf_base and all_cand_pf:
        record_format = "V6_7_PREFILTER"
        if idx_bases.get("prefilter_rank_base") != 1:
            errors.append(f"INVALID_PREFILTER_RANK_BASE:{idx_bases.get('prefilter_rank_base')}")
        raw_cge = sort_params.get("candidate_gain_exponent")
        if (isinstance(raw_cge, bool) or not isinstance(raw_cge, (int, float))
                or not math.isfinite(float(raw_cge)) or not (0.0 <= float(raw_cge) <= 2.0)):
            errors.append(f"INVALID_CANDIDATE_GAIN_EXPONENT:{raw_cge}")
            active_cge = 0.0
        else:
            active_cge = float(raw_cge)
    else:
        errors.append(
            f"PARTIAL_V6_7_PREFILTER_FIELDS:has_cge={has_cge_param},has_pf_base={has_pf_base},all_cand_pf={all_cand_pf}"
        )
        return False, errors, {}

    # V6.7 records MUST carry and satisfy the three unified path-cost parameters.
    if record_format == "V6_7_PREFILTER":
        for pname, pexpected in (
            ("distance_weight", 1.0), ("gain_exponent", 0.0), ("sensor_range_m", 0.0)
        ):
            if pname not in sort_params:
                errors.append(f"V6_7_PATH_PARAMETER_MISSING:{pname}")
                continue
            raw = sort_params[pname]
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                errors.append(f"V6_7_PATH_PARAMETER_NOT_NUMERIC:{pname}:{raw!r}")
            elif not math.isfinite(float(raw)):
                errors.append(f"V6_7_PATH_PARAMETER_NON_FINITE:{pname}:{raw!r}")
            elif abs(float(raw) - pexpected) > 1e-9:
                errors.append(f"V6_7_PATH_PARAMETER_VALUE_MISMATCH:{pname}:expected={pexpected}:got={raw}")
    # Check baseline unified path-cost sorting parameters if present (V6.5 legacy behavior unchanged)
    elif isinstance(sort_params, dict):
        dw = sort_params.get("distance_weight")
        ge = sort_params.get("gain_exponent")
        sr = sort_params.get("sensor_range_m")
        if dw is not None and abs(float(dw) - 1.0) > 1e-9:
            errors.append(f"NON_BASELINE_DISTANCE_WEIGHT:{dw}")
        if ge is not None and abs(float(ge) - 0.0) > 1e-9:
            errors.append(f"NON_BASELINE_GAIN_EXPONENT:{ge}")
        if sr is not None and abs(float(sr) - 0.0) > 1e-9:
            errors.append(f"NON_BASELINE_SENSOR_RANGE:{sr}")

    # Check robot_position for Euclidean distance recomputation
    rpos = pre.get("robot_position")
    robot_xy = None
    if isinstance(rpos, dict) and rpos.get("x_status") == "FINITE" and rpos.get("y_status") == "FINITE":
        robot_xy = (float(rpos["x"]), float(rpos["y"]))

    seen_identities: set[tuple[Any, ...]] = set()
    prev_dist = -1.0
    recomp_scores: list[tuple[float, int]] = []
    for idx, vc in enumerate(valid_cands):
        cid = _candidate_identity(vc)
        if cid in seen_identities:
            errors.append(f"DUPLICATE_CANDIDATE_IDENTITY:{cid}")
        seen_identities.add(cid)

        expected_rank = idx + 1
        if vc.get("sorted_rank") != expected_rank:
            errors.append(f"SORTED_RANK_MISMATCH:idx={idx}:got={vc.get('sorted_rank')}")

        # Distance & sorting_cost verification (canonical normalized_less order)
        dist = vc.get("euclidean_distance_m")
        scost = vc.get("sorting_cost")
        if isinstance(dist, bool) or not isinstance(dist, (int, float)) or not math.isfinite(float(dist)) or float(dist) < 0.0:
            errors.append(f"INVALID_EUCLIDEAN_DISTANCE:idx={idx}:{dist}")
        else:
            fdist = float(dist)
            if fdist + 1e-9 < prev_dist:
                errors.append(f"ALPHA0_DISTANCE_NOT_MONOTONIC:idx={idx}:{fdist}<{prev_dist}")
            prev_dist = fdist
            rep = vc.get("representative_position")
            if robot_xy is not None and isinstance(rep, dict) and rep.get("x_status") == "FINITE" and rep.get("y_status") == "FINITE":
                recomp_d = math.hypot(float(rep["x"]) - robot_xy[0], float(rep["y"]) - robot_xy[1])
                if abs(recomp_d - fdist) > DIST_TOL_M:
                    errors.append(f"EUCLIDEAN_DISTANCE_COORD_MISMATCH:idx={idx}:{fdist}!={recomp_d:.6f}")
            if isinstance(scost, (int, float)) and abs(float(scost) - fdist) > DIST_TOL_M:
                errors.append(f"SORTING_COST_MISMATCH:idx={idx}:{scost}!={fdist}")
            try:
                sc_val = _compute_score(vc, active_cge)
                recomp_scores.append((sc_val, idx))
            except ValueError as exc:
                errors.append(str(exc))

    # Recompute expected prefilter_rank, admitted_to_pool, and canonical pooled_candidate_id
    if len(recomp_scores) == recomputed_n:
        pf_order = sorted(recomp_scores, key=lambda pair: (pair[0], pair[1]))
        expected_pf_rank = {idx: r + 1 for r, (_, idx) in enumerate(pf_order)}
        expected_admitted_set = {idx for _, idx in pf_order[:recomputed_m]}
        expected_pool_id: dict[int, int] = {}
        next_pid = 1
        for idx in range(recomputed_n):
            if idx in expected_admitted_set:
                expected_pool_id[idx] = next_pid
                next_pid += 1

        score_by_idx = {idx: sc for sc, idx in recomp_scores}
        admitted_count = 0
        for idx, vc in enumerate(valid_cands):
            exp_adm = idx in expected_admitted_set
            admitted = vc.get("admitted_to_pool")
            if admitted is not exp_adm:
                errors.append(f"ADMITTED_FLAG_MISMATCH:idx={idx}:expected={exp_adm}:got={admitted}")
            if exp_adm:
                admitted_count += 1
                if vc.get("pooled_candidate_id") != expected_pool_id[idx]:
                    errors.append(
                        f"POOLED_CANDIDATE_ID_MISMATCH:idx={idx}:expected={expected_pool_id[idx]}:got={vc.get('pooled_candidate_id')}"
                    )
                if vc.get("exclusion_reason") != "NONE":
                    errors.append(f"ADMITTED_HAS_EXCLUSION_REASON:idx={idx}:{vc.get('exclusion_reason')}")
            else:
                if vc.get("pooled_candidate_id") is not None:
                    errors.append(f"EXCLUDED_HAS_POOLED_ID:idx={idx}:{vc.get('pooled_candidate_id')}")
                if vc.get("exclusion_reason") != "TRUNCATED_BY_MAX_CANDIDATES":
                    errors.append(f"EXCLUDED_REASON_MISMATCH:idx={idx}:{vc.get('exclusion_reason')}")

            if record_format == "V6_7_PREFILTER":
                if vc.get("prefilter_rank") != expected_pf_rank[idx]:
                    errors.append(
                        f"PREFILTER_RANK_MISMATCH:idx={idx}:expected={expected_pf_rank[idx]}:got={vc.get('prefilter_rank')}"
                    )
                if vc.get("prefilter_score_status") != "FINITE":
                    errors.append(f"PREFILTER_SCORE_STATUS_INVALID:idx={idx}:{vc.get('prefilter_score_status')}")
                rec_ps = vc.get("prefilter_score")
                if isinstance(rec_ps, bool) or not isinstance(rec_ps, (int, float)) or not math.isfinite(float(rec_ps)):
                    errors.append(f"PREFILTER_SCORE_NON_FINITE:idx={idx}:{rec_ps}")
                elif abs(float(rec_ps) - score_by_idx[idx]) > DIST_TOL_M:
                    errors.append(f"PREFILTER_SCORE_MISMATCH:idx={idx}:{rec_ps}!={score_by_idx[idx]:.6f}")

        if admitted_count != recomputed_m:
            errors.append(f"ADMITTED_COUNT_MISMATCH:{admitted_count}!={recomputed_m}")

    for rc in rej_cands:
        cid = _candidate_identity(rc)
        if cid in seen_identities:
            errors.append(f"DUPLICATE_CANDIDATE_IDENTITY:{cid}")
        seen_identities.add(cid)

    return len(errors) == 0, errors, {
        "snapshot_status": "AVAILABLE",
        "recomputed_n": recomputed_n,
        "recomputed_m": recomputed_m,
        "recomputed_rej": recomputed_rej,
        "recomputed_recv": recomputed_recv,
        "recomputed_trunc_cnt": recomputed_trunc_cnt,
        "recomputed_trunc_applied": recomputed_trunc_applied,
        "max_k": max_k,
        "record_format": record_format,
        "active_candidate_gain_exponent": active_cge,
    }


def _is_successful_published_decision(
    audit_data: dict[str, Any] | None,
    trace_data: dict[str, Any] | None,
    pooled_m: int,
) -> tuple[bool, str]:
    """Verify complete matrix + non-rejected published selection using BOTH audit & trace.

    Single-file rounds are allowed in `all_nonempty_snapshot_batches`, but CANNOT
    infer published completion from pre-publish trace alone or matrix-less audit alone.
    """
    if audit_data is None and trace_data is None:
        return False, "EXCLUDED_NO_DECISION_PAYLOAD"
    if audit_data is None:
        return False, "EXCLUDED_MISSING_AUDIT_FILE"
    if trace_data is None:
        return False, "EXCLUDED_MISSING_TRACE_FILE"

    # Cross-check shared identity & status between audit and trace
    if audit_data.get("decision_id") != trace_data.get("decision_id"):
        return False, f"EXCLUDED_AUDIT_TRACE_DECISION_ID_CONFLICT:{audit_data.get('decision_id')}!={trace_data.get('decision_id')}"
    if audit_data.get("core_selected") != trace_data.get("core_selected"):
        return False, f"EXCLUDED_AUDIT_TRACE_CORE_SELECTED_CONFLICT:{audit_data.get('core_selected')}!={trace_data.get('core_selected')}"
    if audit_data.get("publish_stage_rejected") != trace_data.get("publish_stage_rejected"):
        return False, f"EXCLUDED_AUDIT_TRACE_PUBLISH_REJECTED_CONFLICT:{audit_data.get('publish_stage_rejected')}!={trace_data.get('publish_stage_rejected')}"
    if audit_data.get("published_full_plancost_status") != trace_data.get("published_full_plancost_status"):
        return False, f"EXCLUDED_AUDIT_TRACE_PUBLISHED_STATUS_CONFLICT:{audit_data.get('published_full_plancost_status')}!={trace_data.get('published_full_plancost_status')}"

    # Strict complete-matrix allowlist
    mat_status = trace_data.get("matrix_query_status")
    if mat_status not in {"FULL_MATRIX_RESOLVED", "ROLLING_PLANNER_MATRIX"}:
        return False, f"EXCLUDED_MATRIX_STATUS_NOT_COMPLETE:{mat_status}"

    expected_rel = pooled_m * pooled_m
    if trace_data.get("expected_relation_count") != expected_rel:
        return False, f"EXCLUDED_EXPECTED_RELATION_COUNT_MISMATCH:{trace_data.get('expected_relation_count')}!={expected_rel}"
    if trace_data.get("resolved_relation_count") != expected_rel:
        return False, f"EXCLUDED_RESOLVED_RELATION_COUNT_INCOMPLETE:{trace_data.get('resolved_relation_count')}!={expected_rel}"
    if trace_data.get("partial_matrix_unknown_edge_count") != 0:
        return False, f"EXCLUDED_UNKNOWN_MATRIX_EDGES:{trace_data.get('partial_matrix_unknown_edge_count')}"

    if trace_data.get("core_selected") is not True or audit_data.get("core_selected") is not True:
        return False, "EXCLUDED_CORE_NOT_SELECTED"
    if trace_data.get("publish_stage_rejected") is True or audit_data.get("publish_stage_rejected") is True:
        return False, "EXCLUDED_PUBLISH_STAGE_REJECTED"
    if trace_data.get("published_full_plancost_status") != 1 or audit_data.get("published_full_plancost_status") != 1:
        return False, f"EXCLUDED_PUBLISHED_FULL_STATUS:{trace_data.get('published_full_plancost_status')}"
    if audit_data.get("status") != 1 or audit_data.get("full_plancost_status") != 1:
        return False, f"EXCLUDED_AUDIT_STATUS:status={audit_data.get('status')},full={audit_data.get('full_plancost_status')}"
    return True, "INCLUDED"


def _extract_nav_dispatched_decision_ids(episode_dir: Path) -> list[int] | None:
    log_path = episode_dir / "frontier_explorer.log"
    if not log_path.is_file():
        return None
    import re
    dispatched = sorted({
        int(m.group(1))
        for m in re.finditer(r"DECISION_ACCEPTED .*decision=(\d+) ", log_path.read_text(errors="replace"))
    })
    return dispatched


def _init_scope_bucket() -> dict[str, Any]:
    comps = {}
    for alpha in ALPHAS:
        if alpha == 0.0:
            continue
        key = f"alpha_{alpha:g}_vs_alpha_0"
        comps[key] = {
            "alpha": alpha,
            "applicable_truncated_rounds": 0,
            "set_changed_rounds": 0,
            "set_change_rate_among_truncated": "NO_APPLICABLE_SAMPLES",
            "total_replacements_among_truncated": 0,
            "mean_replacements_per_truncated_round": "NO_APPLICABLE_SAMPLES",
            "reorder_only_rounds_among_available": 0,
            "reorder_only_rounds_among_truncated": 0,
            "cross_cutoff_tie_rounds": 0,
            "per_round_details": [],
        }
    return {
        "available_rounds": 0,
        "truncated_rounds_n_gt_limit": 0,
        "truncation_rate": "NO_APPLICABLE_SAMPLES",
        "included_decision_ids": [],
        "excluded_rounds": [],
        "gain_exponent_comparisons": comps,
    }


def _finalize_scope_bucket(bucket: dict[str, Any]) -> None:
    avail = bucket["available_rounds"]
    trunc = bucket["truncated_rounds_n_gt_limit"]
    bucket["truncation_rate"] = (trunc / avail) if avail > 0 else "NO_APPLICABLE_SAMPLES"
    for st in bucket["gain_exponent_comparisons"].values():
        denom = st["applicable_truncated_rounds"]
        if denom > 0:
            st["set_change_rate_among_truncated"] = st["set_changed_rounds"] / denom
            st["mean_replacements_per_truncated_round"] = st["total_replacements_among_truncated"] / denom


ALGO_NODE = "/tag_ch2_online_decision_node"
PATH_PARAM_EXPECTED = {"distance_weight": 1.0, "gain_exponent": 0.0, "sensor_range_m": 0.0}


def _strict_number(raw: Any, name: str, errors: list[str], prefix: str) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        errors.append(f"{prefix}_NOT_NUMERIC:{name}:{raw!r}")
        return None
    if not math.isfinite(float(raw)):
        errors.append(f"{prefix}_NON_FINITE:{name}:{raw!r}")
        return None
    return float(raw)


def _parse_formal_readback(path: Path) -> dict[str, Any]:
    """Parse formal prestart_parameter_readback.json (parameter_results[node] -> list)."""
    info: dict[str, Any] = {"present": True, "path": str(path), "errors": [],
                            "candidate_gain_exponent": None, "candidate_entry_present": False}
    errs = info["errors"]
    try:
        data = json.loads(path.read_text())
    except Exception as exc:  # noqa: BLE001
        errs.append(f"READBACK_UNREADABLE:{type(exc).__name__}")
        return info
    if not isinstance(data, dict) or data.get("schema") != "tag_ch2_prestart_parameter_readback_v1":
        errs.append("READBACK_SCHEMA_INVALID")
        return info
    if data.get("status") != "PASS" or data.get("all_required_parameters_verified") is not True:
        errs.append(f"READBACK_GATE_NOT_PASS:status={data.get('status')}")
    results = data.get("parameter_results")
    group = results.get(ALGO_NODE) if isinstance(results, dict) else None
    if not isinstance(group, list):
        errs.append(f"READBACK_NODE_PARAMETERS_MISSING:{ALGO_NODE}")
        return info
    by_name: dict[str, list[dict[str, Any]]] = {}
    for entry in group:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            by_name.setdefault(entry["name"], []).append(entry)
        else:
            errs.append("READBACK_ENTRY_MALFORMED")
    for name, entries in by_name.items():
        if len(entries) > 1:
            errs.append(f"READBACK_DUPLICATE_ENTRY:{name}")

    def check(name: str, expected_exact: float | None, lo: float | None = None, hi: float | None = None):
        entries = by_name.get(name)
        if not entries:
            return None
        entry = entries[0]
        if entry.get("status") != "PASS":
            errs.append(f"READBACK_ENTRY_STATUS_NOT_PASS:{name}:{entry.get('status')}")
        if entry.get("actual_type") != "double" or entry.get("expected_type") != "double":
            errs.append(f"READBACK_ENTRY_TYPE_NOT_DOUBLE:{name}:{entry.get('actual_type')}")
        actual = _strict_number(entry.get("actual_value"), name, errs, "READBACK_ENTRY")
        expected = _strict_number(entry.get("expected_value"), name, errs, "READBACK_ENTRY")
        if actual is None or expected is None:
            return None
        if abs(actual - expected) > 1e-9:
            errs.append(f"READBACK_ENTRY_ACTUAL_EXPECTED_MISMATCH:{name}:{actual}!={expected}")
        if expected_exact is not None and abs(actual - expected_exact) > 1e-9:
            errs.append(f"READBACK_PATH_PARAMETER_VALUE_MISMATCH:{name}:expected={expected_exact}:got={actual}")
        if lo is not None and not (lo <= actual <= hi):
            errs.append(f"READBACK_ENTRY_OUT_OF_RANGE:{name}:{actual}")
        return actual

    for pname, pexp in PATH_PARAM_EXPECTED.items():
        info[pname] = check(pname, pexp)
        info[pname + "_entry_present"] = pname in by_name
    info["candidate_entry_present"] = "candidate_gain_exponent" in by_name
    info["candidate_gain_exponent"] = check("candidate_gain_exponent", None, 0.0, 2.0)
    return info


def _parse_request(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"present": True, "path": str(path), "errors": [],
                            "candidate_gain_exponent": None, "field_present": False}
    try:
        data = json.loads(path.read_text())
        cfg = data["configuration"]
        if not isinstance(cfg, dict):
            raise ValueError("configuration not object")
    except Exception as exc:  # noqa: BLE001
        info["errors"].append(f"REQUEST_UNREADABLE:{type(exc).__name__}")
        return info
    if "candidate_gain_exponent" in cfg:
        info["field_present"] = True
        v = _strict_number(cfg["candidate_gain_exponent"], "candidate_gain_exponent",
                           info["errors"], "REQUEST_FIELD")
        if v is not None and not (0.0 <= v <= 2.0):
            info["errors"].append(f"REQUEST_FIELD_OUT_OF_RANGE:candidate_gain_exponent:{v}")
            v = None
        info["candidate_gain_exponent"] = v
    return info


def _collect_parameter_sources(episode_dir: Path, explicit: float | None) -> dict[str, Any]:
    """Collect formal sources. Never reports verification when evidence is missing."""
    rb_path = episode_dir / "prestart_parameter_readback.json"
    rq_path = episode_dir / "episode_request.json"
    ctx: dict[str, Any] = {
        "explicit": explicit,
        "readback": _parse_formal_readback(rb_path) if rb_path.is_file() else {"present": False, "errors": []},
        "request": _parse_request(rq_path) if rq_path.is_file() else {"present": False, "errors": []},
        "fatal_errors": [],
    }
    fatal = ctx["fatal_errors"]
    if explicit is not None:
        if isinstance(explicit, bool) or not math.isfinite(explicit) or not (0.0 <= explicit <= 2.0):
            fatal.append(f"EXPLICIT_EXPECTED_INVALID:{explicit}")
    for key in ("readback", "request"):
        fatal.extend(ctx[key]["errors"])
    values = {"explicit": explicit,
              "readback": ctx["readback"].get("candidate_gain_exponent"),
              "request": ctx["request"].get("candidate_gain_exponent")}
    present = {k: v for k, v in values.items() if v is not None}
    ctx["source_values"] = values
    if present and max(present.values()) - min(present.values()) > 1e-9:
        fatal.append(f"PARAMETER_SOURCE_CONFLICT:{present}")
    ctx["consensus_value"] = next(iter(present.values())) if present and not any(
        e.startswith("PARAMETER_SOURCE_CONFLICT") for e in fatal) else None
    return ctx


def analyze_episode_directory(
    episode_dir: Path,
    *,
    data_provenance: str = "OFFLINE_UNSPECIFIED",
    expected_candidate_gain_exponent: float | None = None,
) -> dict[str, Any]:
    round_files = _load_round_files(episode_dir)
    rounds = []
    missing_record_rounds = []
    invalid_or_inconsistent_rounds = []
    snapshot_missing_rounds = []
    empty_pool_rounds = []
    seen_cges: list[float] = []
    seen_formats: set[str] = set()
    episode_param_errors: list[str] = []

    explicit_expected = expected_candidate_gain_exponent
    param_ctx = _collect_parameter_sources(episode_dir, explicit_expected)
    expected_candidate_gain_exponent = param_ctx["consensus_value"]
    episode_param_errors.extend(param_ctx["fatal_errors"])
    param_round_rejections = 0

    scope_all = _init_scope_bucket()
    scope_pub = _init_scope_bucket()

    for did, audit_path, audit_data, trace_path, trace_data in round_files:
        audit_pre = audit_data.get("candidate_pool_pre_truncation") if isinstance(audit_data, dict) else None
        trace_pre = trace_data.get("candidate_pool_pre_truncation") if isinstance(trace_data, dict) else None
        has_audit_pre = isinstance(audit_pre, dict) and audit_pre.get("schema") == "tag_ch2_candidate_pool_pre_truncation_v1"
        has_trace_pre = isinstance(trace_pre, dict) and trace_pre.get("schema") == "tag_ch2_candidate_pool_pre_truncation_v1"

        if not has_audit_pre and not has_trace_pre:
            primary_path = trace_path or audit_path
            primary_data = trace_data or audit_data or {}
            missing_record_rounds.append({
                "decision_id": did,
                "source_file": str(primary_path),
                "status": "MISSING_PRE_TRUNCATION_RECORD",
                "recorded_candidate_count_m": primary_data.get("candidate_count"),
                "note": "Cannot infer pre-truncation N > 4 from M = 4 without pre-truncation record.",
            })
            continue

        # Dual-file cross-check: NEVER silently overwrite when both audit and trace exist!
        if has_audit_pre and has_trace_pre:
            if audit_pre != trace_pre:
                invalid_or_inconsistent_rounds.append({
                    "decision_id": did,
                    "audit_file": str(audit_path),
                    "trace_file": str(trace_path),
                    "reasons": ["AUDIT_TRACE_MISMATCH"],
                })
                continue
            if audit_data.get("batch_id") is not None and audit_pre.get("batch_id") != audit_data.get("batch_id"):
                invalid_or_inconsistent_rounds.append({
                    "decision_id": did,
                    "audit_file": str(audit_path),
                    "trace_file": str(trace_path),
                    "reasons": [f"AUDIT_BATCH_ID_MISMATCH:{audit_data.get('batch_id')}!={audit_pre.get('batch_id')}"],
                })
                continue
        elif audit_data is not None and trace_data is not None:
            # One file has schema v1 and the other exists without it -> inconsistent pair
            invalid_or_inconsistent_rounds.append({
                "decision_id": did,
                "audit_file": str(audit_path),
                "trace_file": str(trace_path),
                "reasons": ["DUAL_FILE_ONE_MISSING_PRE_TRUNCATION"],
            })
            continue

        payload = trace_data if has_trace_pre else audit_data
        pre = trace_pre if has_trace_pre else audit_pre
        assert payload is not None and pre is not None

        ok, errs, recomp = _validate_and_recompute_pre_truncation(did, payload, pre)
        if not ok:
            invalid_or_inconsistent_rounds.append({
                "decision_id": did,
                "source_file": str(trace_path or audit_path),
                "reasons": errs,
            })
            continue

        snap_status = recomp["snapshot_status"]
        if snap_status == "SNAPSHOT_MISSING":
            snapshot_missing_rounds.append(did)
            scope_all["excluded_rounds"].append({"decision_id": did, "reason": "SNAPSHOT_MISSING"})
            scope_pub["excluded_rounds"].append({"decision_id": did, "reason": "SNAPSHOT_MISSING"})
            continue
        if snap_status == "EMPTY_POOL":
            empty_pool_rounds.append(did)
            scope_all["excluded_rounds"].append({"decision_id": did, "reason": "EMPTY_POOL"})
            scope_pub["excluded_rounds"].append({"decision_id": did, "reason": "EMPTY_POOL"})
            continue

        valid_cands = pre["valid_candidates"]
        max_k = recomp["max_k"]
        valid_n = recomp["recomputed_n"]
        pooled_m = recomp["recomputed_m"]
        trunc_applied = recomp["recomputed_trunc_applied"]
        active_cge = recomp["active_candidate_gain_exponent"]
        record_format = recomp["record_format"]
        seen_cges.append(active_cge)
        seen_formats.add(record_format)

        param_reasons: list[str] = []
        if param_ctx["fatal_errors"]:
            param_reasons.extend(param_ctx["fatal_errors"])
        else:
            if record_format == "V6_7_PREFILTER":
                if param_ctx["readback"]["present"] and not param_ctx["readback"]["candidate_entry_present"]:
                    param_reasons.append("READBACK_CANDIDATE_GAIN_EXPONENT_ENTRY_MISSING_FOR_V6_7_RECORDS")
                if param_ctx["request"]["present"] and not param_ctx["request"]["field_present"]:
                    param_reasons.append("REQUEST_CANDIDATE_GAIN_EXPONENT_MISSING_FOR_V6_7_RECORDS")
        if param_reasons:
            param_round_rejections += 1
            invalid_or_inconsistent_rounds.append({
                "decision_id": did,
                "source_file": str(trace_path or audit_path),
                "reasons": ["PARAMETER_SOURCE_VERIFICATION_FAILED"] + param_reasons,
            })
            continue

        if expected_candidate_gain_exponent is not None and abs(active_cge - expected_candidate_gain_exponent) > 1e-9:
            param_round_rejections += 1
            invalid_or_inconsistent_rounds.append({
                "decision_id": did,
                "source_file": str(trace_path or audit_path),
                "reasons": [
                    f"EPISODE_CANDIDATE_GAIN_EXPONENT_CONFIG_MISMATCH:expected={expected_candidate_gain_exponent}:got={active_cge}"
                ],
            })
            continue

        ranked_0, _ = _rank_candidates(valid_cands, 0.0)
        pool_0_ids = [_candidate_identity(c) for c in ranked_0[:max_k]]
        pool_0_set = set(pool_0_ids)

        ranked_active, _ = _rank_candidates(valid_cands, active_cge)
        active_admitted_set = {_candidate_identity(c) for c in ranked_active[:max_k]}
        # Canonical pooled order is sorted_rank order filtered by active_admitted_set
        expected_actual_pool_ids = [
            _candidate_identity(c) for c in valid_cands if _candidate_identity(c) in active_admitted_set
        ]
        recorded_pool_cands = [c for c in valid_cands if c.get("admitted_to_pool")]
        recorded_pool_ids = [_candidate_identity(c) for c in recorded_pool_cands]
        if expected_actual_pool_ids != recorded_pool_ids:
            invalid_or_inconsistent_rounds.append({
                "decision_id": did,
                "source_file": str(trace_path or audit_path),
                "reasons": ["ACTIVE_ALPHA_RECOMPUTED_POOL_MISMATCH_WITH_RECORDED_POOL"],
            })
            continue

        pub_ok, pub_reason = _is_successful_published_decision(audit_data, trace_data, pooled_m)
        target_scopes = [scope_all]
        if pub_ok:
            target_scopes.append(scope_pub)
        else:
            scope_pub["excluded_rounds"].append({"decision_id": did, "reason": pub_reason})

        for sc in target_scopes:
            sc["available_rounds"] += 1
            sc["included_decision_ids"].append(did)
            if trunc_applied:
                sc["truncated_rounds_n_gt_limit"] += 1

        round_entry = {
            "decision_id": did,
            "batch_id": pre.get("batch_id"),
            "record_format_version": record_format,
            "recorded_candidate_gain_exponent": active_cge,
            "valid_count_n": valid_n,
            "pooled_count_m": pooled_m,
            "max_candidates_limit": max_k,
            "truncated_count": recomp["recomputed_trunc_cnt"],
            "truncation_applied": trunc_applied,
            "successful_published_decision": pub_ok,
            "published_scope_status": pub_reason,
            "recorded_actual_pool_source_indices": [c["source_index"] for c in recorded_pool_cands],
            "alpha_0_pool_source_indices": [c["source_index"] for c in ranked_0[:max_k]],
            "comparisons": {},
        }

        for alpha in ALPHAS:
            if alpha == 0.0:
                continue
            key = f"alpha_{alpha:g}_vs_alpha_0"
            ranked_a, tie_pairs = _rank_candidates(valid_cands, alpha)
            pool_a_prefilter_ids = [_candidate_identity(c) for c in ranked_a[:max_k]]
            pool_a_set = set(pool_a_prefilter_ids)
            canonical_pool_a = [c for c in valid_cands if _candidate_identity(c) in pool_a_set]
            replaced_count = len(pool_a_set - pool_0_set)
            set_changed = replaced_count > 0
            reorder_only = (not set_changed) and (pool_a_prefilter_ids != pool_0_ids)
            cross_cutoff_ties = [
                tp for tp in tie_pairs
                if tp["rank_a"] <= max_k < tp["rank_b"]
            ]
            detail = {
                "decision_id": did,
                "batch_id": pre.get("batch_id"),
                "truncation_applied": trunc_applied,
                "alpha_pool_source_indices": [c["source_index"] for c in canonical_pool_a],
                "alpha_prefilter_rank_source_indices": [c["source_index"] for c in ranked_a[:max_k]],
                "set_changed": set_changed,
                "replaced_count": replaced_count,
                "reorder_only": reorder_only,
                "cross_cutoff_score_tie_detected": bool(cross_cutoff_ties),
                "cross_cutoff_score_ties": cross_cutoff_ties,
            }
            round_entry["comparisons"][key] = detail
            for sc in target_scopes:
                st = sc["gain_exponent_comparisons"][key]
                if reorder_only:
                    st["reorder_only_rounds_among_available"] += 1
                if trunc_applied:
                    st["applicable_truncated_rounds"] += 1
                    if set_changed:
                        st["set_changed_rounds"] += 1
                    st["total_replacements_among_truncated"] += replaced_count
                    if reorder_only:
                        st["reorder_only_rounds_among_truncated"] += 1
                    if cross_cutoff_ties:
                        st["cross_cutoff_tie_rounds"] += 1
                    st["per_round_details"].append(detail)
        rounds.append(round_entry)

    _finalize_scope_bucket(scope_all)
    _finalize_scope_bucket(scope_pub)
    nav_dispatched_ids = _extract_nav_dispatched_decision_ids(episode_dir)
    unique_cges = sorted({round(v, 12) for v in seen_cges})
    if len(unique_cges) > 1:
        episode_param_errors.append(
            f"MIXED_CANDIDATE_GAIN_EXPONENT_ACROSS_EPISODE:{unique_cges}"
        )

    rb, rq = param_ctx["readback"], param_ctx["request"]
    if param_ctx["fatal_errors"] or param_round_rejections:
        pv_status = "CONFLICT_OR_INVALID_PARAMETER_EVIDENCE"
    elif rb["present"] and rq["present"] and seen_formats == {"V6_7_PREFILTER"} and rb["candidate_entry_present"] \
            and rq["field_present"]:
        pv_status = "FORMAL_PARAMETER_EVIDENCE_CROSS_VERIFIED"
    elif rb["present"] or rq["present"]:
        if seen_formats == {"V6_5_LEGACY"} and not rb.get("candidate_entry_present") and not rq.get("field_present"):
            pv_status = "HISTORICAL_V6_5_NO_CANDIDATE_GAIN_FIELD"
        else:
            pv_status = "PARTIAL_PARAMETER_EVIDENCE_NOT_A_COMPLETE_LIVE_CHECK"
    elif explicit_expected is not None:
        pv_status = "EXPLICIT_EXPECTATION_ONLY_NO_GATE_FILES"
    else:
        pv_status = "ISOLATED_EXPORT_NO_GATE_FILES_CANDIDATE_LAYER_ONLY"
    parameter_verification = {
        "status": pv_status,
        "live_parameter_check_completed": pv_status == "FORMAL_PARAMETER_EVIDENCE_CROSS_VERIFIED",
        "source_values": param_ctx["source_values"],
        "readback_present": rb["present"],
        "request_present": rq["present"],
        "consensus_value": param_ctx["consensus_value"],
        "rounds_rejected_for_parameter_evidence": param_round_rejections,
        "fatal_errors": param_ctx["fatal_errors"],
    }

    return {
        "schema": "tag_ch2_pre_truncation_gain_exponent_analysis_v2",
        "parameter_verification": parameter_verification,
        "episode_directory": str(episode_dir),
        "data_provenance": data_provenance,
        "episode_candidate_gain_exponent": unique_cges[0] if len(unique_cges) == 1 else None,
        "recorded_candidate_gain_exponents_seen": unique_cges,
        "episode_format_versions_seen": sorted(seen_formats),
        "expected_candidate_gain_exponent": expected_candidate_gain_exponent,
        "episode_parameter_consistency_errors": episode_param_errors,
        "scope_note": (
            "Independently recomputes N, M, counts, distances, and truncation_applied from "
            "valid_candidates/rejected_candidates; cross-checks audit vs trace when both exist; "
            "isolates inconsistent records out of statistics; and reports dual scopes "
            "(all_nonempty_snapshot_batches vs successful_published_decisions) separately from "
            "actual navigation dispatches. Never substitutes unqueried candidates into recorded "
            "planner matrices and never infers N > 4 from M = 4."
        ),
        "total_decision_files": len(round_files),
        "available_pre_truncation_rounds": scope_all["available_rounds"],
        "truncated_rounds_n_gt_limit": scope_all["truncated_rounds_n_gt_limit"],
        "truncation_rate": scope_all["truncation_rate"],
        "confirmed_published_decision_ids": scope_pub["included_decision_ids"],
        "actual_nav_dispatched_decision_ids": nav_dispatched_ids,
        "snapshot_missing_rounds": snapshot_missing_rounds,
        "empty_pool_rounds": empty_pool_rounds,
        "invalid_or_inconsistent_round_count": len(invalid_or_inconsistent_rounds),
        "invalid_or_inconsistent_rounds": invalid_or_inconsistent_rounds,
        "missing_pre_truncation_record_count": len(missing_record_rounds),
        "missing_pre_truncation_records": missing_record_rounds,
        "scopes": {
            "all_nonempty_snapshot_batches": scope_all,
            "successful_published_decisions": scope_pub,
        },
        "gain_exponent_comparisons": scope_all["gain_exponent_comparisons"],
        "rounds": rounds,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--episode-dir", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--provenance", default="OFFLINE_UNSPECIFIED")
    parser.add_argument("--expected-candidate-gain-exponent", type=float, default=None)
    args = parser.parse_args()
    result = analyze_episode_directory(
        args.episode_dir.resolve(),
        data_provenance=args.provenance,
        expected_candidate_gain_exponent=args.expected_candidate_gain_exponent,
    )
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
