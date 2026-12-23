#!/usr/bin/env python3
"""Unit tests for offline pre-truncation gain-exponent analysis (V6.5 R1)."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/e2"))

from analyze_pre_truncation_gain_exponent import analyze_episode_directory

REAL_86402_EPISODE = Path(
    "/home/robot/TAG_CH2_V6_4_DELIVERY_AND_S0_PILOT_20261217/pilot_86402/episode"
)
REAL_NODE_EXPORT = Path(
    "/home/robot/TAG_CH2_V6_5_RETURN_AND_PRETRUNCATION_20261217/part_b/real_node_export"
)


def _make_pre_trunc_record(
    decision_id: int,
    batch_id: int,
    cands: list[tuple[int, float, int]],
    *,
    limit: int = 4,
    published_full_status: int = 1,
    matrix_status: str = "ROLLING_PLANNER_MATRIX",
    publish_stage_rejected: bool = False,
    core_selected: bool = True,
    unknown_edges: int = 0,
    resolved_rel_override: int | None = None,
) -> dict:
    valid = []
    for idx, (sidx, dist, size) in enumerate(sorted(cands, key=lambda x: (x[1], x[0]))):
        admitted = idx < limit
        valid.append({
            "source_index": sidx,
            "pre_suppression_source_index": sidx,
            "source_id": None,
            "pre_sort_position": idx,
            "sorted_rank": idx + 1,
            "frontier_size": size,
            "centroid": {"x": dist, "x_status": "FINITE", "y": 0.0, "y_status": "FINITE"},
            "center_point": {"x": dist, "x_status": "FINITE", "y": 0.0, "y_status": "FINITE"},
            "goal_point": {"present": True, "x": dist, "x_status": "FINITE", "y": 0.0, "y_status": "FINITE"},
            "representative_position": {"x": dist, "x_status": "FINITE", "y": 0.0, "y_status": "FINITE"},
            "representative_position_source": "GOAL_POINT",
            "euclidean_distance_m": dist,
            "euclidean_distance_m_status": "FINITE",
            "sorting_cost": dist,
            "sorting_cost_status": "FINITE",
            "admitted_to_pool": admitted,
            "pooled_candidate_id": (idx + 1) if admitted else None,
            "exclusion_reason": "NONE" if admitted else "TRUNCATED_BY_MAX_CANDIDATES",
        })
    n = len(valid)
    m = min(n, limit)
    exp_rel = m * m
    res_rel = exp_rel if resolved_rel_override is None else resolved_rel_override
    return {
        "decision_id": decision_id,
        "status": 1 if published_full_status == 1 else 3,
        "core_selected": core_selected,
        "full_plancost_status": published_full_status,
        "published_full_plancost_status": published_full_status,
        "publish_stage_rejected": publish_stage_rejected,
        "matrix_query_status": matrix_status,
        "expected_relation_count": exp_rel,
        "resolved_relation_count": res_rel,
        "partial_matrix_unknown_edge_count": unknown_edges,
        "candidate_pool_pre_truncation": {
            "schema": "tag_ch2_candidate_pool_pre_truncation_v1",
            "coverage_scope": "ALGORITHM_PRE_TRUNCATION_AFTER_EXPLORER_SUPPRESSION",
            "snapshot_status": "AVAILABLE" if m > 0 else "EMPTY_POOL",
            "decision_id": decision_id,
            "batch_id": batch_id,
            "robot_position": {"x": 0.0, "x_status": "FINITE", "y": 0.0, "y_status": "FINITE"},
            "active_sorting_parameters": {"distance_weight": 1.0, "gain_exponent": 0.0, "sensor_range_m": 0.0},
            "received_count": n,
            "rejected_count": 0,
            "valid_count_before_truncation_n": n,
            "max_candidates_limit": limit,
            "pooled_count_m": m,
            "truncated_count": max(0, n - m),
            "truncation_applied": n > m,
            "valid_candidates": valid,
            "rejected_candidates": [],
        },
    }


class PreTruncationGainExponentTests(unittest.TestCase):
    def test_truncation_replacements_and_reorder_only_and_zero_denom(self):
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            r1 = _make_pre_trunc_record(
                1, 10, [(0, 2.0, 5), (1, 3.0, 5), (2, 3.5, 5), (3, 4.0, 5), (4, 4.5, 200), (5, 9.0, 5)]
            )
            r2 = _make_pre_trunc_record(
                2, 11, [(0, 2.0, 5), (1, 3.0, 50), (2, 4.0, 5), (3, 5.0, 5)],
                matrix_status="FULL_MATRIX_RESOLVED",
            )
            (ep / "decision_1.json").write_text(json.dumps(r1))
            (ep / "decision_1_traces.json").write_text(json.dumps(r1))
            (ep / "decision_2.json").write_text(json.dumps(r2))
            (ep / "decision_2_traces.json").write_text(json.dumps(r2))
            (ep / "decision_3_traces.json").write_text(json.dumps({
                "decision_id": 3,
                "candidate_pool_pre_truncation": {
                    "schema": "tag_ch2_candidate_pool_pre_truncation_v1",
                    "decision_id": 3,
                    "snapshot_status": "SNAPSHOT_MISSING",
                },
            }))

            res = analyze_episode_directory(ep, data_provenance="SYNTHETIC_UNIT_TEST")
            self.assertEqual(res["available_pre_truncation_rounds"], 2)
            self.assertEqual(res["truncated_rounds_n_gt_limit"], 1)
            self.assertAlmostEqual(res["truncation_rate"], 0.5)
            self.assertEqual(res["snapshot_missing_rounds"], [3])
            self.assertEqual(res["invalid_or_inconsistent_round_count"], 0)

            c05 = res["scopes"]["successful_published_decisions"]["gain_exponent_comparisons"]["alpha_0.5_vs_alpha_0"]
            self.assertEqual(c05["applicable_truncated_rounds"], 1)
            self.assertEqual(c05["set_changed_rounds"], 1)
            self.assertAlmostEqual(c05["set_change_rate_among_truncated"], 1.0)
            self.assertEqual(c05["total_replacements_among_truncated"], 1)
            self.assertEqual(c05["reorder_only_rounds_among_available"], 1)

        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            (ep / "decision_1_traces.json").write_text(json.dumps(_make_pre_trunc_record(
                1, 1, [(0, 2.0, 10), (1, 3.0, 20)]
            )))
            res = analyze_episode_directory(ep, data_provenance="SYNTHETIC_ZERO_TRUNC")
            self.assertEqual(res["truncated_rounds_n_gt_limit"], 0)
            self.assertEqual(res["truncation_rate"], 0.0)
            self.assertEqual(
                res["scopes"]["all_nonempty_snapshot_batches"]["gain_exponent_comparisons"]["alpha_0.5_vs_alpha_0"]["set_change_rate_among_truncated"],
                "NO_APPLICABLE_SAMPLES",
            )

    def test_single_mutation_inconsistency_counterexamples_are_isolated(self):
        # 1) Mutated truncation_applied=False when N=6 > limit=4
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            rec = _make_pre_trunc_record(
                1, 1, [(0, 2.0, 5), (1, 3.0, 5), (2, 3.5, 5), (3, 4.0, 5), (4, 4.5, 5), (5, 5.0, 5)]
            )
            rec["candidate_pool_pre_truncation"]["truncation_applied"] = False
            (ep / "decision_1_traces.json").write_text(json.dumps(rec))
            res = analyze_episode_directory(ep, data_provenance="NEG_MUTATED_FLAG")
            self.assertEqual(res["available_pre_truncation_rounds"], 0)
            self.assertEqual(res["invalid_or_inconsistent_round_count"], 1)
            self.assertTrue(any("SUMMARY_TRUNCATION_APPLIED_MISMATCH" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 2) Mutated pooled_count_m / valid_count_before_truncation_n
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            rec = _make_pre_trunc_record(1, 1, [(0, 2.0, 5), (1, 3.0, 5)])
            rec["candidate_pool_pre_truncation"]["valid_count_before_truncation_n"] = 99
            (ep / "decision_1_traces.json").write_text(json.dumps(rec))
            res = analyze_episode_directory(ep, data_provenance="NEG_MUTATED_N")
            self.assertEqual(res["available_pre_truncation_rounds"], 0)
            self.assertEqual(res["invalid_or_inconsistent_round_count"], 1)
            self.assertTrue(any("SUMMARY_VALID_N_MISMATCH" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 3) Duplicate candidate identity
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            rec = _make_pre_trunc_record(1, 1, [(0, 2.0, 5), (1, 3.0, 5)])
            rec["candidate_pool_pre_truncation"]["valid_candidates"][1]["source_index"] = 0
            rec["candidate_pool_pre_truncation"]["valid_candidates"][1]["pre_suppression_source_index"] = 0
            (ep / "decision_1_traces.json").write_text(json.dumps(rec))
            res = analyze_episode_directory(ep, data_provenance="NEG_DUP_ID")
            self.assertEqual(res["available_pre_truncation_rounds"], 0)
            self.assertTrue(any("DUPLICATE_CANDIDATE_IDENTITY" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 4) Dual-file audit vs trace mismatch -> NEVER silently overwrite!
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            rec_a = _make_pre_trunc_record(1, 1, [(0, 2.0, 5), (1, 3.0, 5), (2, 3.5, 5), (3, 4.0, 5), (4, 4.5, 5)])
            rec_t = json.loads(json.dumps(rec_a))
            rec_t["candidate_pool_pre_truncation"]["batch_id"] = 999
            (ep / "decision_1.json").write_text(json.dumps(rec_a))
            (ep / "decision_1_traces.json").write_text(json.dumps(rec_t))
            res = analyze_episode_directory(ep, data_provenance="NEG_DUAL_MISMATCH")
            self.assertEqual(res["available_pre_truncation_rounds"], 0)
            self.assertEqual(res["invalid_or_inconsistent_round_count"], 1)
            self.assertIn("AUDIT_TRACE_MISMATCH", res["invalid_or_inconsistent_rounds"][0]["reasons"])

    def test_cross_cutoff_score_tie_under_new_alpha_is_deterministic_and_flagged(self):
        # At alpha=1.0:
        # cand 0: 1.0/1 = 1.0; cand 1: 2.0/2 = 1.0; cand 2: 3.0/3 = 1.0;
        # cand 3: 4.0/4 = 1.0; cand 4: 8.0/8 = 1.0 -> exact score tie across cutoff 4!
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            rec = _make_pre_trunc_record(
                1, 1, [(0, 1.0, 1), (1, 2.0, 2), (2, 3.0, 3), (3, 4.0, 4), (4, 8.0, 8)]
            )
            (ep / "decision_1_traces.json").write_text(json.dumps(rec))
            res = analyze_episode_directory(ep, data_provenance="SYNTHETIC_CROSS_CUTOFF_TIE")
            st10 = res["scopes"]["all_nonempty_snapshot_batches"]["gain_exponent_comparisons"]["alpha_1_vs_alpha_0"]
            self.assertEqual(st10["cross_cutoff_tie_rounds"], 1)
            det = st10["per_round_details"][0]
            self.assertTrue(det["cross_cutoff_score_tie_detected"])
            self.assertEqual(det["alpha_pool_source_indices"], [0, 1, 2, 3])

    @unittest.skipUnless(REAL_NODE_EXPORT.is_dir(), "Part B real_node_export not present")
    def test_dual_scope_excludes_d6_rebuild_and_catches_d1_flag_mutation(self):
        # Clean copy of real_node_export: D6 (MAP_REBUILD_REQUIRED / NOT_STARTED) included in Scope 1, excluded from Scope 2!
        res = analyze_episode_directory(REAL_NODE_EXPORT, data_provenance="SIMULATED_REAL_NODE_EXPORT")
        self.assertEqual(res["invalid_or_inconsistent_round_count"], 0)
        sc_all = res["scopes"]["all_nonempty_snapshot_batches"]
        sc_pub = res["scopes"]["successful_published_decisions"]
        self.assertEqual(sc_all["available_rounds"], 5)
        self.assertEqual(sc_all["truncated_rounds_n_gt_limit"], 3)
        self.assertIn(6, sc_all["included_decision_ids"])
        self.assertEqual(sc_pub["available_rounds"], 4)
        self.assertEqual(sc_pub["truncated_rounds_n_gt_limit"], 2)
        self.assertNotIn(6, sc_pub["included_decision_ids"])
        self.assertTrue(any(e["decision_id"] == 6 and "NOT_STARTED" in e["reason"] for e in sc_pub["excluded_rounds"]))

        # Mutate ONLY D1 truncation_applied=False in temp copy -> isolated, NOT reported as 0%!
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            d1 = json.loads((REAL_NODE_EXPORT / "decision_1_traces.json").read_text())
            d1["candidate_pool_pre_truncation"]["truncation_applied"] = False
            (ep / "decision_1_traces.json").write_text(json.dumps(d1))
            r_mut = analyze_episode_directory(ep, data_provenance="MUTATED_D1_SINGLE_TRACE")
            self.assertEqual(r_mut["available_pre_truncation_rounds"], 0)
            self.assertEqual(r_mut["truncation_rate"], "NO_APPLICABLE_SAMPLES")
            self.assertEqual(r_mut["invalid_or_inconsistent_round_count"], 1)

        # Dual-file D1 where audit has true and trace has false -> isolated as AUDIT_TRACE_MISMATCH
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            shutil.copy2(REAL_NODE_EXPORT / "decision_1.json", ep / "decision_1.json")
            d1 = json.loads((REAL_NODE_EXPORT / "decision_1_traces.json").read_text())
            d1["candidate_pool_pre_truncation"]["truncation_applied"] = False
            (ep / "decision_1_traces.json").write_text(json.dumps(d1))
            r_dual = analyze_episode_directory(ep, data_provenance="MUTATED_D1_DUAL_FILE")
            self.assertEqual(r_dual["available_pre_truncation_rounds"], 0)
            self.assertEqual(r_dual["invalid_or_inconsistent_round_count"], 1)
            self.assertIn("AUDIT_TRACE_MISMATCH", r_dual["invalid_or_inconsistent_rounds"][0]["reasons"])

    def test_successful_published_decision_strict_gates_and_counterexamples(self):
        cands5 = [(0, 2.0, 5), (1, 3.0, 5), (2, 3.5, 5), (3, 4.0, 5), (4, 4.5, 200)]

        def check_case(name, audit_rec, trace_rec, expect_in_all, expect_in_pub, reason_substr=None):
            with tempfile.TemporaryDirectory() as tmp:
                ep = Path(tmp)
                if audit_rec is not None:
                    (ep / "decision_1.json").write_text(json.dumps(audit_rec))
                if trace_rec is not None:
                    (ep / "decision_1_traces.json").write_text(json.dumps(trace_rec))
                res = analyze_episode_directory(ep, data_provenance=name)
                sc_all = res["scopes"]["all_nonempty_snapshot_batches"]
                sc_pub = res["scopes"]["successful_published_decisions"]
                self.assertEqual(1 in sc_all["included_decision_ids"], expect_in_all, name)
                self.assertEqual(1 in sc_pub["included_decision_ids"], expect_in_pub, name)
                if reason_substr is not None:
                    self.assertTrue(any(reason_substr in e["reason"] for e in sc_pub["excluded_rounds"]), f"{name}: {sc_pub['excluded_rounds']}")

        # 1) Valid FULL_MATRIX_RESOLVED & ROLLING_PLANNER_MATRIX -> included in BOTH scopes
        ok_full = _make_pre_trunc_record(1, 1, cands5, matrix_status="FULL_MATRIX_RESOLVED")
        check_case("ok_full", ok_full, ok_full, True, True)
        ok_roll = _make_pre_trunc_record(1, 1, cands5, matrix_status="ROLLING_PLANNER_MATRIX")
        check_case("ok_roll", ok_roll, ok_roll, True, True)

        # 2) PARTIAL_MATRIX -> included in all_nonempty, EXCLUDED from successful_published
        pm = _make_pre_trunc_record(1, 1, cands5, matrix_status="PARTIAL_MATRIX")
        check_case("partial_matrix", ok_roll, pm, True, False, "EXCLUDED_MATRIX_STATUS_NOT_COMPLETE:PARTIAL_MATRIX")

        # 3) Unknown matrix_query_status -> EXCLUDED from successful_published
        unk = _make_pre_trunc_record(1, 1, cands5, matrix_status="UNKNOWN_STATUS_XYZ")
        check_case("unknown_status", ok_roll, unk, True, False, "EXCLUDED_MATRIX_STATUS_NOT_COMPLETE:UNKNOWN_STATUS_XYZ")

        # 4) Incomplete relation count or unknown edges > 0 -> EXCLUDED
        inc_rel = _make_pre_trunc_record(1, 1, cands5, resolved_rel_override=15)
        check_case("incomplete_rel", ok_roll, inc_rel, True, False, "EXCLUDED_RESOLVED_RELATION_COUNT_INCOMPLETE")
        unk_edge = _make_pre_trunc_record(1, 1, cands5, unknown_edges=1)
        check_case("unknown_edges", ok_roll, unk_edge, True, False, "EXCLUDED_UNKNOWN_MATRIX_EDGES")

        # 5) Publish-stage rejected -> EXCLUDED
        rej = _make_pre_trunc_record(1, 1, cands5, publish_stage_rejected=True)
        check_case("publish_rejected", rej, rej, True, False, "EXCLUDED_PUBLISH_STAGE_REJECTED")

        # 6) Single-file only (trace without audit, OR audit without trace) -> included in all_nonempty, EXCLUDED from successful_published!
        check_case("trace_only", None, ok_roll, True, False, "EXCLUDED_MISSING_AUDIT_FILE")
        check_case("audit_only", ok_roll, None, True, False, "EXCLUDED_MISSING_TRACE_FILE")

        # 7) Audit vs trace status conflict -> EXCLUDED
        bad_audit = _make_pre_trunc_record(1, 1, cands5, published_full_status=3)
        check_case("audit_trace_status_conflict", bad_audit, ok_roll, True, False, "EXCLUDED_AUDIT_TRACE_PUBLISHED_STATUS_CONFLICT")

    @unittest.skipUnless(REAL_86402_EPISODE.is_dir(), "Historical Run 86402 not present")
    def test_historical_86402_reports_missing_and_never_infers_n_gt_4(self):
        res = analyze_episode_directory(REAL_86402_EPISODE, data_provenance="HISTORICAL_RUN_86402_READ_ONLY")
        self.assertEqual(res["total_decision_files"], 14)
        self.assertEqual(res["available_pre_truncation_rounds"], 0)
        self.assertEqual(res["missing_pre_truncation_record_count"], 14)
        self.assertEqual(res["truncation_rate"], "NO_APPLICABLE_SAMPLES")
        self.assertEqual(res["scopes"]["successful_published_decisions"]["truncation_rate"], "NO_APPLICABLE_SAMPLES")


if __name__ == "__main__":
    unittest.main()
