import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts.c4.check_and_reserve_run_identity import reserve
from scripts.e2.formal_slot import row_for, verify_binding, check_host
from scripts.e2.test_formal_slot import identity
from scripts.e2.read_gazebo_entity_pose import latest_entity_document, extract_pose

PARENT = Path(row_for(15)['evidence_path'])


class Pose(unittest.TestCase):
    def setUp(self):
        self.raw=(PARENT/'episode/gazebo_initial_entity_pose.json.raw_first.jsonstream').read_text()
        self.doc=json.loads(self.raw)

    def stamp(self,value):
        self.doc['header']['stamp']=value
        return json.dumps(self.doc)

    def test_original_and_omissions(self):
        self.assertEqual(latest_entity_document(self.raw,'mogi_bot')[0],29_000_000_000)
        for stamp,ns in [({'sec':29},29_000_000_000),({'nsec':'7'},7),
                         ({'sec':'0','nsec':1},1),({'sec':29,'nsec':0},29_000_000_000)]:
            value,doc,count=latest_entity_document(self.stamp(stamp),'mogi_bot')
            self.assertEqual((value,count),(ns,1))
            parsed=extract_pose(doc,'mogi_bot')['gazebo_stamp']
            self.assertEqual(int(parsed['sec'])*10**9+int(parsed['nsec']),ns)

    def test_invalid(self):
        for stamp in [None,[],{}, {'sec':0},{'nsec':0},{'sec':2**63},{'nsec':10**9}]+[
            {k:v,'nsec' if k=='sec' else 'sec':1} for k in ('sec','nsec')
            for v in (True,False,1.5,-1,'-1','1.0',' 1','1e2',None,'')]:
            with self.subTest(stamp=stamp),self.assertRaisesRegex(ValueError,'STAMP_INVALID'):
                latest_entity_document(self.stamp(stamp),'mogi_bot')

    def test_order(self):
        for raw in (self.raw+self.raw,self.raw+self.stamp({'nsec':5})):
            with self.assertRaisesRegex(ValueError,'AMBIGUOUS|STALE'):
                latest_entity_document(raw,'mogi_bot')
        for stamp in (29_000_000_000,30_000_000_000):
            with self.assertRaisesRegex(ValueError,'STALE'):
                latest_entity_document(self.raw,'mogi_bot',stamp)


class Recovery(unittest.TestCase):
    def test_binding(self):
        row=row_for(61)
        old=row_for(15)
        for k in ('plan_key','strategy','algorithm_id','seed','block_id','start_pose_world','repetition','method'):
            self.assertEqual(row[k],old[k])
        check_host(61,*[str(row[k]) for k in ('scene_id','start_alias','algorithm_cli','formal_run_id',
                                             'seed','repetition','plan_key','evidence_path')])
        verify_binding(61,identity(row),output='/evidence_parent/B1-R1_A_635061/episode')
        with self.assertRaisesRegex(ValueError,'SLOT_IDENTITY_MISMATCH'):
            verify_binding(61,identity(old))

    def test_registry(self):
        row=row_for(61)
        parent=json.loads(PARENT.with_suffix('.identity.json').read_text())['entry']
        with tempfile.TemporaryDirectory() as tmp:
            reg=Path(tmp)/'registry.json'
            def run():
                return reserve('635061',row['episode_id'],Path(row['evidence_path']),reg,identity(row))
            template=json.loads((Path.home()/'TAG_CH2_RUN_ID_REGISTRY.json').read_text())
            for prior in [[],[dict(parent,identity_sha256='x')],[parent,dict(parent,run_id=12345)]]:
                reg.write_text(json.dumps(dict(template,reservations=prior)))
                with self.assertRaisesRegex(ValueError,'RECOVERY_PARENT_MISMATCH'):
                    run()
            reg.write_text(json.dumps(dict(template,reservations=[parent])))
            original=Path.read_bytes
            def corrupt(path):
                return b'corrupt' if path==PARENT.with_suffix('.identity.json') else original(path)
            with patch.object(Path,'read_bytes',corrupt),self.assertRaisesRegex(ValueError,'RECOVERY_EVIDENCE_CHANGED'):
                run()
            self.assertEqual(run()['recovery_of'],635015)
            self.assertEqual(json.loads(reg.read_bytes())['reservations'][0],parent)
            with self.assertRaisesRegex(ValueError,'RUN_ID_ALREADY_USED'):
                run()
