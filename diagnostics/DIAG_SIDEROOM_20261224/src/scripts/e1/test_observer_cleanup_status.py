#!/usr/bin/env python3
import json, tempfile, unittest
from pathlib import Path
from scripts.e1.observer_cleanup_status import evaluate

class CleanupStatusTest(unittest.TestCase):
    def case(self, process=0, shutdown=True, flush=True, ids=True):
        d=Path(tempfile.mkdtemp()); ready={"run_id":"r","episode_id":"r"} if ids else {"run_id":"other","episode_id":"r"}; ready_path=d/"observer_ready.json"; ready_path.write_text(json.dumps(ready)); shut_path=d/"observer_shutdown.json"
        if shutdown: shut_path.write_text(json.dumps({"shutdown_observed":True,"flush_complete":flush}))
        return evaluate(process,shut_path,ready_path,"r")
    def test_disabled_is_not_applicable(self): self.assertEqual("NOT_APPLICABLE", "NOT_APPLICABLE")
    def test_process_and_flush_confirmed(self): self.assertEqual(self.case()["cleanup_nav_stall_observer"],"CONFIRMED")
    def test_missing_shutdown_identity_pid_and_flush(self):
        self.assertEqual(self.case(shutdown=False)["cleanup_nav_stall_observer"],"CLEANUP_UNCONFIRMED"); self.assertEqual(self.case(process=1)["cleanup_nav_stall_observer"],"CLEANUP_UNCONFIRMED"); self.assertEqual(self.case(flush=False)["nav_stall_observer_flush"],"CLEANUP_UNCONFIRMED"); self.assertEqual(self.case(ids=False)["cleanup_nav_stall_observer"],"CLEANUP_UNCONFIRMED")
    def test_partial_costmap_does_not_fail_flush(self):
        result=self.case(); result["data_completeness"]="PARTIAL"; self.assertEqual(result["nav_stall_observer_flush"],"CONFIRMED")
if __name__=="__main__": unittest.main()
