import contextlib, io, json, os, re, shutil, tempfile, unittest
from pathlib import Path
from scripts.e2 import v635_batch as b
from scripts.e2.v635.outcome import return_chain, check_loss

class ScientificLoss(unittest.TestCase):
    def test_sequence(self):
        old=Path.cwd()
        try:
            os.chdir(b.WORK)
            results=[]
            delays=[]
            with contextlib.redirect_stdout(io.StringIO()):
                b.sequence([b.row_for(62),b.row_for(5)],
                           lambda r: results.append(b.review(r)['episode_status']),delays.append)
            self.assertEqual(results,['TIME_LIMIT_REACHED','SUCCESS'])
            self.assertEqual(delays,[20])
        finally:
            os.chdir(old)

    def test_conflicts(self):
        r=b.row_for(62)
        with tempfile.TemporaryDirectory() as d:
            e=Path(d)/'episode'
            src=Path(r['evidence_path'])/'episode'
            for f in ('frontier_explorer.log','metrics/episode_boundary_events.jsonl','runtime_stop_trigger.json',
                      'runtime_stop_timeline.json','decision_navigation_closure_summary.json','runner_invocation_status.json',
                      'metric_finalization_status.json','metrics/full_map_artifacts/artifact_manifest.json',
                      'metrics/full_map_artifacts/numeric_tf_samples.json','gazebo_initial_entity_pose.json',
                      'nav_diagnostic/observer_status.json','metrics/episode_timeseries.csv'):
                (e/f).parent.mkdir(parents=True,exist_ok=True)
                shutil.copy(src/f,e/f)
            code=(b.TOOLS/'formal.py').read_text().split("log=(e/'frontier_explorer.log').read_text()")[1]
            log=(e/'frontier_explorer.log').read_text()
            env=dict(log=log,r=r,e=e,json=json,re=re)
            exec(code,env)
            self.assertEqual(env['failure'],'TIME_LIMIT_REACHED')
            for bad in (log.replace('terminal_status=5','terminal_status=9',1),
                        log.replace('terminal_status=5','missing',1),log+' SAFETY_BLOCKED'):
                with self.assertRaises(AssertionError):
                    exec(code,dict(env,log=bad))
            f=e/'runtime_stop_timeline.json'
            t=b.read(f)
            t['events']+= [v for v in t['events'] if v['kind']=='START_RESPONSE']
            f.write_text(json.dumps(t))
            with self.assertRaises(ValueError):
                exec(code,env)
            adm=b.read(src/'metrics/episode_metric_admission.json')
            def verify():
                check_loss(e,'TIME_LIMIT_REACHED',adm,adm['cleanup_validation']['parsed']['fields'])
            verify()
            cv=adm['cleanup_validation']
            for obj,key,bad in [(cv,'process_cleanup_pass',False),(cv['parsed']['fields'],'oracle_before','BUSY')]:
                original=obj[key]
                obj[key]=bad
                with self.assertRaises(AssertionError):
                    verify()
                obj[key]=original
            for path,key,value in [('nav_diagnostic/observer_status.json','truncated',True),
                                   ('runner_invocation_status.json','timeout_triggered',True),
                                   ('metrics/full_map_artifacts/artifact_manifest.json','missing_snapshots',['cleanup_final'])]:
                f=e/path
                f.write_text(json.dumps(dict(b.read(f),**{key:value})))
                with self.assertRaises(AssertionError):
                    verify()
                shutil.copy(src/path,f)

    def test_return(self):
        terms=[(str(i),'6',str(i)*32) for i in range(1,4)]
        attempts=[dict(accepted=True,terminal_records=[u],dispatch_id=i,terminal_status=6,
                       terminal_goal_uuid=u,goal_uuid=u,attempt_succeeded=False) for i,s,u in terms]
        return_chain(attempts,terms)
        for bad in [attempts[:-1],attempts[:2]+[dict(attempts[-1],terminal_status=5)],
                    attempts[:2]+[dict(attempts[-1],terminal_goal_uuid='unknown')]]:
            with self.assertRaises(AssertionError):
                return_chain(bad,terms)

    def test_budget(self):
        from scripts.e2.v635.outcome import verify_budget
        e=Path(b.row_for(86)['evidence_path'])/'episode'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for f in [*e.glob('decision_*.json'),e/'prestart_parameter_readback.json']:
                shutil.copy(f,root)
            verify_budget(root)
            f=root/'decision_30.json'
            for key,value in [('candidate_count',3),('submission_uncertain_query_count',1),
                              ('episode_cumulative_query_count',440),('reason','RESOURCE_EXHAUSTED')]:
                f.write_text(json.dumps(dict(b.read(e/f.name),**{key:value})))
                with self.assertRaises(AssertionError):
                    verify_budget(root)

    def test_early_invalidation(self):
        from scripts.e2.v635.outcome import verify_budget
        e=Path(b.row_for(27)['evidence_path'])/'episode'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for f in [*e.glob('decision_*.json'),e/'prestart_parameter_readback.json']:
                shutil.copy(f,root)
            verify_budget(root)
            f=root/'decision_2.json'
            for key,value in [('attempted_query_count',1),('submitted_queries',1),('reason','UNKNOWN')]:
                f.write_text(json.dumps(dict(b.read(e/f.name),**{key:value})))
                with self.assertRaises(AssertionError):
                    verify_budget(root)

    def test_readiness_recovery(self):
        from scripts.c4.check_and_reserve_run_identity import prestart_evidence
        r=b.row_for(29)
        src=Path(r['evidence_path'])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/src.name
            shutil.copytree(src,root)
            for f in src.parent.glob(src.name+'.*'):
                if f.is_file():
                    shutil.copy(f,tmp)
            self.assertEqual(prestart_evidence(r,root)['run_id'],635029)
            self.assertEqual(b.recovery_for(29)['formal_run_id'],635089)
            e=root/'episode'
            for file,x,y in [('metrics/episode_boundary_events.jsonl','','{}'),
                             ('runtime_stop_timeline.json','SESSION_STARTED','START_RESPONSE'),
                             ('benchmark.log','/get_state','/change_state'),
                             ('process_cleanup_summary.txt','NOT_SENT','SEND_ATTEMPTED'),
                             ('oracle_cleanup_status.json','false','true')]:
                f=e/file
                old=f.read_text()
                f.write_text(old.replace(x,y))
                with self.assertRaises(ValueError):
                    prestart_evidence(r,root)
                f.write_text(old)
            (e/'explorer_start.log').touch()
            with self.assertRaises(ValueError):
                prestart_evidence(r,root)

    def test_controller_interval(self):
        from scripts.e2.v635.outcome import navigation_diagnostics
        e=Path(b.row_for(30)['evidence_path'])/'episode'
        raw=(e/'benchmark.log').read_text().splitlines()
        explorer=(e/'frontier_explorer.log').read_text()
        msg,=[x for x in raw if 'Failed to make progress' in x]
        outside=re.sub(r'\[\d+\.\d+\]','[1.0]',msg)
        other=msg.replace('Failed to make progress','unexpected fault')
        after=navigation_diagnostics([msg,outside,other],explorer)
        self.assertTrue(after[0].startswith('NAV_NO_PROGRESS '))
        self.assertEqual(after[1:],[outside,other])
        self.assertEqual(navigation_diagnostics([msg],''),[msg])
