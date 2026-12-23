"""Contract counterexamples executed against production gate/finalizer code."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess

from experiment1_capture_chain import load_config
from experiment1_real_runner import finalize_staged_capture, execute_real_capture, build_parser
from s1_return_contract import explorer_overrides, return_readback, terminal_contract
from s1_staged_capture import select_staged_v2, canonical_configuration_id, validate_s1_config

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'scripts/experiment1/config/experiment1_s1_staged_capture_v2.json'
UUID = 'a' * 32
LOG = ('Exploration finished, returning to start pose: (0, 0)\n'
       f'TAG_CH2 dispatch_id=2 NavigateToPose goal accepted goal_uuid={UUID}\n'
       f'TAG_CH2 dispatch_id=2 NavigateToPose terminal_status=4 goal_uuid={UUID}\n')


def summary():
    return dict(episode_id='current', explorer_start_requested_monotonic_ns='100',
                stop_requested_at_steady_ns='400', stop_status='PASS',
                goal_states={UUID:4},
                active_nonterminal_goals_after_stop={}, capture_observations={
                    'episode_boundary_events': [
                        dict(episode_id='current', event='FRONTIER_EXHAUSTED', received_steady_ns='200'),
                        dict(episode_id='current', event='RETURN_SUCCEEDED', received_steady_ns='300',
                             terminal_status=4, dispatch_id=2, goal_uuid=UUID)]})


class ReturnV2(unittest.TestCase):
    def test_v2_delegate_enters_actual_c1_parser_without_creating_ros(self):
        from run_c4_1_c1_real_capture import build_parser as c1_parser, validate_args
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            args=build_parser().parse_args(['--scene','corridor','--config',str(CONFIG),
                '--real-execution-authorized','--attempt-root',str(root/'attempt'),
                '--reservation-root',str(root/'reservation'),'--run-identity-registry',str(root/'registry.json'),
                '--run-id','999401','--episode-id','test-v2-delegate',
                '--explorer-executable','/bin/true','--control-executable','/bin/true',
                '--explorer-params-file','/etc/hosts','--benchmark-launch-script','/bin/true'])
            calls=[]
            def child(command,**kwargs):
                parsed=c1_parser().parse_args(command[2:]);validate_args(parsed)
                self.assertTrue(parsed.s1_staged_mode)
                self.assertEqual(parsed.capture_configuration,CONFIG)
                self.assertEqual(parsed.max_navigate_goals,30)
                calls.append(command)
                return subprocess.CompletedProcess(command,23)
            # External deployment probing is mocked only to exercise delegation;
            # this test makes no claim of real deployment qualification.
            with patch('experiment1_real_runner.runtime_identity_preflight',return_value={'status':'PASS'}):
                result=execute_real_capture(args,load_config(CONFIG),child)
            self.assertEqual(len(calls),1)
            self.assertEqual(result['returncode'],23)
            self.assertEqual(result['gazebo_starts'],0)
            self.assertFalse((root/'attempt').exists())

    def test_gate_parameter_types_and_launch_binding(self):
        c = load_config(CONFIG)
        p = c['runtime_parameter_contract']['frontier_explorer']
        self.assertEqual(return_readback(p, c)['status'], 'PASS')
        self.assertIn('return_to_start_on_complete:=true', explorer_overrides(c))
        for v in [False, None, 1, 'true']:
            altered = {**p, 'return_to_start_on_complete': v}
            self.assertEqual(return_readback(altered, c)['status'], 'RETURN_CONFIGURATION_GATE_FAIL')
        altered = dict(p); del altered['return_to_start_on_complete']
        self.assertEqual(return_readback(altered, c)['status'], 'RETURN_CONFIGURATION_GATE_FAIL')
        c['runtime_parameter_contract']['frontier_explorer']['return_to_start_on_complete'] = False
        c['configuration_id'] = canonical_configuration_id(c)
        with self.assertRaisesRegex(ValueError, 'RETURN_CONFIGURATION_GATE_FAIL'):
            validate_s1_config(c)
        self.assertNotIn('return_to_start_on_complete:=true', explorer_overrides(load_config(CONFIG.with_name('experiment1_s1_staged_capture_v1.json'))))

    def test_nine_terminal_cases_and_identity_time_counterexamples(self):
        good = summary()
        self.assertEqual(terminal_contract(good, True, LOG)['status'], 'FULL_EXPLORATION_RETURN_COMPLETED')
        for kind in ['no_return', 'failed', 'active', 'no_frontier', 'old_episode', 'stop_only', 'near_start', 'timeout', 'bad_uuid', 'old_time', 'cleanup', 'stop_failed', 'frontier_success']:
            s = copy.deepcopy(good); log = LOG; clean = True
            events = s['capture_observations']['episode_boundary_events']
            if kind in ['no_return', 'stop_only', 'near_start', 'timeout']: events.pop()
            if kind == 'failed': events[-1]['terminal_status'] = 6
            if kind == 'active': log = LOG.split('terminal_status')[0]; s['active_nonterminal_goals_after_stop'] = {UUID: 2}
            if kind == 'no_frontier': events.pop(0)
            if kind == 'old_episode': events[-1]['episode_id'] = 'old'
            if kind == 'near_start': log = 'Exploration finished at the start pose'
            if kind == 'timeout': events.clear(); s['capture_termination_reason'] = 'CAPTURE_DEADLINE_REACHED'
            if kind == 'bad_uuid': events[-1]['goal_uuid'] = 'b' * 32
            if kind == 'old_time': events[-1]['received_steady_ns'] = '99'
            if kind == 'cleanup': clean = False
            if kind == 'stop_failed': s['stop_status'] = 'FAIL'
            if kind == 'frontier_success': log = LOG.replace('Exploration finished, returning to start pose:', 'Sending frontier goal:')
            with self.subTest(kind=kind):
                self.assertNotEqual(terminal_contract(s, clean, log)['status'], 'FULL_EXPLORATION_RETURN_COMPLETED')

    def test_stages_nonempty_duplicates_loader_failure_shortage(self):
        for n in [0, 1, 3, 6, 10, 13]:
            es = [dict(candidate_session_id='s', candidate_batch_id=i, decision_event_index=i, candidate_count=2) for i in range(1,n+1)]
            rows = [dict(e, problem_id=str(e['candidate_batch_id']), strict_loader_status='PASS') for e in es]
            result = select_staged_v2(rows, es + es)
            self.assertEqual(result['nonempty_event_count'], n)
            self.assertEqual(len(result['events']), n)
            self.assertTrue(all(v <= 2 for v in result['selected_by_stage'].values()))
        ms = [2,6,7,6,5,2,2,2,2,1,0,0,0]
        es = [dict(candidate_session_id='s', candidate_batch_id=i, decision_event_index=i, candidate_count=m) for i,m in enumerate(ms,1)]
        rows = [dict(e,problem_id=str(e['candidate_batch_id']),strict_loader_status='PASS') for e in es]
        r = select_staged_v2(rows,es)
        self.assertEqual([e['decision_event_index'] for e in r['records'] if e['selection_status']=='SELECTED'], [1,2,5,6,8,9])
        modified=[dict(row, reference_cost=-9999, risk_score=9999, ours_result='arbitrary') for row in rows]
        self.assertEqual([e['problem_id'] for e in select_staged_v2(modified,es)['records'] if e['selection_status']=='SELECTED'],
                         [e['problem_id'] for e in r['records'] if e['selection_status']=='SELECTED'])
        self.assertEqual([e['nonempty_decision_ordinal'] for e in r['events']], list(range(1,11))+[None]*3)
        rows[0]['strict_loader_status']='FAIL'
        rows[7]['strict_loader_status']='FAIL';rows[8]['strict_loader_status']='FAIL'
        r = select_staged_v2(rows,es)
        self.assertEqual(r['selected_by_stage']['Late'],0)
        self.assertEqual([e['decision_event_index'] for e in r['records'] if e['selection_status']=='SELECTED'][:2],[2,3])
        for e in es:
            if e['decision_event_index'] in (8,9,10): e['candidate_count']=1
        r=select_staged_v2(rows,es)
        self.assertEqual(r['nonempty_event_count'],10)
        self.assertEqual(r['selected_by_stage']['Late'],0)

    def test_production_finalizer_rejects_false_full_summary(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'runtime').mkdir();(root/'c1_export').mkdir()
            s=summary();s['full_exploration_status']='FRONTIER_EXHAUSTED'
            s['capture_observations']['episode_boundary_events'].pop()
            (root/'runtime/real_execution_summary.json').write_text(json.dumps(s))
            (root/'runtime/explorer.log').write_text(LOG)
            result=finalize_staged_capture(root,'corridor',load_config(CONFIG))
            self.assertFalse(result['full_exploration_success'])
            self.assertEqual(result['terminal_contract']['status'],'FRONTIER_EXHAUSTED_RETURN_INCOMPLETE')


if __name__=='__main__': unittest.main()
