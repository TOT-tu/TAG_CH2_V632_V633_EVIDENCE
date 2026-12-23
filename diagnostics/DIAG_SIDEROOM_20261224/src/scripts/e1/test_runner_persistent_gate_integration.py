#!/usr/bin/env python3
"""Exercise the production final assertion and readiness boundary offline."""
import json, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VALIDATOR = ROOT / "lifecycle_gate_result.py"
ASSERTION = ROOT / "lifecycle_final_assertion.sh"
NODES = ("/planner_server", "/controller_server", "/bt_navigator")


def make_summary(run_id="integration", valid=True):
    responses = {n: {"ok": True, "state_id": 3, "state_label": "active",
                     "request_id": f"request-{n[1:]}"} for n in NODES}
    if not valid:
        responses["/planner_server"]["state_id"] = 2
    return {"schema": "tag_ch2_persistent_lifecycle_gate_v1", "run_id": run_id,
            "mode": "persistent", "status": "PASS",
            "phase_results": {"INITIAL_WAIT": True, "FINAL_CONFIRMATION": True},
            "rounds": [{"run_id": run_id, "phase": "FINAL_CONFIRMATION", "passed": True,
                         "verification_round_id": "integration-final", "responses": responses}]}


HANDOFF = r'''#!/usr/bin/env bash
set -u
source "$1"
validator="$2"; summary="$3"; run_id="$4"; validation="$5"; mode="$6"; gate_rc="$7"
cleanup_trigger=NONE
if [[ "$gate_rc" -ne 0 ]]; then
  cleanup_trigger=PERSISTENT_LIFECYCLE_GATE_FAILED; readiness=false; exit_code="$gate_rc"
elif ! python3 "$validator" validate "$summary" --run-id "$run_id" --output "$validation"; then
  cleanup_trigger=PERSISTENT_GATE_RESULT_INVALID; readiness=false; exit_code=1
elif run_final_lifecycle_assertion "$mode" "$validation"; then
  readiness=true; exit_code=0
else
  cleanup_trigger=PERSISTENT_GATE_RESULT_INVALID; readiness=false; exit_code=1
fi
python3 - "$validation" "$mode" "$readiness" "$cleanup_trigger" "$exit_code" <<'PY'
import json, sys
path, mode, allowed, trigger, rc = sys.argv[1:]
data = {"gate_mode": mode, "readiness_entry_allowed": allowed == "true",
        "cleanup_trigger": trigger, "exit_code": int(rc)}
try:
    data["validation"] = json.loads(open(path).read())
except OSError:
    data["validation"] = None
print(json.dumps(data, sort_keys=True))
PY
exit "$exit_code"
'''


class ProductionRunnerIntegration(unittest.TestCase):
    def execute(self, summary, mode="persistent", gate_rc=0):
        with tempfile.TemporaryDirectory(prefix="tag_ch2_persistent_handoff_") as d:
            root = Path(d); summary_path = root / "summary.json"; validation = root / "validation.json"
            script = root / "handoff.sh"
            summary_path.write_text(json.dumps(summary))
            script.write_text(HANDOFF); script.chmod(0o755)
            result = subprocess.run([str(script), str(ASSERTION), str(VALIDATOR), str(summary_path),
                                     "integration", str(validation), mode, str(gate_rc)],
                                    capture_output=True, text=True)
            lines = [line for line in result.stdout.splitlines() if line.startswith("{")]
            observed = json.loads(lines[-1])
            return result, observed

    def test_persistent_pass_reaches_readiness_via_production_function(self):
        result, observed = self.execute(make_summary())
        self.assertEqual(result.returncode, 0)
        self.assertTrue(observed["readiness_entry_allowed"])
        self.assertEqual(observed["validation"]["state_source"], "PERSISTENT_GET_STATE")
        self.assertTrue(observed["validation"]["final_round"]["responses"]["/planner_server"]["request_id"])

    def test_cli_pass_keeps_original_text_contract(self):
        result, observed = self.execute(make_summary(), mode="cli")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(observed["readiness_entry_allowed"])

    def test_cli_active_text_passes_and_inactive_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); script = root / "cli.sh"
            script.write_text(f'''#!/usr/bin/env bash
source "{ASSERTION}"
if run_final_lifecycle_assertion cli "$1" "$2" "$3"; then echo PASS; exit 0; else echo FAIL; exit 1; fi
'''); script.chmod(0o755)
            good = subprocess.run([str(script), "active [3]", "active [3]", "active [3]"], capture_output=True, text=True)
            bad = subprocess.run([str(script), "inactive [2]", "active [3]", "active [3]"], capture_output=True, text=True)
            self.assertEqual(good.returncode, 0); self.assertEqual(bad.returncode, 1)

    def test_gate_exit_and_all_invalid_summaries_reject_readiness(self):
        cases = [("gate-1", make_summary(), 1), ("gate-2", make_summary(), 2),
                 ("gate-124", make_summary(), 124), ("top-level-array", [], 0),
                 ("missing-final", dict(make_summary(), rounds=[]), 0),
                 ("wrong-run", dict(make_summary(), run_id="other"), 0),
                 ("inactive", make_summary(valid=False), 0)]
        for case_id, data, gate_rc in cases:
            result, observed = self.execute(data, gate_rc=gate_rc)
            self.assertNotEqual(result.returncode, 0, case_id)
            self.assertFalse(observed["readiness_entry_allowed"], case_id)
            expected = "PERSISTENT_LIFECYCLE_GATE_FAILED" if gate_rc else "PERSISTENT_GATE_RESULT_INVALID"
            self.assertEqual(observed["cleanup_trigger"], expected, case_id)


if __name__ == "__main__":
    unittest.main(verbosity=2)
