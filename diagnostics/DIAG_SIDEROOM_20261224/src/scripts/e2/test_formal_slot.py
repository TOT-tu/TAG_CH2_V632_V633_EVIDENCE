import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.e2.formal_slot import ROOT, row_for, check_host, verify_binding
from scripts.e2.multistart_contract import resolve_scene_start, bind_episode_identity, canonical_sha256


def identity(row):
    return bind_episode_identity(resolve_scene_start(ROOT, row['scene_id'], row['start_alias']),
        algorithm_id=row['algorithm_id'], strategy=row['strategy'], repetition=row['repetition'],
        seed=row['seed'], plan_key=row['plan_key'], episode_id=row['episode_id'],
        run_id=row['formal_run_id'], evidence_path=Path(row['evidence_path']))


class SlotTest(unittest.TestCase):
    def test_all(self):
        for i in range(1,61):
            row = row_for(i)
            args = [str(row[k]) for k in ('scene_id','start_alias','algorithm_cli','formal_run_id',
                                           'seed','repetition','plan_key','evidence_path')]
            check_host(i,*args)
            for k in range(len(args)):
                bad = args.copy()
                bad[k] += '1'
                with self.assertRaisesRegex(ValueError,'ARGUMENT_MISMATCH'):
                    check_host(i,*bad)
            value = identity(row)
            self.assertEqual(verify_binding(i,value),row)
            value.pop('identity_sha256')
            value['run_id'] += 1
            value['identity_sha256'] = canonical_sha256(value)
            with self.assertRaisesRegex(ValueError,'SLOT_IDENTITY_MISMATCH'):
                verify_binding(i,value)

    @unittest.skipUnless(os.getenv('V634A_ISOLATED') == '1','isolated Jazzy')
    def test_chain(self):
        from scripts.e2.test_v6_9_multistart_offline import _fake_deployment, _temp_git_snapshot, EXPLORER, git_head
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            repo = folder/'repo'
            sha = _temp_git_snapshot(repo)
            target = repo/'docs/chapter2/v634/plan.jsonl'
            target.parent.mkdir(parents=True)
            target.write_bytes((ROOT/'docs/chapter2/v634/plan.jsonl').read_bytes())
            exp = git_head(EXPLORER)
            manifest = _fake_deployment(folder,sha,exp)
            env = dict(os.environ,TAG_CH2_ALGORITHM_CHECKOUT=str(repo),TAG_CH2_SOURCE_CHECKOUT=str(EXPLORER))
            for i in [*range(1,36),61,62,86,89,59,60,119]:
                row = row_for(i)
                output = folder/str(i)
                path = folder/'identity.json'
                path.write_text(json.dumps(identity(row)))
                cmd = ['bash','scripts/e2/run_e2_experiment.sh','--preflight','--formal-slot',str(i),
                       '--repetition',str(row['repetition']),
                       '--episode-id',row['episode_id'],'--algorithm-id',row['algorithm_id'],
                       '--start-name',row['start_name'],'--start-alias',row['start_alias'],
                       '--scene',row['scene_id'],'--scene-sha',row['world_sha256'],
                       '--output',str(output),'--seed',str(row['seed']),'--plan-key',row['plan_key'],
                       '--configuration','scripts/e2/e2_pilot_configuration.json',
                       '--deployment-manifest',str(manifest),'--source-revision',exp,
                       '--enable-nav-stall-observer','--nav-stall-observer-config',
                       'scripts/e2/nav_stall_observer_bookstore_velocity_v1.json',
                       '--identity-manifest',str(path),'--lifecycle-gate-mode','persistent']
                proc = subprocess.run(cmd,cwd=repo,env=env,capture_output=True,text=True)
                self.assertEqual(proc.returncode,0,proc.stderr+proc.stdout[-400:])
                request=json.loads((output/'episode_request.json').read_text())
                self.assertEqual(request['formal_slot'],i)
                self.assertFalse(request['engineering_pilot'])
                self.assertEqual(request['formal_episode_admission'],'UNDECIDED')
                self.assertEqual(json.loads((output/'preflight_forwarding_status.json').read_text())['status'],'PASS')
                self.assertIn('--require-full-map-tf-collector',json.loads((output/'runner_invocation_argv.json').read_text())['argv'])
                print(i,row['start_alias'],row['method'],'E2 E1 PASS',flush=True)
            from scripts.e2.v641_pilot import REFERENCES
            from scripts.e2.formal_seed import seed_identity
            for run, slot in REFERENCES.items():
                env['TAG_CH2_V641_REFERENCE'] = str(slot)
                from unittest.mock import patch
                with patch.dict(os.environ, TAG_CH2_V641_REFERENCE=str(slot)):
                    row = seed_identity(slot)
                row.update(formal_run_id=run, plan_key=canonical_sha256(['V641_RECOVERY_641002' if run==641006 else 'V641_PILOT',row['plan_key']]))
                output = folder/str(run)
                path.write_text(json.dumps(identity(row)))
                args = ['bash','scripts/e2/run_e2_experiment.sh','--preflight','--engineering-pilot',
                        '--repetition',str(row['repetition']), '--episode-id',row['episode_id'],
                        '--algorithm-id',row['algorithm_id'],'--start-name',row['start_name'],
                        '--start-alias',row['start_alias'],'--scene',row['scene_id'],
                        '--scene-sha',row['world_sha256'],'--output',str(output),
                        '--seed',str(row['seed']),'--plan-key',row['plan_key'],
                        *cmd[cmd.index('--configuration'):]]
                proc = subprocess.run(args,cwd=repo,env=env,capture_output=True,text=True)
                self.assertEqual(proc.returncode,0,proc.stderr+proc.stdout[-400:])
                req = json.loads((output/'episode_request.json').read_text())
                self.assertTrue(req['engineering_pilot'])
                self.assertEqual(req['formal_episode_admission'],'NOT_ADMITTED')
                self.assertNotIn('formal_slot',req)
                argv = json.loads((output/'runner_invocation_argv.json').read_text())['argv']
                self.assertEqual(argv[argv.index('--planning-horizon')+1],'4')
                self.assertIn('--engineering-pilot',argv)
                print(run,'pilot E2 E1 PASS',flush=True)
