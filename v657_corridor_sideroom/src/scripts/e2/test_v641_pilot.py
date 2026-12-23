"""No registry writes or simulator. Run from the Algorithm checkout."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts.e2.v641_pilot import reference, REFERENCES, MODE
from scripts.e2.formal_seed import seed_identity
from scripts.e2.validate_ch2_formal_bookstore import git_head, validate
from scripts.e2.multistart_contract import bind_episode_identity, identity_contract_error
from scripts.e2.formal_slot import row_for


class Pilot(unittest.TestCase):
    def test_binding(self):
        repo = Path(__file__).resolve().parents[2]
        explorer = repo.parent / 'frontier_exploration_ros2'
        for run, slot in REFERENCES.items():
            r = row_for(slot)
            scene, alias, rep, seed = (r[k] for k in ('scene_id','start_alias','repetition','seed'))
            self.assertEqual(reference(run,scene,alias,rep,seed),slot)
            with self.assertRaisesRegex(ValueError,'V641_PAIR'):
                reference(run,scene,alias,rep,seed+1)
            world = repo.parent / 'autonomous-exploration-demo-benchmark/simulation/worlds'/scene/(scene+'.world')
            def gate():
                return validate(repo,explorer,world,'full_plancost_da_direction',MODE,
                                git_head(repo),git_head(explorer),str(seed),r['start_name'],
                                scene=scene,repetition=rep)
            base = gate()
            self.assertEqual(base['plan_key'],r['plan_key'])
            self.assertEqual(sum(base['expected_parameter_counts'].values()),86)
            with patch.dict(os.environ,TAG_CH2_V641_REFERENCE=str(slot)):
                p = gate()
                self.assertNotEqual(p['plan_key'],r['plan_key'])
                self.assertEqual(sum(p['expected_parameter_counts'].values()),88)
                row = seed_identity(slot)
                self.assertEqual(Path(row['evidence_path']).name,str(run))
                i = bind_episode_identity(p['start_identity'],algorithm_id=MODE,strategy=MODE,
                    repetition=rep,seed=seed,plan_key=p['plan_key'],episode_id=row['episode_id'],
                    run_id=run,evidence_path=Path(row['evidence_path']))
                self.assertIsNone(identity_contract_error(i))
                i['plan_key']=r['plan_key']
                self.assertEqual(identity_contract_error(i),'IDENTITY_PLAN_KEY_MISMATCH')
                with patch.dict(os.environ,TAG_CH2_FORMAL_SLOT='12'):
                    with self.assertRaisesRegex(ValueError,'V641_SEED_CONFLICT'):
                        seed_identity(slot)
