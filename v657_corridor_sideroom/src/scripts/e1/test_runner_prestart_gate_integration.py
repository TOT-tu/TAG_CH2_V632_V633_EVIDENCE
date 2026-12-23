#!/usr/bin/env python3
"""Exercise the production E1 gate fragment with a fake ROS gate binary.

The ROS readback itself is covered by the isolated ROS test; this test checks
the production shell ordering, audit persistence and START count behavior.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name("run_e1_online.sh").read_text()
START = SOURCE.index("run_prestart_parameter_gate()")
END = SOURCE.index("count_frontier_nodes()", START)
FRAGMENT = SOURCE[START:END]


class RunnerPrestartGateIntegration(unittest.TestCase):
    def run_case(self, gate_rc):
        with tempfile.TemporaryDirectory(prefix="tag_ch2_runner_gate_") as directory:
            root = Path(directory)
            (root / "prestart_parameter_gate.py").write_text(
                "import hashlib, json, pathlib, sys, time\n"
                "args=sys.argv[1:]\n"
                "if '--validate-audit' in args:\n"
                "  audit=json.loads(pathlib.Path(args[args.index('--audit')+1]).read_text())\n"
                "  raise SystemExit(0 if audit.get('gate_status')=='PASS' and audit.get('start_authorized') is True else 1)\n"
                "if '--validate-readback' in args:\n"
                "  audit=pathlib.Path(args[args.index('--audit')+1]); readback=pathlib.Path(args[args.index('--readback')+1]); rc=int(args[args.index('--gate-exit-code')+1])\n"
                "  complete=json.loads(readback.read_text()).get('readback_completed_monotonic_ns') if readback.exists() else None\n"
                "  ok=rc==0 and complete is not None; now=time.monotonic_ns()\n"
                "  audit.write_text(json.dumps({'gate_status':'PASS' if ok else 'FAIL','start_authorized':ok,'readback_preceded_start':ok,'readback_result_sha256':hashlib.sha256(readback.read_bytes()).hexdigest() if readback.exists() else None,'readback_completed_monotonic_ns':complete,'start_authorized_monotonic_ns':now,'start_attempted_monotonic_ns':now,'validation_errors':[] if ok else ['FAIL']}))\n"
                "  raise SystemExit(0 if ok else 1)\n"
                "p=pathlib.Path(args[args.index('--output')+1]); mode=args[args.index('--mode')+1]; run=args[args.index('--run-id')+1]; rev=args[args.index('--source-revision')+1]\n"
                "ok=%d==0\n"
                "p.write_text(json.dumps({'schema':'tag_ch2_prestart_parameter_readback_v1','readback_completed_monotonic_ns':time.monotonic_ns(),'status':'PASS' if ok else 'FAIL','all_required_parameters_verified':ok,'all_required_parameter_results_present':ok,'all_expected_names_present':ok,'run_id':run,'algorithm_id':mode,'explorer_source_sha':rev,'parameter_results':{'/frontier_explorer':[{'name':'x','status':'PASS'}]},'parameter_spec_count':1}))\n"
                "raise SystemExit(%d)\n" % (gate_rc, gate_rc))
            script = root / "gate.sh"
            script.write_text(
                "#!/usr/bin/env bash\nset -euo pipefail\n"
                f"OUTPUT_DIRECTORY={str(root)!r}; mkdir -p \"$OUTPUT_DIRECTORY\"\n"
                "monotonic_ns(){ python3 -c 'import time; print(time.monotonic_ns())'; }\n"
                "RUN_ID=RUN-GATE; SOURCE_REVISION=$(printf 'a%%0.s' {1..40}); "
                "OURS_ENDGAME_POLICY_MODE=off; PARAMS_FILE=fake.yaml; SKIP_TAG_CH2=false; ALGORITHM_ID=HEURISTIC_DP_ONLINE\n"
                f"{FRAGMENT}\n"
                "start_count=0\ncontrol_request(){ start_count=$((start_count+1)); }\n"
                "if run_prestart_parameter_gate; then control_request START; else :; fi\n"
                "echo start_count=$start_count\n")
            script.chmod(0o755)
            result = subprocess.run([str(script)], cwd=root, capture_output=True, text=True)
            if not (root / "prestart_start_gate_audit.json").exists():
                log = (root / "prestart_parameter_gate.log").read_text() if (root / "prestart_parameter_gate.log").exists() else ""
                raise AssertionError(result.stdout + result.stderr + "\nLOG:\n" + log + "\nSCRIPT:\n" + script.read_text())
            audit = json.loads((root / "prestart_start_gate_audit.json").read_text())
            return result, audit

    def test_pass_allows_exactly_one_start_after_audit(self):
        result, audit = self.run_case(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("start_count=1", result.stdout)
        self.assertTrue(audit["readback_preceded_start"])
        self.assertTrue(audit["start_authorized"])

    def test_failure_blocks_start_and_records_failed_gate(self):
        result, audit = self.run_case(1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("start_count=0", result.stdout)
        self.assertEqual(audit["gate_status"], "FAIL")
        self.assertFalse(audit["start_authorized"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
