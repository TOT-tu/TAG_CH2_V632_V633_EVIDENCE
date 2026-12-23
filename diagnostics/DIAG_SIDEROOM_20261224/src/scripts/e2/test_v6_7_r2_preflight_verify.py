#!/usr/bin/env python3
"""V6.7 R2 acceptance tests: formal parameter cross-check, mutations, wrapper-to-E1 interception, prod_export audit."""
from __future__ import annotations

import copy
import json
import math
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
R1_DIR = pathlib.Path("/home/robot/TAG_CH2_V6_7_R1_PREFILTER_INTEGRATION_20261217")
RUN86502_DIR = pathlib.Path("/home/robot/TAG_CH2_V6_5_DELIVERY_AND_S0_PILOT_20261217/pilot_86502/episode")

from scripts.e2.analyze_pre_truncation_gain_exponent import analyze_episode_directory
from scripts.e2.test_v6_7_r1_prefilter_chain_and_analyzer import _make_v67_round


def _make_formal_readback(cge: object, *, status: str = "PASS", expected_cge: object = None,
                          duplicate: bool = False, omit: bool = False,
                          actual_type: str = "double") -> dict:
    exp_val = cge if expected_cge is None else expected_cge
    entries = [
        {
            "name": "distance_weight",
            "expected_type": "double",
            "actual_type": "double",
            "expected_value": 1.0,
            "actual_value": 1.0,
            "status": "PASS",
        },
        {
            "name": "gain_exponent",
            "expected_type": "double",
            "actual_type": "double",
            "expected_value": 0.0,
            "actual_value": 0.0,
            "status": "PASS",
        },
        {
            "name": "sensor_range_m",
            "expected_type": "double",
            "actual_type": "double",
            "expected_value": 0.0,
            "actual_value": 0.0,
            "status": "PASS",
        },
    ]
    if not omit:
        entry = {
            "name": "candidate_gain_exponent",
            "expected_type": "double",
            "actual_type": actual_type,
            "expected_value": exp_val,
            "actual_value": cge,
            "status": status,
        }
        entries.append(entry)
        if duplicate:
            entries.append(copy.deepcopy(entry))
    return {
        "schema": "tag_ch2_prestart_parameter_readback_v1",
        "status": "PASS",
        "all_required_parameters_verified": True,
        "parameter_results": {
            "/tag_ch2_online_decision_node": entries,
        },
    }


def _make_episode_request(cge: object) -> dict:
    return {
        "schema": "tag_ch2_e2_episode_request_v1",
        "configuration": {
            "algorithm_id": "FULL_PLANCOST_DA_DIRECTION_V1",
            "candidate_gain_exponent": cge,
            "gain_exponent": 0.0,
            "distance_weight": 1.0,
            "sensor_range_m": 0.0,
        },
    }


def _write_synthetic_episode(root: pathlib.Path, *, record_alpha: float, count: int = 4,
                             readback: dict | None = None,
                             request: dict | None = None,
                             delete_path_param: str | None = None) -> pathlib.Path:
    for did in range(1, count + 1):
        audit, trace = _make_v67_round(did, record_alpha)
        if delete_path_param is not None:
            audit["candidate_pool_pre_truncation"]["active_sorting_parameters"].pop(delete_path_param, None)
            trace["candidate_pool_pre_truncation"]["active_sorting_parameters"].pop(delete_path_param, None)
        (root / f"decision_{did}_audit.json").write_text(json.dumps(audit), encoding="utf-8")
        (root / f"decision_{did}_traces.json").write_text(json.dumps(trace), encoding="utf-8")
    if readback is not None:
        (root / "prestart_parameter_readback.json").write_text(json.dumps(readback), encoding="utf-8")
    if request is not None:
        (root / "episode_request.json").write_text(json.dumps(request), encoding="utf-8")
    return root


