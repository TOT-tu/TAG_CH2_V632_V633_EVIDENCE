#!/usr/bin/env python3
"""V6.7 R1 acceptance tests for formal parameter chain, gates, and analyzer mutations."""
from __future__ import annotations

import copy
import json
import math
import os
import pathlib
import stat
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPLORER = pathlib.Path("/home/robot/frontier_exploration_ros2")
WORLD = pathlib.Path("/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/bookstore/bookstore.world")

from scripts.e1.prestart_parameter_gate import compare_parameters, expected_parameters
from scripts.e2.analyze_pre_truncation_gain_exponent import analyze_episode_directory
from scripts.e2.validate_ch2_formal_bookstore import git_head, validate


def _make_v67_round(did: int = 1, alpha: float = 0.5) -> tuple[dict, dict]:
    # Robot at (1, 1); 6 candidates matching C++ production test batch1
    # src0(3,1,sz=4)->d=2,S=1.0; src1(3.5,1,sz=4)->d=2.5,S=1.25; src2(4,1,sz=4)->d=3,S=1.5
    # src3(4.5,1,sz=16)->d=3.5,S=0.875; src4(5,1,sz=64)->d=4,S=0.5; src5(6,1,sz=100)->d=5,S=0.5
    raw_cands = [
        (0, 3.0, 1.0, 4),
        (1, 3.5, 1.0, 4),
        (2, 4.0, 1.0, 4),
        (3, 4.5, 1.0, 16),
        (4, 5.0, 1.0, 64),
        (5, 6.0, 1.0, 100),
    ]
    scored = []
    for idx, (src, x, y, sz) in enumerate(raw_cands):
        d = math.hypot(x - 1.0, y - 1.0)
        sc = d if alpha == 0.0 else d / (sz ** alpha)
        scored.append((sc, idx, src, x, y, sz, d))
    pf_order = sorted(scored, key=lambda t: (t[0], t[1]))
    pf_rank = {t[2]: r + 1 for r, t in enumerate(pf_order)}
    admitted = {t[2] for t in pf_order[:4]}
    vc = []
    pid = 0
    for idx, (sc, _, src, x, y, sz, d) in enumerate(scored):
        is_in = src in admitted
        if is_in:
            pid += 1
        vc.append({
            "source_index": src,
            "pre_suppression_source_index": src,
            "source_id": None,
            "pre_sort_position": idx,
            "sorted_rank": idx + 1,
            "prefilter_rank": pf_rank[src],
            "frontier_size": sz,
            "centroid": {"x": x, "y": y, "x_status": "FINITE", "y_status": "FINITE"},
            "center_point": {"x": x, "y": y, "x_status": "FINITE", "y_status": "FINITE"},
            "goal_point": {"present": True, "x": x, "y": y, "x_status": "FINITE", "y_status": "FINITE"},
            "representative_position": {"x": x, "y": y, "x_status": "FINITE", "y_status": "FINITE"},
            "representative_position_source": "GOAL_POINT",
            "euclidean_distance_m": d,
            "euclidean_distance_m_status": "FINITE",
            "sorting_cost": d,
            "sorting_cost_status": "FINITE",
            "prefilter_score": sc,
            "prefilter_score_status": "FINITE",
            "admitted_to_pool": is_in,
            "pooled_candidate_id": pid if is_in else None,
            "exclusion_reason": "NONE" if is_in else "TRUNCATED_BY_MAX_CANDIDATES",
        })
    pre = {
        "schema": "tag_ch2_candidate_pool_pre_truncation_v1",
        "decision_id": did,
        "batch_id": did,
        "snapshot_status": "AVAILABLE",
        "index_bases": {
            "source_index_base": 0,
            "pre_sort_position_base": 0,
            "sorted_rank_base": 1,
            "prefilter_rank_base": 1,
            "pooled_candidate_id_base": 1,
        },
        "robot_position": {"x": 1.0, "y": 1.0, "x_status": "FINITE", "y_status": "FINITE"},
        "received_count": 6,
        "rejected_count": 0,
        "valid_count_before_truncation_n": 6,
        "max_candidates_limit": 4,
        "pooled_count_m": 4,
        "truncated_count": 2,
        "truncation_applied": True,
        "active_sorting_parameters": {
            "distance_weight": 1.0,
            "gain_exponent": 0.0,
            "sensor_range_m": 0.0,
            "candidate_gain_exponent": alpha,
        },
        "valid_candidates": vc,
        "rejected_candidates": [],
    }
    audit = {
        "decision_id": did,
        "batch_id": did,
        "core_selected": True,
        "publish_stage_rejected": False,
        "published_full_plancost_status": 1,
        "status": 1,
        "full_plancost_status": 1,
        "candidate_pool_pre_truncation": copy.deepcopy(pre),
    }
    trace = {
        "decision_id": did,
        "core_selected": True,
        "publish_stage_rejected": False,
        "published_full_plancost_status": 1,
        "matrix_query_status": "FULL_MATRIX_RESOLVED",
        "expected_relation_count": 16,
        "resolved_relation_count": 16,
        "partial_matrix_unknown_edge_count": 0,
        "candidate_pool_pre_truncation": copy.deepcopy(pre),
    }
    return audit, trace


