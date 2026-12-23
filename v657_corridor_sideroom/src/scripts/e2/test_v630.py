"""Offline engineering entry tests. No Docker daemon, ROS or host reservation."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import cv2
import numpy as np

from scripts.e2.scene_start_audit import calibrate, check_start, FROZEN, ROOT
from scripts.e2.tag_ch2_simple_map_coverage_evaluator import engineering_reference, evaluate_snapshot
from scripts.e2.test_formal_runtime_cleanup import STUB
from scripts.e2.test_v6_9_multistart_offline import _temp_git_snapshot

STARTS = (("bookstore", "B2", "S2"), ("corridor", "C0", "C0"),
          ("corridor", "C1", "C1"), ("corridor", "C2", "C2"))


class EngineeringTests(unittest.TestCase):
    def test_six_poses_and_raster(self):
        for scene, cells in (("bookstore",39522), ("corridor",28527)):
            report, points = calibrate(scene)
            self.assertEqual(len(points), cells)
            self.assertEqual(len(report["starts"]), 3)
            self.assertFalse(report["formal_admission"])
            for name, row in report["starts"].items():
                self.assertGreater(row["rotation_reserve_m"],0)
                self.assertGreater(row["net_gap_m"],0)
                self.assertTrue(row["straight_30cm_clear"])
                if name == "S1":
                    self.assertGreater(row["net_gap_m"], .43)
                x,y,_,yaw = row["pose"]
                c,s = np.cos(-yaw),np.sin(-yaw)
                # Change world and grid frames together, keep the same known cells.
                shift = -np.array([[c,-s],[s,c]]) @ [x,y]
                origin = np.array([[c,-s],[s,c]]) @ report["origin"] + shift
                meta = dict(resolution_m=.05, origin_position_xyz=[*origin,0],
                            origin_orientation_xyzw=[0,0,np.sin(-yaw/2),np.cos(-yaw/2)])
                grid = np.zeros(report["shape"],np.int8)
                grid[:,::3] = -1
                m = evaluate_snapshot(meta,grid,dict(reference_raster_resolution_m=.05),
                                      points,(-yaw,*shift))
                self.assertEqual(m["roi_cells"],cells)
                cols = np.floor((points[:,0]-report["origin"][0])/.05).astype(int)
                self.assertEqual(m["roi_known_free_cells"],int(np.sum(cols%3!=0)))
                self.assertEqual(m["roi_outside_map_cells"],0)

    def test_collision_and_disconnected(self):
        definition = json.loads((ROOT / FROZEN["corridor"]["roi_file"]).read_text())
        start = dict(world_x_m=0.,world_y_m=0.,world_z_m=.1,world_yaw_rad=0.)
        box = cv2.convexHull(np.array([[0,0],[.1,0],[.1,.1],[0,.1]],np.float32))
        mask = np.zeros((50,50),np.uint8)
        with self.assertRaisesRegex(ValueError,"INSUFFICIENT_ROTATION"):
            check_start(start,definition,[("box",box)],mask,[-1,-1])
        with self.assertRaisesRegex(ValueError,"OUTSIDE_CONNECTED"):
            check_start(start,definition,[("box",box+2)],mask,[-1,-1])

    def test_wrapper_and_bound_e1_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base/"repo"
            _temp_git_snapshot(repo)
            registrar = repo/"scripts/c4/check_and_reserve_run_identity.py"
            registry = "/home/robot/TAG_CH2_RUN_ID_REGISTRY.json"
            src = registrar.read_text()
            self.assertEqual(src.count(registry),1)
            registrar.write_text(src.replace(registry,str(base/"registry.json")))
            subprocess.run(["git","commit","-qm","isolated registry",str(registrar)],cwd=repo,check=True)
            head = subprocess.check_output(["git","rev-parse","HEAD"],cwd=repo,text=True).strip()
            (base/"deployment_manifest.json").write_text(json.dumps(dict(algorithm_source_sha=head)))
            for i,(scene,alias,name) in enumerate((*STARTS, ("bookstore","B1","S1"))):
                with self.subTest(alias=alias):
                    root = base/alias
                    root.mkdir()
                    rid = str(9810000+i)
                    for tool in ("docker","xdpyinfo"):
                        f = root/tool
                        f.write_text(STUB.replace("s0_89001",name.lower()+"_"+rid))
                        f.chmod(0o700)
                    env = dict(PATH=f"{root}:/usr/bin:/bin",CASE_ROOT=str(root),
                               PYTHONDONTWRITEBYTECODE="1",HOME=tmp)
                    args = ["bash","scripts/e2/run_ch2_formal_bookstore.sh",
                            "--real-execution-authorized","--algorithm","full_plancost",
                            "--deployment",tmp,"--scene",scene,"--start",alias,"--run-id",rid,
                            "--seed","21","--evidence",str(root/"ev")]
                    def run(cmd):
                        return subprocess.run(cmd,cwd=repo,env=env,capture_output=True,text=True,timeout=20)
                    blocked = run(args)
                    self.assertEqual(blocked.returncode,78)
                    self.assertIn("REAL_SCENE_OR_START_NOT_AUTHORIZED",blocked.stderr)
                    self.assertFalse((root/"calls").exists())
                    pilot = run(args+["--engineering-pilot"])
                    self.assertEqual(pilot.returncode,0,pilot.stderr)
                    calls = [json.loads(line)[0] for line in (root/"calls").read_text().splitlines()]
                    self.assertEqual([a[0] for a in calls if a][-3:],["rm","inspect","ps"])
                    self.assertIn("absent_verified=true",(root/"ev.cleanup.txt").read_text())
                    geometry = json.loads((root/"ev.geometry.json").read_text())
                    self.assertTrue(geometry["starts"][name]["straight_30cm_clear"])
                    create = json.loads((root/"argv").read_text())
                    argv = create[create.index("pilot")+1:]
                    self.assertEqual((argv[3],argv[6],argv[8]),(name,scene,alias))
                    self.assertIn("--engineering-pilot",argv[12:])
                    identity = json.loads((root/"ev.identity_manifest.json").read_text())
                    if name == "S1":
                        # S1 remains a legacy selector outside explicit engineering mode.
                        self.assertEqual(identity["start_pose_world"], geometry["starts"]["S1"]["pose"])
                        self.assertGreater(geometry["starts"]["S1"]["net_gap_m"], .43)
                        continue
                    # Stop at E1 source verification, before sourcing ROS.
                    episode = root/"episode"
                    e2 = ["bash","scripts/e2/run_e2_experiment.sh",argv[0],
                          "--algorithm-id",argv[4],"--episode-id",argv[7],"--output",str(episode),
                          "--configuration","scripts/e2/e2_pilot_configuration.json",
                          "--scene",scene,"--start-name",name,"--start-alias",alias,
                          "--repetition",argv[9],"--seed",argv[10],"--plan-key",argv[11],
                          "--identity-manifest",str(root/"ev.identity_manifest.json"),
                          "--scene-sha",identity["world_sha256"],"--source-revision","invalid",
                          "--deployment-manifest",str(base/"deployment_manifest.json")]
                    self.assertIn("E2_NEW_START_REQUIRES_ENGINEERING_PILOT",run(e2).stderr)
                    result = run(e2+argv[12:])
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn("source revision must be a full 40-hex",result.stderr)
                    e1 = json.loads((episode/"runner_invocation_argv.json").read_text())["argv"]
                    self.assertIn("--engineering-pilot",e1)
                    self.assertEqual(e1[e1.index("--start-name")+1],name)
                    env["E2_EPISODE_ID"] = argv[7]
                    e1.remove("--engineering-pilot")
                    self.assertIn("E1_NEW_START_REQUIRES_BOUND_ENGINEERING_PILOT",run(e1).stderr)
                    req = json.loads((episode/"episode_request.json").read_text())
                    self.assertEqual(req["formal_episode_admission"],"NOT_ADMITTED")
                    self.assertEqual(req["identity_sha256"],identity["identity_sha256"])
                    self.assertEqual(json.loads((episode/"metric_finalization_status.json").read_text())
                                     ["episode_final_admission"],"NOT_GRANTED")
                    pose = {k:identity[k] for k in ("episode_id","scene_id","start_name","start_alias",
                                                    "world_sha256","start_pose_sha256","start_config_sha256")}
                    manifest = dict(run_id=argv[7])
                    _, points = engineering_reference(episode,scene,name,manifest,pose)
                    self.assertEqual(len(points),geometry["cells"])
                    pose["start_name"]="wrong"
                    with self.assertRaisesRegex(ValueError,"ENGINEERING_ROI_BINDING"):
                        engineering_reference(episode,scene,name,manifest,pose)
