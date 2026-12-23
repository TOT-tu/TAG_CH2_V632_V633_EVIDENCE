"""Offline synthetic slot fixtures. Copy captured inputs, never edit a run or reserve a slot."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from scripts.e2.formal_landmarks import compare
from scripts.e2.formal_slot import row_for
from scripts.e2.test_formal_slot import identity
from scripts.e2.tag_ch2_simple_map_coverage_evaluator import evaluate_episode


class Coverage(unittest.TestCase):
    def test_sparse_or_collinear(self):
        points = np.array([[i*3.,0.] for i in range(5)])
        wall = np.repeat(points,6,axis=0)
        for data in (wall, wall[:0], wall+10.):
            self.assertEqual(compare(wall,points,data)['status'],'NOT_VERIFIED')

    @unittest.skipUnless(os.environ.get('V634A_INPUT'),'requires archived engineering inputs')
    def test_replay(self):
        for slot, name in ((12,'B1J_87071'),(16,'C1J_87072')):
            r = row_for(slot)
            src = Path(os.environ['V634A_INPUT'])/name/'episode'
            def evaluate(p):
                return evaluate_episode(p,scene=r['scene_id'],start=r['start_name'])
            self.assertEqual(evaluate(src)['formal_coverage_qualification'],'NOT_VERIFIED')
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp)/'episode'
                dest.mkdir()
                m = dest/'metrics/full_map_artifacts'
                shutil.copytree(src/'metrics/full_map_artifacts',m)
                def change(file, **data):
                    value=json.loads(file.read_bytes()) if file.exists() else {}
                    value.update(data)
                    file.write_text(json.dumps(value))
                    return value
                ident=identity(r)
                change(dest/'identity_manifest.json',**ident)
                req=json.loads((src/'episode_request.json').read_bytes())
                req.update(episode_id=r['episode_id'],identity_sha256=ident['identity_sha256'],
                           formal_slot=slot,execution_class='NORMAL',engineering_pilot=False,
                           formal_episode_admission='UNDECIDED',coverage_threshold_pct=80,
                           seed_recorded=r['seed'],plan_key=r['plan_key'])
                request=dest/'episode_request.json'
                change(request,**req)
                pose=dest/'gazebo_initial_entity_pose.json'
                shutil.copy(src/pose.name,pose)
                original=change(pose,episode_id=r['episode_id'])
                change(m/'numeric_tf_samples.json',run_id=r['episode_id'])
                manifest=change(m/'artifact_manifest.json',run_id=r['episode_id'])
                source=manifest['source_identity']
                source['episode_request_sha256']=hashlib.sha256(request.read_bytes()).hexdigest()
                change(m/'artifact_manifest.json',source_identity=source)
                for frame in manifest['files']:
                    change(m/frame['metadata'],run_id=r['episode_id'],source_identity=source)
                scene=r['scene_id']
                cmd=f"ruby /usr/bin/gz sim /opt/benchmark_ws/simulation/worlds/{scene}/{scene}.world -r -v -v1 --seed {r['seed']} --force-version 8"
                change(dest/'gazebo_seed.json',episode_id=r['episode_id'],pid=123,cmd=[cmd])
                (dest/'benchmark.log').write_text('[gazebo-1]: process started with pid [123]')
                with self.assertRaisesRegex(ValueError,'FORMAL_REQUEST_MISMATCH'):
                    evaluate(dest)
                resolve=Path.resolve
                with patch.object(Path,'resolve',lambda p: Path(r['evidence_path']) if p==dest.parent else resolve(p)):
                    result=evaluate(dest)
                    print(name,result['landmarks']['accepted'],result['landmarks']['max_triangle_area_m2'])
                    self.assertEqual(result['formal_coverage_qualification'],'FIXED_ROI_METRIC_QUALIFIED')
                    change(pose,yaw_rad=original['yaw_rad']+3.14)
                    with self.assertRaisesRegex(ValueError,'FORMAL_POSE_MISMATCH'):
                        evaluate(dest)
                    change(pose,**original)
                    tf=change(m/'numeric_tf_samples.json')
                    tf['samples']['exploration_start']['map_to_odom']['translation_xyz'][0]+=3.
                    change(m/'numeric_tf_samples.json',**tf)
                    self.assertEqual(evaluate(dest)['formal_coverage_qualification'],'NOT_VERIFIED')
                    change(m/'exploration_end.json',data_sha256='invalid')
                    with self.assertRaisesRegex(ValueError,'MAP_ARTIFACT_INVALID'):
                        evaluate(dest)
                    change(m/'exploration_end.json',data_sha256=json.loads((src/'metrics/full_map_artifacts/exploration_end.json').read_bytes())['data_sha256'],run_id='wrong')
                    with self.assertRaisesRegex(ValueError,'FORMAL_FRAME_MISMATCH'):
                        evaluate(dest)
