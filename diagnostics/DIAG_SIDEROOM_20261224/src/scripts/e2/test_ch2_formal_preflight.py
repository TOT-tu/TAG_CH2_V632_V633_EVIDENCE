#!/usr/bin/env python3
"""T1-T15 offline checks for paired formal entry and fixed coverage reference."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import numpy as np

from scripts.c4.check_and_reserve_run_identity import reserve
from scripts.e2.navigation_terminal_classification import classify
from scripts.e2.bookstore_coverage_reference import generate, coverage, registration_gate
from scripts.e2.validate_ch2_formal_bookstore import validate, git_head

ROOT = Path(__file__).resolve().parents[2]
EXPLORER = Path('/home/robot/frontier_exploration_ros2')
BENCHMARK = Path('/home/robot/autonomous-exploration-demo-benchmark')
WORLD = BENCHMARK/'simulation/worlds/bookstore/bookstore.world'
STARTS = ROOT/'scripts/e2/config/bookstore_multistart_starts.json'
NAV = BENCHMARK/'simulation/Week-7-8-ROS2-Navigation/bme_ros2_navigation/config/navigation.yaml'
DEPLOYMENT = Path('/home/robot/TAG_CH2_WORLD_PROGRESS_VALIDATION_20261212')


class FormalPreflight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.alg_sha = git_head(ROOT); cls.exp_sha = git_head(EXPLORER)

    def check_algorithm(self, name, strategy=None, alg_sha=None, exp_sha=None, world=WORLD, repo=ROOT):
        strategies={'ours':'two_stage_ours','heuristic':'heuristic_dp',
                    'full_plancost':'FULL_PLANCOST_DA_DIRECTION_V1'}
        return validate(repo,EXPLORER,world,name,strategy or strategies[name],
                        alg_sha or self.alg_sha,exp_sha or self.exp_sha,'42')

    def test_T01_ours_config(self):
        r=self.check_algorithm('ours')
        self.assertEqual((r['query_budget'],r['lightweight'],r['endgame']),(3,True,'off'))
        self.assertEqual(r['expected_parameter_counts']['/tag_ch2_online_decision_node'],34)

    def test_T02_heuristic_config(self):
        r=self.check_algorithm('heuristic')
        self.assertEqual((r['query_budget'],r['lightweight'],r['endgame']),(0,True,'off'))

    def test_T02b_full_plancost_config(self):
        from scripts.e1.prestart_parameter_gate import expected_parameters
        from scripts.e2.e2_experiment_config import validate_config
        r=self.check_algorithm('full_plancost')
        self.assertEqual((r['query_budget'], r['lightweight'], r['endgame']), (16, False, 'off'))
        self.assertEqual(r['expected_parameter_counts']['/tag_ch2_online_decision_node'], 40)
        r_s0 = validate(ROOT, EXPLORER, WORLD, 'full_plancost', 'FULL_PLANCOST_DA_DIRECTION_V1',
                        self.alg_sha, self.exp_sha, '1', 'S0')
        self.assertEqual(r_s0['status'], 'PASS_STATIC')
        self.assertEqual(r_s0['actual_ros_parameter_readback'], 'NOT_RUN')
        r_orig = validate(ROOT, EXPLORER, WORLD, 'original', 'original_mrtsp',
                          self.alg_sha, self.exp_sha, '1', 'S0')
        self.assertEqual(r_orig['status'], 'PASS_STATIC')
        cfg = validate_config(json.loads((ROOT/'scripts/e2/e2_pilot_configuration.json').read_text()))
        self.assertEqual((cfg['algorithms']['FULL_PLANCOST_DA_DIRECTION_V1']['max_candidates'],
                          cfg['algorithms']['FULL_PLANCOST_DA_DIRECTION_V1']['planning_horizon']), (4, 3))
        self.assertEqual((cfg['algorithms']['ORIGINAL_MRTSP']['max_candidates'],
                          cfg['algorithms']['ORIGINAL_MRTSP']['planning_horizon']), (12, 8))
        mode_yaml = {
            'FULL_PLANCOST_DP_V1': 'tag_ch2_online_explorer_full_plancost_dp.yaml',
            'FULL_PLANCOST_DA_V1': 'tag_ch2_online_explorer_full_plancost_da.yaml',
            'FULL_PLANCOST_DIRECTION_V1': 'tag_ch2_online_explorer_full_plancost_direction.yaml',
            'FULL_PLANCOST_DA_DIRECTION_V1': 'tag_ch2_online_explorer_full_plancost_da_direction.yaml',
        }
        expected_contract = {
            'tag_ch2_selection_strategy': ('string', None),
            'candidate_gain_exponent': ('double', 0.0),
            'relative_cost_slack': ('double', 0.10),
            'orientation_weight': ('double', 0.20),
            'max_candidates': ('integer', 4),
            'planning_horizon': ('integer', 3),
            'distance_weight': ('double', 1.0),
            'sensor_range_m': ('double', 0.0),
            'gain_exponent': ('double', 0.0),
        }
        for mode, yaml_name in mode_yaml.items():
            groups = expected_parameters(
                mode,
                ROOT / 'scripts/e2/config' / yaml_name,
                ROOT / 'scripts/e2/e2_pilot_configuration.json',
                self.alg_sha,
                f'T02B_{mode}',
                f'/tmp/T02B_{mode}',
            )
            explorer_values = {
                item.name: (item.ros_type, item.value)
                for item in groups['/frontier_explorer']
            }
            decision_values = {
                item.name: (item.ros_type, item.value)
                for item in groups['/tag_ch2_online_decision_node']
            }
            self.assertEqual(len(decision_values), 40)
            self.assertEqual(explorer_values['tag_ch2_selection_strategy'], ('string', mode))
            for name, (ros_type, value) in expected_contract.items():
                self.assertEqual(
                    decision_values[name],
                    (ros_type, mode if name == 'tag_ch2_selection_strategy' else value),
                    f'{mode}:{name}',
                )
            self.assertEqual(explorer_values['tag_ch2_baseline_fallback_enabled'], ('bool', False))
            self.assertEqual(decision_values['query_budget'], ('integer', 16))
        bad_cfg = json.loads(json.dumps(cfg))
        bad_cfg['algorithms']['FULL_PLANCOST_DA_DIRECTION_V1']['planning_horizon'] = 8
        with self.assertRaisesRegex(ValueError, 'E2_PARAMETER_MISMATCH:FULL_PLANCOST_DA_DIRECTION_V1:planning_horizon'):
            validate_config(bad_cfg)
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / 'repo'
            for rel in ('scripts/e2/e2_pilot_configuration.json',
                        'scripts/e2/config/original_mrtsp_explorer.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_heuristic.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_ours.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_full_plancost_dp.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_full_plancost_da.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_full_plancost_direction.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_full_plancost_da_direction.yaml',
                        'scripts/e2/config/bookstore_multistart_starts.json',
                        'scripts/e2/config/bookstore_roi_definition.json'):
                dst = repo / rel; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(ROOT / rel, dst)
            legacy_4_8 = json.loads((repo / 'scripts/e2/e2_pilot_configuration.json').read_text())
            legacy_4_8['algorithms']['FULL_PLANCOST_DA_DIRECTION_V1']['planning_horizon'] = 8
            (repo / 'scripts/e2/e2_pilot_configuration.json').write_text(json.dumps(legacy_4_8))
            with mock.patch('scripts.e2.validate_ch2_formal_bookstore.git_head',
                            side_effect=lambda p: self.exp_sha if p == EXPLORER else self.alg_sha):
                with self.assertRaisesRegex(ValueError, 'FROZEN_RESOURCE_SHA_MISMATCH:config'):
                    self.check_algorithm('full_plancost', repo=repo)
                with mock.patch.dict('scripts.e2.validate_ch2_formal_bookstore.FROZEN',
                                     {'config': __import__('hashlib').sha256((repo / 'scripts/e2/e2_pilot_configuration.json').read_bytes()).hexdigest()}):
                    with self.assertRaisesRegex(ValueError, 'FULL_PLANCOST_ALGORITHM_CONFIG_MISMATCH'):
                        self.check_algorithm('full_plancost', repo=repo)

    def test_T03_shared_parameters(self):
        import yaml
        files=[ROOT/f'scripts/e2/config/tag_ch2_online_explorer_{x}.yaml' for x in ('heuristic','ours')]
        a,b=[yaml.safe_load(p.read_text())['frontier_explorer']['ros__parameters'] for p in files]
        self.assertEqual(set(a),set(b))
        self.assertEqual({k for k in a if a[k]!=b[k]},{'tag_ch2_selection_strategy'})

    def test_T04_s1_spawn_real_replacement(self):
        from scripts.e2.prepare_multistart_spawn import prepare
        with tempfile.TemporaryDirectory() as d:
            launch=Path(d)/'launch.sh'; shutil.copyfile(BENCHMARK/'launch.sh',launch)
            spawn=BENCHMARK/'simulation/Week-7-8-ROS2-Navigation/bme_ros2_navigation/launch/spawn_robot.launch.py'
            manifest=prepare('S1',STARTS,launch,spawn,WORLD,Path(d)/'manifest.json')
            s=json.loads(STARTS.read_text())['starts']['S1']
            for label,key in [('SPAWN_X','world_x_m'),('SPAWN_Y','world_y_m'),('SPAWN_Z','world_z_m'),('SPAWN_YAW','world_yaw_rad')]:
                self.assertIn(f'{label}="{s[key]:.17g}"',launch.read_text())
            self.assertEqual(manifest['world_sha256'],json.loads(STARTS.read_text())['benchmark_world_sha256'])
            self.assertTrue(manifest['benchmark_original_immutable'])

    def test_T05_wrong_strategy(self):
        with self.assertRaisesRegex(ValueError,'ALGORITHM_STRATEGY_MISMATCH'):
            self.check_algorithm('ours','heuristic_dp')

    def test_T06_wrong_source_sha(self):
        with self.assertRaisesRegex(ValueError,'SOURCE_SHA_MISMATCH'):
            self.check_algorithm('ours',alg_sha='0'*40)
        with self.assertRaisesRegex(ValueError,'SOURCE_SHA_MISMATCH'):
            self.check_algorithm('ours',exp_sha='0'*40)

    def test_T07_corrupt_config_and_world_sha(self):
        with tempfile.TemporaryDirectory() as d:
            bad=Path(d)/'world.sdf'; bad.write_bytes(WORLD.read_bytes()+b'\n')
            with self.assertRaisesRegex(ValueError,'WORLD_SHA_MISMATCH'):
                self.check_algorithm('ours',world=bad)
            repo=Path(d)/'repo'
            for rel in ('scripts/e2/e2_pilot_configuration.json',
                        'scripts/e2/config/original_mrtsp_explorer.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_heuristic.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_ours.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_full_plancost_dp.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_full_plancost_da.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_full_plancost_direction.yaml',
                        'scripts/e2/config/tag_ch2_online_explorer_full_plancost_da_direction.yaml',
                        'scripts/e2/config/bookstore_multistart_starts.json',
                        'scripts/e2/config/bookstore_roi_definition.json'):
                dst=repo/rel; dst.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(ROOT/rel,dst)
            repo_bad_yaml = Path(d) / 'repo_bad_yaml'
            shutil.copytree(repo, repo_bad_yaml)
            with (repo_bad_yaml/'scripts/e2/config/tag_ch2_online_explorer_full_plancost_da_direction.yaml').open('a') as stream:
                stream.write('\n')
            with (repo/'scripts/e2/e2_pilot_configuration.json').open('a') as stream: stream.write(' ')
            with mock.patch('scripts.e2.validate_ch2_formal_bookstore.git_head',side_effect=lambda p: self.exp_sha if p==EXPLORER else self.alg_sha):
                with self.assertRaisesRegex(ValueError,'FROZEN_RESOURCE_SHA_MISMATCH:config'):
                    self.check_algorithm('ours',repo=repo)
                with self.assertRaisesRegex(ValueError,'FROZEN_RESOURCE_SHA_MISMATCH:full_plancost_yaml'):
                    self.check_algorithm('full_plancost',repo=repo_bad_yaml)

    def test_T08_duplicate_run_id_and_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            registry=Path(d)/'registry.json'; output=Path(d)/'run'
            reserve('79099','formal-test',output,registry)
            with self.assertRaisesRegex(ValueError,'RUN_ID_ALREADY_USED'):
                reserve('79099','formal-test2',Path(d)/'other',registry)
        p=subprocess.run(['bash',str(ROOT/'scripts/e2/run_ch2_formal_bookstore.sh'),'--preflight',
                          '--deployment',str(DEPLOYMENT),'--evidence','/home/robot/TAG_CH2_FORMAL_PREFLIGHT_20261212_79013',
                          '--run-id','79013','--algorithm','heuristic','--seed','42',
                          '--runtime-checkout','/home/robot/TAG_CH2_FORMAL_PREFLIGHT_RUNTIME_SOURCE_e2df993'],
                         cwd=ROOT,capture_output=True,text=True)
        self.assertNotEqual(p.returncode,0)
        self.assertIn('EVIDENCE_PATH_ALREADY_EXISTS',p.stderr)

    def test_T09_real_chain_no_gazebo_preflight(self):
        for rid,algorithm,budget,light in ((79013,'HEURISTIC_DP_ONLINE',0,False),(79015,'TWO_STAGE_OURS_ONLINE',3,True)):
            root=Path(f'/home/robot/TAG_CH2_FORMAL_PREFLIGHT_20261212_{rid}')
            forward=json.loads((root/'episode/preflight_forwarding_status.json').read_text())
            request=json.loads((root/'episode/episode_request.json').read_text())
            capture=json.loads((root/'outer_capture/runner_exit_status.json').read_text())
            self.assertEqual((forward['status'],forward['e1_invoked'],forward['observer_runtime_started']),('PASS',True,False))
            self.assertEqual((request['algorithm_id'],request['configuration']['query_budget']), (algorithm,budget))
            self.assertEqual((request['real_ros_start_count'],request['real_action_submission_count']),(0,0))
            self.assertEqual(request['status'],'PREFLIGHT_ONLY')
            self.assertIn('run_exit=0 remove_exit=0 absent_exit=1',(Path(str(root)+'.cleanup.txt')).read_text())
            self.assertEqual(json.loads((root/'episode/preflight_result.json').read_text())['preflight'],'PASS')
            self.assertEqual(json.loads((Path(str(root)+'.static_gate.json')).read_text())['lightweight'],light)
            self.assertEqual(json.loads((Path(str(root)+'.spawn_override_manifest.json')).read_text())['start_name'],'S1')
        future=Path('/home/robot/TAG_CH2_FORMAL_PREFLIGHT_UNAUTHORIZED_79999')
        self.assertFalse(future.exists())
        p=subprocess.run(['bash',str(ROOT/'scripts/e2/run_ch2_formal_bookstore.sh'),
                          '--real-execution-authorized','--deployment',str(DEPLOYMENT),
                          '--evidence',str(future),'--run-id','79999','--algorithm','ours',
                          '--seed','42','--start','S1','--endgame','off'],
                         cwd=ROOT,capture_output=True,text=True)
        self.assertNotEqual(p.returncode,0)
        self.assertNotIn('FORMAL_REFERENCE_NOT_ADMITTED',p.stderr)
        self.assertNotIn('FORMAL_EVIDENCE_GATE_NOT_IMPLEMENTED',p.stderr)
        self.assertFalse(future.exists())
        with tempfile.TemporaryDirectory() as d:
            fake_repo=Path(d); script=fake_repo/'scripts/e2/run_ch2_formal_bookstore.sh'
            script.parent.mkdir(parents=True); shutil.copyfile(ROOT/'scripts/e2/run_ch2_formal_bookstore.sh',script)
            shutil.copyfile(ROOT/'TAG_CH2_BOOKSTORE_S1_REFERENCE_MASK_V1.npz',fake_repo/'TAG_CH2_BOOKSTORE_S1_REFERENCE_MASK_V1.npz')
            qualified=json.loads((ROOT/'TAG_CH2_BOOKSTORE_S1_REFERENCE_REGION_V1.json').read_text())
            qualified['reference_admission']='PASS'  # adversarial forged metadata, never written to actual artifact
            (fake_repo/'TAG_CH2_BOOKSTORE_S1_REFERENCE_REGION_V1.json').write_text(json.dumps(qualified))
            p=subprocess.run(['bash',str(script),'--real-execution-authorized','--deployment',str(DEPLOYMENT),
                              '--evidence',str(fake_repo/'forbidden_run'),'--run-id','79999',
                              '--algorithm','ours','--seed','42'],capture_output=True,text=True)
            self.assertNotEqual(p.returncode,0)
            self.assertNotIn('FORMAL_EVIDENCE_GATE_NOT_IMPLEMENTED',p.stderr)
            self.assertFalse((fake_repo/'forbidden_run').exists())

    def test_T10_reference_repeatability(self):
        a,occ,inside,detail=generate(WORLD,STARTS,NAV)
        b,_,_,other=generate(WORLD,STARTS,NAV)
        self.assertTrue(np.array_equal(a,b))
        self.assertEqual((detail['reference_cells'],detail['reference_area_m2']),(39522,98.80500000000002))
        self.assertTrue(a.sum() < inside.sum())
        self.assertFalse(np.any(a & (occ!=0)))
        audit=Path('/home/robot/TAG_CH2_FORMAL_PREFLIGHT_RESOURCE_AUDIT.json')
        command=['python3','-m','scripts.e2.bookstore_coverage_reference','--world',str(WORLD),
                 '--starts',str(STARTS),'--navigation',str(NAV)]
        with tempfile.TemporaryDirectory() as d:
            prefix=Path(d)/'reference'; run=subprocess.run(command+['--output-prefix',str(prefix),
                '--deployed-audit',str(audit)],cwd=ROOT,capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertEqual(json.loads((Path(str(prefix)+'.json')).read_text())['live_deployed_collision_identity'],
                             'PASS_IMAGE_RESOURCE_SHA_MATCH')
            bad=json.loads(audit.read_text()); bad['world_sha256']='0'*64
            bad_path=Path(d)/'bad_audit.json'; bad_path.write_text(json.dumps(bad))
            run=subprocess.run(command+['--output-prefix',str(Path(d)/'rejected'),
                '--deployed-audit',str(bad_path)],cwd=ROOT,capture_output=True,text=True)
            self.assertNotEqual(run.returncode,0)
            self.assertIn('DEPLOYED_COLLISION_RESOURCE_MISMATCH',run.stderr)

    def test_T11_rigid_registration_and_counterexamples(self):
        a=np.array([[-6,-5],[-6,5],[6,-5],[6,5]],float)
        angle=.5; r=np.array([[math.cos(angle),-math.sin(angle)],[math.sin(angle),math.cos(angle)]])
        b=a@r.T+[3,-2]; regions=[0,1,2,3]
        self.assertEqual(registration_gate(a,b,r,[3,-2],regions),'PASS')
        self.assertEqual(registration_gate(a,b,np.diag([-1,1]),[3,-2],regions),'NOT_VERIFIED')
        self.assertEqual(registration_gate(a,b*1.1,r,[3,-2],regions),'NOT_VERIFIED')

    def test_T12_known_unknown_outside(self):
        mask=np.ones((2,2),bool); grid=np.array([[0,-1],[100,0]])
        result=coverage(mask,[0,0],(np.eye(2),[0,0]),grid,[0,0],.05,'PASS',reference_status='PASS')
        self.assertAlmostEqual(result['coverage'],.75)
        self.assertEqual(result['counts'],{'known_free':2,'known_occupied':1,'unknown':1,'outside_map':0})
        self.assertEqual(result['reference_free_marked_occupied'],1)
        result=coverage(mask,[0,0],(np.eye(2),[0,0]),grid[:1],[0,0],.05,'PASS',reference_status='PASS')
        self.assertEqual(result['counts']['outside_map'],2)

    def test_T13_rotated_grid_same_physical_coverage(self):
        mask=np.ones((2,2),bool); grid=np.array([[0,-1],[100,0]])
        a=coverage(mask,[0,0],(np.eye(2),[0,0]),grid,[0,0],.05,'PASS',reference_status='PASS')
        angle=.7; r=np.array([[math.cos(angle),-math.sin(angle)],[math.sin(angle),math.cos(angle)]])
        b=coverage(mask,[0,0],(r,[1,2]),grid,[1,2],.05,'PASS',grid_yaw=angle,reference_status='PASS')
        self.assertEqual(a['counts'],b['counts'])

    def test_T14_missing_or_failed_registration(self):
        mask=np.ones((2,2),bool); grid=np.zeros((2,2),int)
        self.assertEqual(coverage(mask,[0,0],None,grid,[0,0],.05,'PASS',reference_status='PASS')['status'],'NOT_VERIFIED')
        self.assertEqual(coverage(mask,[0,0],(np.eye(2),[0,0]),grid,[0,0],.05,'NOT_VERIFIED',reference_status='PASS')['status'],'NOT_VERIFIED')
        self.assertEqual(coverage(np.zeros((2,2),bool),[0,0],(np.eye(2),[0,0]),grid,[0,0],.05,'PASS',reference_status='PASS')['status'],'NOT_VERIFIED')
        self.assertEqual(coverage(mask,[0,0],(np.eye(2),[0,0]),grid,[0,0],.05,'PASS')['status'],'NOT_VERIFIED')

    def test_T15_navigation_terminal_classification(self):
        self.assertEqual(classify(4,''),'NAVIGATION_SUCCEEDED')
        self.assertEqual(classify(5,'considered complete by goal_preemption_complete_if_within_m'),'EXPLORER_DISTANCE_COMPLETION')
        self.assertEqual(classify(5,'RESELECTION'),'PREEMPTED_FOR_RESELECTION')
        self.assertEqual(classify(6,''),'NAVIGATION_ABORTED')
        self.assertNotEqual(classify(5,''),'NAVIGATION_SUCCEEDED')


if __name__=='__main__': unittest.main(verbosity=2)
