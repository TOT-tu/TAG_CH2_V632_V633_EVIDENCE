#!/usr/bin/env python3
import csv,json,os,subprocess,tempfile,unittest
from pathlib import Path

ROOT=Path(__file__).parents[2]; TOOL=ROOT/"scripts/e2/diagnose_p01_navigation.py"
ARCHIVE=Path(os.environ.get("TAG_CH2_P01_EVIDENCE_ROOT","/home/robot/TAG_CH2_E2_RUNTIME_RECOVERY_AND_FULL_EXPLORATION_20261130_EVIDENCE_REPO/bookstore_p01_original_pilot_20261205"))

class DiagnoseP01Test(unittest.TestCase):
 def run_tool(self,root,out): return subprocess.run(["python3",str(TOOL),"--evidence-root",str(root),"--output",str(out)],check=False)
 def test_real_archive_integration_no_skip(self):
  self.assertTrue(ARCHIVE.is_dir(),f"formal P01 archive missing: {ARCHIVE}")
  with tempfile.TemporaryDirectory() as d:
   self.assertEqual(self.run_tool(ARCHIVE,d).returncode,0)
   rows=list(csv.DictReader(open(Path(d)/"P01_NAVIGATION_DISPATCH_SUMMARY.csv")))
   self.assertEqual(len(rows),8);self.assertEqual([r["terminal_status"] for r in rows],["4","4","4","4","4","6","6","5"])
   self.assertEqual(rows[5]["error_code"],"105");self.assertEqual(rows[6]["error_code"],"105")
   self.assertEqual(rows[5]["error_code_association_confidence"],"HIGH")
   sparse=list(csv.DictReader(open(Path(d)/"P01_SPARSE_NAV2_POSITIONS.csv")));self.assertEqual(len(sparse),8)
   near=json.load(open(Path(d)/"P01_NEAR_GOAL_EVIDENCE.json"));self.assertAlmostEqual(near["distance_m"],0.211,places=3)
   self.assertEqual(len(list(csv.DictReader(open(Path(d)/"P01_ROOT_CAUSE_EVIDENCE_MATRIX.csv")))),10)
   self.assertEqual(len(json.load(open(Path(d)/"P01_NAV2_RECOVERY_STATISTICS.json"))["progress_failure_count_by_dispatch"]),8)
   for name in ("P01_CUMULATIVE_ODOMETRY.png","P01_ODOMETRY_SPEED_ESTIMATE.png","P01_SIM_WALL_TIME_MAPPING.png"):self.assertTrue((Path(d)/name).stat().st_size>0)
 def test_synthetic_error_code_negative_cases(self):
  with tempfile.TemporaryDirectory() as td:
   root=Path(td);ep=root/"capture/episode";ep.mkdir(parents=True);(ep/"metrics").mkdir()
   (ep/"frontier_explorer.log").write_text("""[INFO] [1.0] Sending frontier goal (mrtsp): frontier reference=(0, 0), dispatch=(1, 1), size=1\n[INFO] [1.1] dispatch_id=1 NavigateToPose goal accepted goal_uuid=aaaaaaaa\n[WARN] [2.0] frontier finished with status 6, error_code=106, error_msg=''\n[INFO] [2.1] dispatch_id=1 NavigateToPose terminal_status=6 goal_uuid=aaaaaaaa\n[INFO] [3.0] Sending frontier goal (mrtsp): frontier reference=(0, 0), dispatch=(2, 2), size=1\n[INFO] [3.1] dispatch_id=2 NavigateToPose goal accepted goal_uuid=bbbbbbbb\n[INFO] [4.1] dispatch_id=2 NavigateToPose terminal_status=5 goal_uuid=bbbbbbbb\n""")
   (ep/"benchmark.log").write_text("[INFO] [1.2] Begin navigating from current location (0, 0) to (1, 1)\n[INFO] [3.2] Begin navigating from current location (1, 1) to (2, 2)\n")
   (ep/"metrics/episode_timeseries.csv").write_text("sim_time_s,wall_time_s,distance_m\n0,0,0\n1,1,1\n")
   with tempfile.TemporaryDirectory() as out:
    self.assertEqual(self.run_tool(root,out).returncode,0);rows=list(csv.DictReader(open(Path(out)/"P01_NAVIGATION_DISPATCH_SUMMARY.csv")));self.assertEqual(rows[0]["error_code"],"106");self.assertEqual(rows[1]["error_code"],"NOT_RECORDED")
 def test_repeated_run_is_deterministic(self):
  self.assertTrue(ARCHIVE.is_dir())
  with tempfile.TemporaryDirectory() as a,tempfile.TemporaryDirectory() as b:
   self.run_tool(ARCHIVE,a);self.run_tool(ARCHIVE,b)
   for n in ("P01_NAVIGATION_DISPATCH_SUMMARY.csv","P01_NAV2_RECOVERY_STATISTICS.json","P01_NEAR_GOAL_EVIDENCE.json"):self.assertEqual((Path(a)/n).read_bytes(),(Path(b)/n).read_bytes())

if __name__=="__main__":unittest.main()
