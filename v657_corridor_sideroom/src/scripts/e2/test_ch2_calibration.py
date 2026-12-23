#!/usr/bin/env python3
"""T1-T15: bounded map/TF evidence, calibration identity and coverage gates."""
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace as S
import unittest
from unittest import mock

import numpy as np

from scripts.e2.formal_episode_artifacts import BoundedArtifactRecorder,map_record,restore_map,tf_pair_status
from scripts.e2.read_gazebo_entity_pose import evaluate,read
from scripts.e2.bookstore_coverage_reference import coverage,registration_gate
from scripts.e2.bookstore_coverage_reference_v2 import create
from scripts.e2.evaluate_ch2_calibration_map import start_transform, structural_residuals
from scripts.e2.validate_ch2_formal_bookstore import validate,git_head
from scripts.e2.collect_episode_metrics import Collector,EpisodeMetricAccumulator

ROOT=Path(__file__).resolve().parents[2]
WORLD=Path('/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/bookstore/bookstore.world')
STARTS=ROOT/'scripts/e2/config/bookstore_multistart_starts.json'
NAV=Path('/home/robot/autonomous-exploration-demo-benchmark/simulation/Week-7-8-ROS2-Navigation/bme_ros2_navigation/config/navigation.yaml')


def stamp(n):return S(sec=n//1_000_000_000,nanosec=n%1_000_000_000)
def pose(x=0,y=0,z=0,w=1):return S(position=S(x=x,y=y,z=z),orientation=S(x=0.,y=0.,z=0.,w=w))
def grid(sec,frame='map',width=2,height=2,data=None,origin=None):
    return S(header=S(frame_id=frame,stamp=stamp(int(sec*1e9))),info=S(width=width,height=height,
        resolution=.05,origin=origin or pose()),data=data if data is not None else [-1,0,100,0])
def tf(parent,child,sec):
    return S(header=S(frame_id=parent,stamp=stamp(int(sec*1e9))),child_frame_id=child,
             transform=S(translation=S(x=1.,y=2.,z=0.),rotation=S(x=0.,y=0.,z=0.,w=1.)))
def tf_msg(sec):return S(transforms=[tf('map','odom',sec),tf('odom','base_footprint',sec)])


class CalibrationTests(unittest.TestCase):
    def test_T01_full_map_roundtrip(self):
        m=grid(11);meta,raw=map_record(m,'CAL_01','first_after_start')
        self.assertEqual(list(restore_map(meta,raw)),m.data)
        self.assertEqual((meta['width'],meta['height'],meta['data_length']),(2,2,4))
        self.assertEqual(meta['run_id'],'CAL_01')

    def test_T02_dimensions_and_length_rejected(self):
        for m,marker in ((grid(11,width=0),'MAP_DIMENSIONS_INVALID'),
                         (grid(11,data=[0]),'MAP_DATA_LENGTH_INVALID')):
            with self.assertRaisesRegex(ValueError,marker):map_record(m,'r','x')

    def test_T03_origin_geometry_preserved(self):
        m=grid(11,origin=pose(x=-3,y=7,z=.2));meta,raw=map_record(m,'r','x')
        self.assertEqual(meta['origin_position_xyz'],[-3.,7.,.2])
        self.assertEqual(meta['origin_orientation_xyzw'],[0.,0.,0.,1.])
        self.assertEqual(list(restore_map(meta,raw)),m.data)

    def test_T04_rigid_rotation(self):
        points=np.array([[-6,-5],[-6,5],[6,-5],[6,5]])
        angle=.6;r=np.array([[math.cos(angle),-math.sin(angle)],[math.sin(angle),math.cos(angle)]])
        target=points@r.T+[2,3]
        self.assertEqual(registration_gate(points,target,r,[2,3],[0,1,2,3]),'PASS')
        self.assertEqual(registration_gate(points,target,np.diag([-1,1]),[2,3],[0,1,2,3]),'NOT_VERIFIED')
        g={'status':'PASS','yaw_rad':0.,'position_xyz':[2.,3.,0.],
           'gazebo_stamp':{'sec':10,'nsec':0}}
        tf_data={'samples':{'exploration_start':{'status':'PASS','event_stamp_ns':int(11e9),
             'map_to_odom':{'child':'odom','stamp_ns':int(11e9),'rotation_xyzw':[0,0,0,1],
                            'translation_xyz':[1.,2.,0.]},
             'odom_to_base':{'parent':'odom','stamp_ns':int(11e9),'rotation_xyzw':[0,0,0,1],
                             'translation_xyz':[0.,0.,0.]}}}}
        r,t,detail=start_transform(g,tf_data)
        self.assertTrue(np.allclose(r,np.eye(2)))
        self.assertTrue(np.allclose(t,[-1.,-1.]))
        self.assertEqual(detail['gazebo_to_exploration_start_delta_s'],1.)
        env=np.zeros((60,60),bool);env[5:55,5:55]=True
        obstacle=np.zeros((60,60),bool);obstacle[4:56,4:56]=True;obstacle[5:55,5:55]=False
        reference={'environment_free':env,'obstacle':obstacle,'origin_world_xy_m':[0.,0.],
                   'resolution_m':.05,'start_world_pose':[1.5,1.5]}
        map_meta={'origin_position_xyz':[0.,0.,0.],'origin_orientation_xyzw':[0,0,0,1],
                  'resolution_m':.05}
        map_grid=np.full((60,60),-1,np.int8);map_grid[obstacle]=100
        self.assertEqual(structural_residuals(reference,map_grid,map_meta,np.eye(2),[0.,0.])['status'],'PASS')

    def test_T05_wrong_map_frame(self):
        with self.assertRaisesRegex(ValueError,'MAP_FRAME_OR_STAMP_INVALID'):
            map_record(grid(11,frame='odom'),'r','x')

    def test_T06_missing_or_stale_tf(self):
        recorder=BoundedArtifactRecorder('r');recorder.on_map(grid(11))
        self.assertFalse(recorder.tf_ready())
        recorder.on_tf(tf_msg(1));self.assertEqual(tf_pair_status(recorder.latest_tf,int(11e9)),'TF_TIME_MISMATCH')
        recorder.on_tf(tf_msg(11));self.assertTrue(recorder.tf_ready())

    def test_T07_missing_gazebo_pose_is_not_verified(self):
        self.assertIn("<world name='default'>",WORLD.read_text())
        expected=json.loads(STARTS.read_text())['starts']['S1']
        with tempfile.TemporaryDirectory() as d, mock.patch('scripts.e2.read_gazebo_entity_pose.subprocess.run') as call:
            call.return_value=S(stdout='/world/bookstore/clock\n',stderr='',returncode=0)
            result=read('default','mogi_bot',expected,Path(d)/'pose.json')
            self.assertEqual(result['status'],'GAZEBO_ENTITY_POSE_NOT_VERIFIED')
            self.assertEqual(json.loads((Path(d)/'pose.json').read_text())['status'],result['status'])

    def test_T08_normal_collector_flush(self):
        r=BoundedArtifactRecorder('r');r.on_boundary({'event':'EXPLORATION_STARTED','sim_time_ns':int(10e9)})
        for sec in (11,41,50,52):
            r.on_tf(tf_msg(sec));r.on_map(grid(sec))
            if sec==41:r.on_boundary({'event':'FRONTIER_EXHAUSTED','sim_time_ns':int(42e9)})
            if sec==50:r.on_boundary({'event':'RETURN_SUCCEEDED','sim_time_ns':int(50e9)})
        with tempfile.TemporaryDirectory() as d:
            result=r.flush(d);self.assertEqual(result['status'],'PASS',result)
            self.assertEqual(result['snapshot_count'],5)
            for entry in result['files']:
                meta=json.loads((Path(d)/entry['metadata']).read_text())
                raw=gzip.decompress((Path(d)/entry['data']).read_bytes())
                self.assertEqual(list(restore_map(meta,raw)),[-1,0,100,0])
            self.assertEqual(json.loads((Path(d)/'numeric_tf_samples.json').read_text())['run_id'],'r')
            c=Collector.__new__(Collector);c.out=Path(d)/'production_close';c.artifacts=r
            c.rows=[{'sim_time_s':52,'wall_time_s':1.,'distance_m':0.,'map_received':True,
                     'pose_received':True,'coverage_percent':'NOT_MEASURED'}]
            c.map=grid(52);c.shutdown_observed=True;c.close_reason='SIGTERM'
            c.boundaries=EpisodeMetricAccumulator('r')
            c.close()
            saved=json.loads((c.out/'collector_status.json').read_text())
            self.assertEqual(saved['full_map_artifacts']['status'],'PASS')
            self.assertEqual(saved['status'],'PASS')

    def test_T09_incomplete_collector_explicit(self):
        r=BoundedArtifactRecorder('r');r.on_map(grid(1))
        with tempfile.TemporaryDirectory() as d:
            result=r.flush(d)
            self.assertEqual(result['status'],'NOT_VERIFIED')
            self.assertIn('exploration_end',result['missing_snapshots'])
            c=Collector.__new__(Collector);c.out=Path(d)/'production_close';c.artifacts=r
            c.rows=[];c.map=grid(1);c.shutdown_observed=True;c.close_reason='SIGTERM'
            c.boundaries=EpisodeMetricAccumulator('r');c.close()
            saved=json.loads((c.out/'collector_status.json').read_text())
            self.assertEqual(saved['full_map_artifacts']['status'],'NOT_VERIFIED')
            manifest=json.loads((Path(d)/'artifact_manifest.json').read_text())
            self.assertTrue(manifest['terminal_failure_last_valid'])

    def test_T09b_rolling_latest_is_lossless_and_bounded(self):
        r=BoundedArtifactRecorder('rolling')
        r.on_boundary({'event':'EXPLORATION_STARTED','sim_time_ns':int(10e9)})
        r.on_tf(tf_msg(11));r.on_map(grid(11))
        with tempfile.TemporaryDirectory() as d:
            r.maybe_persist_rolling_latest(Path(d)/'rolling_latest', now_ns=1)
            r.on_tf(tf_msg(21));r.on_map(grid(21))
            r.maybe_persist_rolling_latest(Path(d)/'rolling_latest', now_ns=11_000_000_001)
            meta=json.loads((Path(d)/'rolling_latest/rolling_latest.json').read_text())
            raw=gzip.decompress((Path(d)/'rolling_latest/rolling_latest.int8.gz').read_bytes())
            self.assertEqual(meta['reason'],'rolling_latest')
            self.assertEqual(list(restore_map(meta,raw)),[-1,0,100,0])
            self.assertEqual(r.rolling_latest_write_count,2)
            self.assertGreaterEqual(r.rolling_latest_write_elapsed_ns,0)

    def test_T10_fixed_reference_coverage(self):
        ref=json.loads((ROOT/'TAG_CH2_BOOKSTORE_S1_REFERENCE_V2.json').read_text())
        mask=np.load(ROOT/'TAG_CH2_BOOKSTORE_S1_REFERENCE_V2.npz')['environment_free']
        self.assertEqual(int(mask.sum()),ref['environment_free_cells'])
        known=np.zeros(mask.shape,dtype=np.int8)
        out=coverage(mask,ref['origin_world_xy_m'],(np.eye(2),[0,0]),known,
            ref['origin_world_xy_m'],.05,'PASS',reference_status='PASS')
        self.assertEqual(out['reference_cells'],ref['environment_free_cells'])
        self.assertEqual(out['coverage'],1.)

    def test_T11_false_occupied_separate(self):
        mask=np.ones((2,2),bool);m=np.array([[0,100],[-1,0]])
        out=coverage(mask,[0,0],(np.eye(2),[0,0]),m,[0,0],.05,'PASS',reference_status='PASS')
        self.assertEqual(out['reference_free_marked_occupied'],1)
        self.assertEqual(out['counts']['known_free'],2)
        self.assertEqual(out['coverage'],.75)

    def test_T12_two_algorithm_config_isolation(self):
        explorer=Path('/home/robot/frontier_exploration_ros2');a=git_head(ROOT);e=git_head(explorer)
        h=validate(ROOT,explorer,WORLD,'heuristic','heuristic_dp',a,e,'42')
        o=validate(ROOT,explorer,WORLD,'ours','two_stage_ours',a,e,'42')
        self.assertEqual((h['query_budget'],h['lightweight']),(0,True))
        self.assertEqual((o['query_budget'],o['lightweight']),(3,True))

    def test_T13_calibration_flags_reject_wrong_mode(self):
        runner=ROOT/'scripts/e2/run_e2_experiment.sh'
        with tempfile.TemporaryDirectory() as d:
            base=['bash',str(runner),'--preflight','--calibration-only','--algorithm-id','HEURISTIC_DP_ONLINE',
                  '--episode-id','bad','--output',str(Path(d)/'out'),'--configuration',str(ROOT/'scripts/e2/e2_pilot_configuration.json')]
            p=subprocess.run(base,cwd=ROOT,capture_output=True,text=True)
            self.assertIn('E2_CALIBRATION_CONFIGURATION_INVALID',p.stderr)
            self.assertFalse((Path(d)/'out').exists())
            bad_endgame=base.copy();idx=bad_endgame.index('HEURISTIC_DP_ONLINE')
            bad_endgame[idx]='TWO_STAGE_OURS_ONLINE'
            bad_endgame.extend(['--enable-lightweight-raw-cost-currency','--ours-endgame-policy-mode','active'])
            p=subprocess.run(bad_endgame,cwd=ROOT,capture_output=True,text=True)
            self.assertIn('E2_CALIBRATION_CONFIGURATION_INVALID',p.stderr)

    def test_T14_formal_mode_still_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            p=subprocess.run(['bash',str(ROOT/'scripts/e2/run_ch2_formal_bookstore.sh'),'--real-execution-authorized',
                '--deployment','/tmp/not-needed','--evidence',str(Path(d)/'run'),'--run-id','79998',
                '--algorithm','ours','--seed','42'],cwd=ROOT,capture_output=True,text=True)
            self.assertNotEqual(p.returncode,0)
            self.assertNotIn('FORMAL_REFERENCE_NOT_ADMITTED',p.stderr)
            self.assertFalse((Path(d)/'run').exists())
            isolated=Path(d)/'isolated';(isolated/'scripts/e2').mkdir(parents=True)
            copied=isolated/'scripts/e2/run_ch2_formal_bookstore.sh'
            copied.write_bytes((ROOT/'scripts/e2/run_ch2_formal_bookstore.sh').read_bytes())
            mask=isolated/'TAG_CH2_BOOKSTORE_S1_REFERENCE_MASK_V1.npz';mask.write_bytes(b'fixture-only')
            (isolated/'TAG_CH2_BOOKSTORE_S1_REFERENCE_REGION_V1.json').write_text(json.dumps({
                'reference_admission':'PASS','mask_npz_sha256':hashlib.sha256(mask.read_bytes()).hexdigest()}))
            # Fixture reaches the downstream evidence gate only; it does not certify a real reference.
            p=subprocess.run(['bash',str(copied),'--real-execution-authorized','--deployment','/tmp/not-needed',
                '--evidence',str(Path(d)/'run2'),'--run-id','79999','--algorithm','ours','--seed','42'],
                capture_output=True,text=True)
            self.assertNotEqual(p.returncode,0)
            self.assertNotIn('FORMAL_EVIDENCE_GATE_NOT_IMPLEMENTED',p.stderr)

    def test_T15_calibration_e2_preflight_is_not_formal(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);fake=root/'fake.sh';out=root/'episode'
            fake.write_text('#!/usr/bin/env bash\nwhile (($#)); do if [[ "$1" == --output ]]; then out="$2"; shift 2; else shift; fi; done\nprintf \'{"preflight":"PASS"}\\n\' > "$out/preflight_result.json"\nprintf \'{"runtime_started":false}\\n\' > "$out/nav_stall_observer_request.json"\nprintf "%s\\n" "$E2_EPISODE_ID" > "$out/fake_episode.txt"\nexit 0\n')
            fake.chmod(0o755)
            env=dict(os.environ,E2_CONTROLLED_TEST='1',E2_RUNNER_OVERRIDE=str(fake))
            p=subprocess.run(['bash',str(ROOT/'scripts/e2/run_e2_experiment.sh'),'--preflight',
                '--calibration-only','--algorithm-id','TWO_STAGE_OURS_ONLINE',
                '--enable-lightweight-raw-cost-currency','--ours-endgame-policy-mode','off',
                '--episode-id','calibration-test','--output',str(out),
                '--configuration',str(ROOT/'scripts/e2/e2_pilot_configuration.json'),
                '--source-revision','a'*40,'--deployment-manifest','/tmp/fake_manifest'],
                cwd=ROOT,env=env,capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
            request=json.loads((out/'episode_request.json').read_text())
            self.assertEqual(request['execution_class'],'CALIBRATION_ONLY')
            self.assertEqual(request['formal_episode_admission'],'NOT_ADMITTED')
            self.assertEqual((out/'fake_episode.txt').read_text().strip(),'calibration-test')


if __name__=='__main__':unittest.main(verbosity=2)
