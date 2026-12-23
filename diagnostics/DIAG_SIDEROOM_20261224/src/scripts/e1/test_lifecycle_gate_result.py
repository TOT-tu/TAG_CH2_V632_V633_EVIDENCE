#!/usr/bin/env python3
import json, tempfile, unittest
from pathlib import Path
from lifecycle_gate_result import GateResultInvalid, validate_summary

def summary(run_id="run", status="PASS", final=True):
    responses={n:{"ok":True,"state_id":3,"state_label":"active","request_id":n} for n in ("/planner_server","/controller_server","/bt_navigator")}
    rounds=[]
    if final: rounds.append({"run_id":run_id,"phase":"FINAL_CONFIRMATION","passed":True,"verification_round_id":"f1","responses":responses})
    return {"schema":"tag_ch2_persistent_lifecycle_gate_v1","run_id":run_id,"mode":"persistent","status":status,"phase_results":{"INITIAL_WAIT":True,"FINAL_CONFIRMATION":True},"rounds":rounds}

class GateResultTests(unittest.TestCase):
    def write(self, data):
        d=tempfile.TemporaryDirectory(); p=Path(d.name)/"summary.json"; p.write_text(json.dumps(data)); return d,p
    def test_valid_complete_handoff(self):
        d,p=self.write(summary()); self.assertEqual(validate_summary(p,"run")["state_source"],"PERSISTENT_GET_STATE"); d.cleanup()
    def test_rc_zero_invalid_summary_cases(self):
        cases=[summary(status="FAIL"), summary(final=False), summary(run_id="other")]
        cases += [dict(summary(), schema="wrong"), dict(summary(), mode="cli")]
        cases += [dict(summary(), phase_results={"INITIAL_WAIT": True, "FINAL_CONFIRMATION": False})]
        final_not_pass = summary(); final_not_pass["rounds"][0]["passed"] = False; cases.append(final_not_pass)
        for data in cases:
            d,p=self.write(data)
            with self.assertRaises(GateResultInvalid): validate_summary(p,"run")
            d.cleanup()

    def test_missing_node_and_extra_node_rejected(self):
        missing = summary(); del missing["rounds"][0]["responses"]["/bt_navigator"]
        extra = summary(); extra["rounds"][0]["responses"]["/extra"] = {"ok": True, "state_id": 3}
        for data in (missing, extra):
            d,p=self.write(data)
            with self.assertRaises(GateResultInvalid): validate_summary(p,"run")
            d.cleanup()

    def test_non_object_and_missing_identity_rejected(self):
        for value in ([], None, 123, "invalid"):
            d=tempfile.TemporaryDirectory(); p=Path(d.name)/"summary.json"; p.write_text(json.dumps(value))
            with self.assertRaises(GateResultInvalid): validate_summary(p,"run")
            d.cleanup()
        for key in ("request_id", "verification_round_id"):
            data=summary()
            if key == "request_id":
                data["rounds"][0]["responses"]["/planner_server"][key] = None
            else:
                data["rounds"][0][key] = ""
            d,p=self.write(data)
            with self.assertRaises(GateResultInvalid): validate_summary(p,"run")
            d.cleanup()
    def test_final_state_and_node_failures(self):
        for node,state in (("/planner_server",2),("/bt_navigator",1)):
            data=summary(); data["rounds"][0]["responses"][node]["state_id"]=state
            d,p=self.write(data)
            with self.assertRaises(GateResultInvalid): validate_summary(p,"run")
            d.cleanup()
    def test_missing_or_corrupt_summary(self):
        d=tempfile.TemporaryDirectory(); p=Path(d.name)/"missing.json"
        with self.assertRaises(GateResultInvalid): validate_summary(p,"run")
        p.write_text("{")
        with self.assertRaises(GateResultInvalid): validate_summary(p,"run")
        d.cleanup()

if __name__ == "__main__": unittest.main()