class V67R1AnalyzerMutationTests(unittest.TestCase):
    def _run_on_pair(self, audit, trace, expected_cge=None):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = pathlib.Path(tmp)
            (tdir / "decision_1.json").write_text(json.dumps(audit))
            (tdir / "decision_1_traces.json").write_text(json.dumps(trace))
            return analyze_episode_directory(tdir, expected_candidate_gain_exponent=expected_cge)

    def test_valid_v67_05_passes(self):
        a, t = _make_v67_round(1, 0.5)
        res = self._run_on_pair(a, t, expected_cge=0.5)
        self.assertEqual(res["invalid_or_inconsistent_round_count"], 0)
        self.assertEqual(res["episode_candidate_gain_exponent"], 0.5)
        self.assertEqual(res["rounds"][0]["recorded_actual_pool_source_indices"], [0, 3, 4, 5])

    def test_mutations_rejected_with_expected_reasons(self):
        # 1. Bad parameter (negative)
        a, t = _make_v67_round(1, 0.5)
        for p in (a, t):
            p["candidate_pool_pre_truncation"]["active_sorting_parameters"]["candidate_gain_exponent"] = -0.2
        res = self._run_on_pair(a, t)
        self.assertEqual(res["invalid_or_inconsistent_round_count"], 1)
        self.assertTrue(any("INVALID_CANDIDATE_GAIN_EXPONENT" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 2. Mutated prefilter_score
        a, t = _make_v67_round(1, 0.5)
        for p in (a, t):
            p["candidate_pool_pre_truncation"]["valid_candidates"][0]["prefilter_score"] = 9.99
        res = self._run_on_pair(a, t)
        self.assertTrue(any("PREFILTER_SCORE_MISMATCH" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 3. Mutated prefilter_rank
        a, t = _make_v67_round(1, 0.5)
        for p in (a, t):
            p["candidate_pool_pre_truncation"]["valid_candidates"][0]["prefilter_rank"] = 1
        res = self._run_on_pair(a, t)
        self.assertTrue(any("PREFILTER_RANK_MISMATCH" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 4. Mutated admitted_to_pool
        a, t = _make_v67_round(1, 0.5)
        for p in (a, t):
            p["candidate_pool_pre_truncation"]["valid_candidates"][1]["admitted_to_pool"] = True
        res = self._run_on_pair(a, t)
        self.assertTrue(any("ADMITTED_FLAG_MISMATCH" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 5. Mutated pooled_candidate_id
        a, t = _make_v67_round(1, 0.5)
        for p in (a, t):
            p["candidate_pool_pre_truncation"]["valid_candidates"][3]["pooled_candidate_id"] = 4
        res = self._run_on_pair(a, t)
        self.assertTrue(any("POOLED_CANDIDATE_ID_MISMATCH" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 6. Dual-file conflict (audit vs trace)
        a, t = _make_v67_round(1, 0.5)
        t["candidate_pool_pre_truncation"]["active_sorting_parameters"]["candidate_gain_exponent"] = 0.0
        res = self._run_on_pair(a, t)
        self.assertIn("AUDIT_TRACE_MISMATCH", res["invalid_or_inconsistent_rounds"][0]["reasons"])

        # 7. Partial V6.7 fields (missing prefilter_rank_base -> must NOT silently fall back to 0)
        a, t = _make_v67_round(1, 0.5)
        for p in (a, t):
            del p["candidate_pool_pre_truncation"]["index_bases"]["prefilter_rank_base"]
        res = self._run_on_pair(a, t)
        self.assertTrue(any("PARTIAL_V6_7_PREFILTER_FIELDS" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 8. Expected episode config mismatch (expected 0.5, recorded 0.0)
        a, t = _make_v67_round(1, 0.0)
        res = self._run_on_pair(a, t, expected_cge=0.5)
        self.assertTrue(any("EPISODE_CANDIDATE_GAIN_EXPONENT_CONFIG_MISMATCH" in r for r in res["invalid_or_inconsistent_rounds"][0]["reasons"]))

        # 9. Mixed candidate_gain_exponent across rounds in same episode
        a1, t1 = _make_v67_round(1, 0.0)
        a2, t2 = _make_v67_round(2, 0.5)
        with tempfile.TemporaryDirectory() as tmp:
            tdir = pathlib.Path(tmp)
            (tdir / "decision_1.json").write_text(json.dumps(a1))
            (tdir / "decision_1_traces.json").write_text(json.dumps(t1))
            (tdir / "decision_2.json").write_text(json.dumps(a2))
            (tdir / "decision_2_traces.json").write_text(json.dumps(t2))
            res = analyze_episode_directory(tdir)
            self.assertTrue(any("MIXED_CANDIDATE_GAIN_EXPONENT_ACROSS_EPISODE" in e for e in res["episode_parameter_consistency_errors"]))


class V67R1FormalParameterChainTests(unittest.TestCase):
    def test_prestart_gate_0_and_05_and_rejections(self):
        cfg = ROOT / "scripts/e2/e2_pilot_configuration.json"
        yml = ROOT / "scripts/e2/config/tag_ch2_online_explorer_full_plancost_da_direction.yaml"
        for val in (0.0, 0.5):
            specs = expected_parameters(
                "FULL_PLANCOST_DA_DIRECTION_V1", yml, cfg, "a" * 40, "R", "/tmp/R",
                candidate_gain_exponent=val,
            )
            algo = specs["/tag_ch2_online_decision_node"]
            actual = {s.name: (s.ros_type, s.value) for s in algo}
            self.assertEqual(actual["candidate_gain_exponent"], ("double", val))
            self.assertEqual(actual["gain_exponent"], ("double", 0.0))
            self.assertTrue(all(r["status"] == "PASS" for r in compare_parameters(algo, actual)))

            # Readback wrong value (0.0 when 0.5 expected) -> FAIL
            if val == 0.5:
                bad = dict(actual)
                bad["candidate_gain_exponent"] = ("double", 0.0)
                self.assertTrue(any(r["name"] == "candidate_gain_exponent" and r["status"] != "PASS" for r in compare_parameters(algo, bad)))
                # Wrong type -> FAIL
                bad["candidate_gain_exponent"] = ("string", "0.5")
                self.assertTrue(any(r["name"] == "candidate_gain_exponent" and r["status"] != "PASS" for r in compare_parameters(algo, bad)))
                # Missing -> FAIL
                del bad["candidate_gain_exponent"]
                self.assertTrue(any(r["name"] == "candidate_gain_exponent" and r["status"] != "PASS" for r in compare_parameters(algo, bad)))
                # Unified gain_exponent mutated -> FAIL
                bad2 = dict(actual)
                bad2["gain_exponent"] = ("double", 0.5)
                self.assertTrue(any(r["name"] == "gain_exponent" and r["status"] != "PASS" for r in compare_parameters(algo, bad2)))

        # Non-target strategy with non-zero candidate_gain_exponent -> REJECT
        with self.assertRaisesRegex(ValueError, "CANDIDATE_GAIN_EXPONENT_FULL_PLANCOST_ONLY"):
            expected_parameters(
                "TWO_STAGE_OURS_ONLINE",
                ROOT / "scripts/e2/config/tag_ch2_online_explorer_ours.yaml",
                cfg, "a" * 40, "R", "/tmp/R", candidate_gain_exponent=0.5,
            )
        # Invalid values -> REJECT
        for bad_v in (-0.1, float("nan"), float("inf"), 5.0):
            with self.assertRaisesRegex(ValueError, "CANDIDATE_GAIN_EXPONENT_INVALID"):
                expected_parameters("FULL_PLANCOST_DA_DIRECTION_V1", yml, cfg, "a" * 40, "R", "/tmp/R", candidate_gain_exponent=bad_v)

    def test_validate_ch2_formal_bookstore_0_and_05(self):
        if not WORLD.is_file():
            self.skipTest("bookstore.world not present")
        algo_sha = git_head(ROOT)
        exp_sha = git_head(EXPLORER)
        r0 = validate(ROOT, EXPLORER, WORLD, "full_plancost", "FULL_PLANCOST_DA_DIRECTION_V1", algo_sha, exp_sha, "1", "S0", 0.0)
        r05 = validate(ROOT, EXPLORER, WORLD, "full_plancost", "FULL_PLANCOST_DA_DIRECTION_V1", algo_sha, exp_sha, "1", "S0", 0.5)
        self.assertEqual(r0["candidate_gain_exponent"], 0.0)
        self.assertEqual(r05["candidate_gain_exponent"], 0.5)
        with self.assertRaisesRegex(ValueError, "CANDIDATE_GAIN_EXPONENT_FULL_PLANCOST_ONLY"):
            validate(ROOT, EXPLORER, WORLD, "ours", "two_stage_ours", algo_sha, exp_sha, "1", "S0", 0.5)

    def test_run_e2_experiment_forwards_candidate_gain_exponent_with_stub_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = pathlib.Path(tmp)
            captured_args = tdir / "captured_args.txt"
            stub = tdir / "stub_e1.sh"
            stub.write_text(
                "#!/usr/bin/env bash\n"
                f"printf '%s\\n' \"$@\" > \"{captured_args}\"\n"
                "out=\"\"\n"
                "while (($#)); do if [[ \"$1\" == --output ]]; then out=\"$2\"; shift 2; else shift; fi; done\n"
                "printf '{\"preflight\":\"PASS\"}\\n' > \"$out/preflight_result.json\"\n"
                "printf '{\"runtime_started\":false}\\n' > \"$out/nav_stall_observer_request.json\"\n"
            )
            stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
            env = dict(os.environ)
            env["E2_CONTROLLED_TEST"] = "1"
            env["E2_RUNNER_OVERRIDE"] = str(stub)
            for val in ("0.0", "0.5"):
                out = tdir / f"ep_{val}"
                proc = subprocess.run(
                    [
                        "bash", str(ROOT / "scripts/e2/run_e2_experiment.sh"),
                        "--preflight",
                        "--algorithm-id", "FULL_PLANCOST_DA_DIRECTION_V1",
                        "--episode-id", f"TEST_CGE_{val}",
                        "--output", str(out),
                        "--configuration", str(ROOT / "scripts/e2/e2_pilot_configuration.json"),
                        "--source-revision", "a" * 40,
                        "--deployment-manifest", "/tmp/fake_manifest.json",
                        "--candidate-gain-exponent", val,
                    ],
                    cwd=str(ROOT), env=env, capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                argv = captured_args.read_text().splitlines()
                idx = argv.index("--candidate-gain-exponent")
                self.assertEqual(argv[idx + 1], val)
                req = json.loads((out / "episode_request.json").read_text())
                self.assertEqual(req["configuration"]["candidate_gain_exponent"], float(val))
                self.assertEqual(req["configuration"]["gain_exponent"], 0.0)

            # Reject non-zero on TWO_STAGE_OURS_ONLINE
            bad_proc = subprocess.run(
                [
                    "bash", str(ROOT / "scripts/e2/run_e2_experiment.sh"),
                    "--preflight",
                    "--algorithm-id", "TWO_STAGE_OURS_ONLINE",
                    "--episode-id", "TEST_BAD_CGE",
                    "--output", str(tdir / "ep_bad"),
                    "--configuration", str(ROOT / "scripts/e2/e2_pilot_configuration.json"),
                    "--source-revision", "a" * 40,
                    "--deployment-manifest", "/tmp/fake_manifest.json",
                    "--candidate-gain-exponent", "0.5",
                ],
                cwd=str(ROOT), env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(bad_proc.returncode, 0)
            self.assertIn("E2_CANDIDATE_GAIN_EXPONENT_FULL_PLANCOST_ONLY", bad_proc.stderr)


if __name__ == "__main__":
    unittest.main()
