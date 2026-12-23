#!/usr/bin/env python3
"""Synthetic inputs into production parameter/metric/monitor/cleanup paths."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'scripts/e1'), str(ROOT/'scripts/e2')]
from prestart_parameter_gate import expected_parameters, compare_parameters
from collect_episode_metrics import EpisodeMetricAccumulator
from finalize_episode_metrics import validate_raw_boundary_events
from analyze_e1_runtime import analyze
from analyze_ours_endgame_pilot import bind_evaluation_maps
from test_episode_metric_boundary import event
import test_runner_exit_diagnostics as cleanup_tests

class EndgameWorkflow(unittest.TestCase):
    def test_parameter_values_and_negative_mode_and_threshold(self):
        specs = expected_parameters('TWO_STAGE_OURS_ONLINE', ROOT/'scripts/e2/config/tag_ch2_online_explorer_ours_endgame.yaml',
            ROOT/'scripts/e2/e2_pilot_configuration.json', 'a'*40,'e','/tmp/e',True,True,'active')
        params = specs['/frontier_explorer']; values = {p.name:p.value for p in params}
        self.assertEqual(values['ours_endgame_policy_mode'],'active')
        self.assertEqual(values['ours_endgame_progress_window_s'],30.0)
        self.assertEqual(values['ours_endgame_max_unknown_m2'],2.0)
        actual = {p.name:(p.ros_type,p.value) for p in params}
        for key,bad in [('ours_endgame_policy_mode','off'),('ours_endgame_max_unknown_m2',200.0)]:
            altered = dict(actual); altered[key] = (actual[key][0],bad)
            self.assertTrue(any(x['status']!='PASS' and x['name']==key for x in compare_parameters(params,altered)))
        for mode in ['ORIGINAL_MRTSP','HEURISTIC_DP_ONLINE']:
            cfg = 'original_mrtsp_explorer.yaml' if mode=='ORIGINAL_MRTSP' else 'tag_ch2_online_explorer_heuristic.yaml'
            with self.assertRaisesRegex(ValueError,'OURS_ENDGAME_OURS_ONLY'):
                expected_parameters(mode,ROOT/'scripts/e2/config'/cfg,ROOT/'scripts/e2/e2_pilot_configuration.json','a'*40,'e','/tmp/e',False,False,'active')
        online = {p.name:p.value for p in specs['/tag_ch2_online_decision_node']}
        self.assertEqual((online['query_budget'],online['dp_budget'],online['max_refreezes']),(3,32,0))
        self.assertTrue(online['lightweight_raw_cost_currency_enabled'])

    def test_distinct_boundary_preserves_metrics_and_rejects_conflict(self):
        acc=EpisodeMetricAccumulator('e')
        for i in range(1,81): acc.add_odom(i*500000000,i*0.1,0,'odom')
        rows=[event('e',1,'EXPLORATION_STARTED',1),event('e',2,'OURS_SATISFICING_STOP',10),
              event('e',3,'RETURN_SUCCEEDED',15,dispatch_id=2,goal_uuid='a'*32,terminal_status=4)]
        for row in rows: self.assertTrue(acc.add_event_json(row))
        result=acc.interval_metrics(); self.assertEqual(result['measurement_status'],'PASS')
        self.assertEqual(result['exploration_end_event'],'OURS_SATISFICING_STOP')
        self.assertAlmostEqual(result['explore_time_s'],9)
        self.assertFalse(acc.add_event_json(event('e',4,'FRONTIER_EXHAUSTED',16)))
        self.assertEqual(acc.rejections[-1]['reason'],'CONFLICTING_EXPLORATION_END')
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'events.jsonl'; p.write_text('\n'.join(rows)+'\n')
            self.assertEqual(validate_raw_boundary_events(p,'e')[1],[])
            altered=json.loads(rows[-1]); altered['terminal_status']=6
            p.write_text('\n'.join(rows[:2]+[json.dumps(altered)]))
            self.assertIn('RAW_RETURN_TERMINAL_INVALID',validate_raw_boundary_events(p,'e')[1])

    def test_raw_event_analyzer_monitor_and_production_cleanup(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); boundary=event('completion-test',2,'OURS_SATISFICING_STOP',10)
            log=('CONTROL_STATE {"state":"running","reason":"start"}\n'
                 'Published episode boundary event: '+boundary+'\n'
                 'Exploration finished, returning to start pose\n'
                 'dispatch_id=2 NavigateToPose goal accepted goal_uuid='+'a'*32+'\n'
                 'Return-to-start goal accepted\nReturned to start pose\n'
                 'dispatch_id=2 NavigateToPose terminal_status=4 goal_uuid='+'a'*32+'\n')
            (root/'frontier_explorer.log').write_text(log)
            summary=analyze(root,expected_run_id='completion-test')
            self.assertTrue(summary['episode_completion']['episode_complete'])
            self.assertFalse(summary['episode_completion']['frontier_exhausted'])
            self.assertFalse(analyze(root,expected_run_id='wrong')['episode_completion']['episode_complete'])
            p=subprocess.run([sys.executable,str(ROOT/'scripts/e1/monitor_e1_runtime.py'),
                '--evidence-root',d,'--duration-s','2','--pid',str(os.getpid()),'--output',str(root/'summary.json'),
                '--mode','EXPERIMENT_MODE','--run-id','completion-test'],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
            trigger=json.loads((root/'runtime_stop_trigger.json').read_text())
            self.assertEqual(trigger['reason'],'OURS_SATISFICING_STOP')
            self.assertTrue(trigger['episode_complete'])
            checker=cleanup_tests.RunnerExitDiagnostics()
            cleanup=checker.run_completion_cleanup_case(reason=trigger['reason'],trigger=trigger,closure=summary,expected='true')
            self.assertIn('application_stop=CONFIRMED',cleanup)
            self.assertIn('exploration_termination=OURS_SATISFICING_STOP',cleanup)
            (root/'frontier_explorer.log').write_text(log.replace('terminal_status=4','terminal_status=6'))
            self.assertFalse(analyze(root,expected_run_id='completion-test')['episode_completion']['episode_complete'])

    def test_frozen_map_binding_rejects_other_content_identity(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            raw=dict(stamp_ns=10,width=2,height=2,resolution=0.1,frame_id='map',origin_x=1,origin_y=2,data=[0,-1,100,0])
            record=dict(frozen_map_file='ours_endgame_map_1.json',map_stamp_ns=10,map_width=2,map_height=2,
                resolution_m=0.1,global_frame='map',map_origin_x=1,map_origin_y=2,map_generation=1)
            p=root/record['frozen_map_file'];p.write_text(json.dumps(raw))
            self.assertEqual(bind_evaluation_maps(root,[record])[0]['status'],'PASS')
            for key,bad in [('stamp_ns',11),('origin_x',9),('data',[0])]:
                altered=dict(raw);altered[key]=bad;p.write_text(json.dumps(altered))
                self.assertEqual(bind_evaluation_maps(root,[record])[0]['status'],'FAIL')

    def test_e2_rejects_wrong_modes_before_creating_episode(self):
        for mode in ['ORIGINAL_MRTSP','HEURISTIC_DP_ONLINE']:
            with tempfile.TemporaryDirectory() as d:
                out=Path(d)/'episode'
                p=subprocess.run(['bash',str(ROOT/'scripts/e2/run_e2_experiment.sh'),'--preflight',
                    '--ours-endgame-policy-mode','active','--algorithm-id',mode,'--output',str(out)],cwd=ROOT,capture_output=True,text=True)
                self.assertEqual(p.returncode,2)
                self.assertIn('OURS_ENDGAME_OURS_ONLY',p.stderr); self.assertFalse(out.exists())
                p=subprocess.run(['bash',str(ROOT/'scripts/e1/run_e1_online.sh'),'--preflight',
                    '--ours-endgame-policy-mode','active','--algorithm-id',mode] +
                    (['--skip-tag-ch2'] if mode=='ORIGINAL_MRTSP' else []), cwd=ROOT,capture_output=True,text=True)
                self.assertEqual(p.returncode,2); self.assertIn('OURS_ENDGAME_OURS_ONLY',p.stderr)

if __name__=='__main__': unittest.main(verbosity=2)