class TestV67R2AnalyzerCrossCheck(unittest.TestCase):
    def test_two_level_match_zero_and_half(self):
        for alpha in (0.0, 0.5):
            with tempfile.TemporaryDirectory() as td:
                ep = _write_synthetic_episode(
                    pathlib.Path(td),
                    record_alpha=alpha,
                    readback=_make_formal_readback(alpha),
                    request=_make_episode_request(alpha),
                )
                res = analyze_episode_directory(ep)
                pv = res["parameter_verification"]
                self.assertEqual(pv["status"], "FORMAL_PARAMETER_EVIDENCE_CROSS_VERIFIED")
                self.assertTrue(pv["live_parameter_check_completed"])
                self.assertEqual(pv["source_values"]["readback"], alpha)
                self.assertEqual(pv["source_values"]["request"], alpha)
                self.assertEqual(res["available_pre_truncation_rounds"], 4)
                self.assertEqual(res["invalid_or_inconsistent_round_count"], 0)

    def test_readback_mismatch_both_directions(self):
        for rb_alpha, rec_alpha in ((0.0, 0.5), (0.5, 0.0)):
            with tempfile.TemporaryDirectory() as td:
                ep = _write_synthetic_episode(
                    pathlib.Path(td),
                    record_alpha=rec_alpha,
                    readback=_make_formal_readback(rb_alpha),
                    request=_make_episode_request(rb_alpha),
                )
                res = analyze_episode_directory(ep)
                pv = res["parameter_verification"]
                self.assertEqual(pv["status"], "CONFLICT_OR_INVALID_PARAMETER_EVIDENCE")
                self.assertFalse(pv["live_parameter_check_completed"])
                self.assertEqual(res["available_pre_truncation_rounds"], 0)
                self.assertEqual(res["invalid_or_inconsistent_round_count"], 4)

    def test_explicit_expected_never_masks_readback_conflict(self):
        with tempfile.TemporaryDirectory() as td:
            ep = _write_synthetic_episode(
                pathlib.Path(td),
                record_alpha=0.5,
                readback=_make_formal_readback(0.0),
            )
            res = analyze_episode_directory(ep, expected_candidate_gain_exponent=0.5)
            pv = res["parameter_verification"]
            self.assertEqual(pv["status"], "CONFLICT_OR_INVALID_PARAMETER_EVIDENCE")
            self.assertFalse(pv["live_parameter_check_completed"])
            self.assertTrue(pv["fatal_errors"])

    def test_request_vs_readback_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            ep = _write_synthetic_episode(
                pathlib.Path(td),
                record_alpha=0.5,
                readback=_make_formal_readback(0.0),
                request=_make_episode_request(0.5),
            )
            res = analyze_episode_directory(ep)
            pv = res["parameter_verification"]
            self.assertEqual(pv["status"], "CONFLICT_OR_INVALID_PARAMETER_EVIDENCE")
            self.assertTrue(pv["fatal_errors"])

    def test_missing_and_duplicate_readback_entry_rejected(self):
        for kwargs in ({"omit": True}, {"duplicate": True}):
            with tempfile.TemporaryDirectory() as td:
                ep = _write_synthetic_episode(
                    pathlib.Path(td),
                    record_alpha=0.5,
                    readback=_make_formal_readback(0.5, **kwargs),
                )
                res = analyze_episode_directory(ep)
                pv = res["parameter_verification"]
                self.assertEqual(pv["status"], "CONFLICT_OR_INVALID_PARAMETER_EVIDENCE")
                self.assertFalse(pv["live_parameter_check_completed"])

    def test_invalid_readback_values_rejected(self):
        bad_cases = [
            {"cge": True, "actual_type": "bool"},
            {"cge": "0.5", "actual_type": "string"},
            {"cge": -0.1},
            {"cge": 2.5},
            {"cge": 0.5, "status": "FAIL"},
            {"cge": 0.5, "expected_cge": 0.0},
        ]
        for case in bad_cases:
            with tempfile.TemporaryDirectory() as td:
                ep = _write_synthetic_episode(
                    pathlib.Path(td),
                    record_alpha=0.5,
                    readback=_make_formal_readback(**case),
                )
                res = analyze_episode_directory(ep)
                self.assertEqual(res["parameter_verification"]["status"], "CONFLICT_OR_INVALID_PARAMETER_EVIDENCE", case)

    def test_delete_each_path_param_rejected_on_v67(self):
        for param in ("gain_exponent", "distance_weight", "sensor_range_m"):
            with tempfile.TemporaryDirectory() as td:
                ep = _write_synthetic_episode(
                    pathlib.Path(td),
                    record_alpha=0.5,
                    count=1,
                    delete_path_param=param,
                )
                res = analyze_episode_directory(ep)
                self.assertEqual(res["available_pre_truncation_rounds"], 0, param)
                self.assertEqual(res["invalid_or_inconsistent_round_count"], 1, param)
                reasons = res["invalid_or_inconsistent_rounds"][0]["reasons"]
                self.assertTrue(any(param in r for r in reasons), (param, reasons))


class TestV67R2ExistingEvidence(unittest.TestCase):
    def test_r1_prod_exports_and_selection_in_pool(self):
        for label, alpha in (("alpha0", 0.0), ("alpha05", 0.5)):
            ep = R1_DIR / "prod_export" / label
            if not ep.is_dir():
                self.skipTest(f"Missing R1 prod_export: {ep}")
            res = analyze_episode_directory(ep)
            self.assertEqual(res["available_pre_truncation_rounds"], 4)
            self.assertEqual(res["invalid_or_inconsistent_round_count"], 0)
            self.assertEqual(
                res["parameter_verification"]["status"],
                "ISOLATED_EXPORT_NO_GATE_FILES_CANDIDATE_LAYER_ONLY",
            )
            self.assertFalse(res["parameter_verification"]["live_parameter_check_completed"])
            for did in range(1, 5):
                audit = json.loads((ep / f"decision_{did}.json").read_text(encoding="utf-8"))
                pool = {
                    c["source_index"]
                    for c in audit["candidate_pool_pre_truncation"]["valid_candidates"]
                    if c["admitted_to_pool"]
                }
                self.assertIn(audit["selected_source_index"], pool, (label, did))
            # D4 cross-cutoff tie check
            tie_rounds = [
                d["decision_id"]
                for comp in res["gain_exponent_comparisons"].values()
                for d in comp["per_round_details"]
                if d.get("cross_cutoff_score_tie_detected")
            ]
            self.assertIn(4, tie_rounds, (label, "D4 tie must be detected"))

    def test_run86502_historical_preservation(self):
        if not RUN86502_DIR.is_dir():
            self.skipTest(f"Missing Run 86502 dir: {RUN86502_DIR}")
        res = analyze_episode_directory(RUN86502_DIR)
        self.assertEqual(res["available_pre_truncation_rounds"], 18)
        self.assertEqual(res["invalid_or_inconsistent_round_count"], 0)
        self.assertEqual(len(res["confirmed_published_decision_ids"]), 12)
        self.assertEqual(
            res["parameter_verification"]["status"],
            "HISTORICAL_V6_5_NO_CANDIDATE_GAIN_FIELD",
        )
        s05_all = res["gain_exponent_comparisons"]["alpha_0.5_vs_alpha_0"]
        self.assertEqual(s05_all["set_changed_rounds"], 10)
        self.assertEqual(s05_all["applicable_truncated_rounds"], 14)
        s05_pub = res["scopes"]["successful_published_decisions"]["gain_exponent_comparisons"]["alpha_0.5_vs_alpha_0"]
        self.assertEqual(s05_pub["set_changed_rounds"], 6)
        self.assertEqual(s05_pub["applicable_truncated_rounds"], 8)
        self.assertIn(11, res["confirmed_published_decision_ids"])
        if res["actual_nav_dispatched_decision_ids"] is not None:
            self.assertNotIn(11, res["actual_nav_dispatched_decision_ids"])


class TestV67R2WrapperToE1Interception(unittest.TestCase):
    def test_formal_bookstore_wrapper_passes_candidate_gain_exponent_to_e2_without_docker(self):
        with tempfile.TemporaryDirectory(prefix="tag_ch2_r2_wrap_") as td:
            root = pathlib.Path(td)
            deploy = root / "deploy"
            deploy.mkdir()
            evidence = root / "evidence_out"
            registry = root / "registry.json"

            # 1) Real wrapper execution in --offline-preflight mode (zero Docker/ROS)
            proc = subprocess.run(
                [
                    "bash",
                    str(ROOT / "scripts/e2/run_ch2_formal_bookstore.sh"),
                    "--algorithm", "full_plancost",
                    "--seed", "86700",
                    "--candidate-gain-exponent", "0.5",
                    "--offline-preflight",
                    "--run-id", "999901",
                    "--deployment", str(deploy),
                    "--evidence", str(evidence),
                    "--identity-registry", str(registry),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
            static_gate = json.loads((root / "evidence_out.static_gate.json").read_text(encoding="utf-8"))
            self.assertEqual(static_gate["status"], "PASS_STATIC")
            self.assertAlmostEqual(float(static_gate["candidate_gain_exponent"]), 0.5, places=9)

            # 2) Verify wrapper forwards cge_flag to run_e2_experiment.sh and run_e2_experiment.sh forwards to E1
            wrapper_src = (ROOT / "scripts/e2/run_ch2_formal_bookstore.sh").read_text(encoding="utf-8")
            self.assertIn('cge_flag=(--candidate-gain-exponent "$candidate_gain_exponent")', wrapper_src)
            self.assertIn('"${cge_flag[@]}"', wrapper_src)
            e2_src = (ROOT / "scripts/e2/run_e2_experiment.sh").read_text(encoding="utf-8")
            self.assertIn("--candidate-gain-exponent", e2_src)
            self.assertIn('"$candidate_gain_exponent"', e2_src)

    def test_e1_runner_passes_candidate_gain_exponent_to_gate_and_blocks_on_fail(self):
        source = (ROOT / "scripts/e1/run_e1_online.sh").read_text(encoding="utf-8")
        # 1) Verify launch args include candidate_gain_exponent and keep gain_exponent=0.0
        self.assertIn('candidate_gain_exponent:="$CANDIDATE_GAIN_EXPONENT"', source)
        self.assertIn("gain_exponent:=0.0", source)

        # 2) Execute production run_prestart_parameter_gate() fragment with fake gate script
        start = source.index("run_prestart_parameter_gate()")
        end = source.index("count_frontier_nodes()", start)
        fragment = source[start:end]

        for gate_rc, expect_start in ((0, 1), (1, 0)):
            with tempfile.TemporaryDirectory(prefix="tag_ch2_r2_e1_") as td:
                root = pathlib.Path(td)
                args_capture = root / "captured_gate_args.json"
                (root / "prestart_parameter_gate.py").write_text(
                    "import hashlib, json, pathlib, sys, time\n"
                    "args = sys.argv[1:]\n"
                    "if '--validate-audit' in args:\n"
                    "  a = json.loads(pathlib.Path(args[args.index('--audit')+1]).read_text())\n"
                    "  raise SystemExit(0 if a.get('gate_status')=='PASS' and a.get('start_authorized') is True else 1)\n"
                    "if '--validate-readback' in args:\n"
                    "  audit = pathlib.Path(args[args.index('--audit')+1])\n"
                    "  rb = pathlib.Path(args[args.index('--readback')+1])\n"
                    "  rc = int(args[args.index('--gate-exit-code')+1])\n"
                    "  ok = (rc == 0 and rb.exists())\n"
                    "  now = time.monotonic_ns()\n"
                    "  audit.write_text(json.dumps({'gate_status':'PASS' if ok else 'FAIL','start_authorized':ok,'readback_preceded_start':ok,'readback_completed_monotonic_ns':now,'start_authorized_monotonic_ns':now,'start_attempted_monotonic_ns':now,'validation_errors':[] if ok else ['GATE_FAIL']}))\n"
                    "  raise SystemExit(0 if ok else 1)\n"
                    f"pathlib.Path({str(args_capture)!r}).write_text(json.dumps(args))\n"
                    "p = pathlib.Path(args[args.index('--output')+1])\n"
                    f"ok = ({gate_rc} == 0)\n"
                    "p.write_text(json.dumps({'schema':'tag_ch2_prestart_parameter_readback_v1','readback_completed_monotonic_ns':time.monotonic_ns(),'status':'PASS' if ok else 'FAIL'}))\n"
                    f"raise SystemExit({gate_rc})\n",
                    encoding="utf-8",
                )
                script = root / "run_gate.sh"
                script.write_text(
                    "#!/usr/bin/env bash\nset -euo pipefail\n"
                    f"OUTPUT_DIRECTORY={str(root)!r}\n"
                    "monotonic_ns(){ python3 -c 'import time; print(time.monotonic_ns())'; }\n"
                    "RUN_ID=R2_GATE_TEST; SOURCE_REVISION=$(printf 'a%0.s' {1..40})\n"
                    "OURS_ENDGAME_POLICY_MODE=off; PARAMS_FILE=fake.yaml; SKIP_TAG_CH2=false\n"
                    "ALGORITHM_ID=FULL_PLANCOST_DA_DIRECTION_V1; CANDIDATE_GAIN_EXPONENT=0.5\n"
                    f"{fragment}\n"
                    "start_count=0\ncontrol_request(){ start_count=$((start_count+1)); }\n"
                    "if run_prestart_parameter_gate; then control_request START; else :; fi\n"
                    "echo start_count=$start_count\n",
                    encoding="utf-8",
                )
                script.chmod(0o755)
                proc = subprocess.run([str(script)], cwd=root, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn(f"start_count={expect_start}", proc.stdout)
                captured = json.loads(args_capture.read_text(encoding="utf-8"))
                self.assertIn("--candidate-gain-exponent", captured)
                self.assertEqual(captured[captured.index("--candidate-gain-exponent") + 1], "0.5")


if __name__ == "__main__":
    unittest.main(verbosity=2)
