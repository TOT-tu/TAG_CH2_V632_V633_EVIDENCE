"""Recognize only evidenced scientific losses. Never grant successful metrics."""
import json
import re
from pathlib import Path

if not __debug__:
    raise RuntimeError('assertions required')


def read(path):
    return json.loads(path.read_bytes())


def return_chain(attempts, terms):
    assert len(attempts)==3
    for a,(i,s,u) in zip(attempts,terms[-3:]):
        assert a['accepted'] is True and len(a['terminal_records'])==1
        assert str(a['dispatch_id'])==i and a['terminal_status']==6 and s=='6'
        assert a['goal_uuid']==a['terminal_goal_uuid']==u and not a['attempt_succeeded']


def loss(e, events, terms, log, episode):
    trigger=read(e/'runtime_stop_trigger.json')
    reason=trigger['reason']
    if reason not in ('TIME_LIMIT_REACHED','GLOBAL_BUDGET','RETURN_TO_START_ABORTED'):
        return None
    assert trigger['expected_run_id']==episode and trigger['episode_complete'] is False
    assert trigger['monitor_parse_error_count']==trigger['unique_evidence_error_count']==0
    assert trigger['evidence_state']=='EVIDENCE_COMPLETE'
    timeline=read(e/'runtime_stop_timeline.json')['events']
    start,=[t for t in timeline if t['kind']=='START_RESPONSE']
    idle,=[t for t in timeline if t['kind']=='IDLE_CONFIRMED']
    assert start['accepted'] is True and idle['confirmed'] is True
    assert start['monotonic_ns']<trigger['monotonic_ns']<idle['monotonic_ns']
    assert log.count('"reason":"start"')==1 and 'SAFETY_BLOCKED' not in log
    assert 'process has died' not in log and 'Traceback' not in log
    summary=read(e/'decision_navigation_closure_summary.json')['episode_completion']
    assert summary['expected_run_id']==episode and summary['episode_complete'] is False
    assert not summary['return_identity_conflict'] and not summary['return_conflict_reasons']
    assert not summary['return_success'] and all(x['episode_id']==episode for x in events)
    names=[x['event'] for x in events]
    if reason!='RETURN_TO_START_ABORTED':
        if reason=='TIME_LIMIT_REACHED':
            assert trigger['monotonic_ns']-start['monotonic_ns']>=600_000_000_000
        else:
            assert trigger['run_identity_verified'] and trigger['observed_run_id']==episode
            assert trigger['explorer_stop_reason']=='PLANNER_RESOURCE_EXHAUSTED'
            assert 'FULL_PLANCOST typed RESOURCE_EXHAUSTED' in log
            assert 'reason_category=GLOBAL_BUDGET_EXHAUSTED' in log
            verify_budget(e)
        assert names==['EXPLORATION_STARTED'] and summary['return_attempt_count']==0
        assert not summary['frontier_exhausted'] and 'Return-to-start goal accepted' not in log
        assert 'ENDPOINT_WAIT_EXHAUSTED' not in log
    else:
        assert names==['EXPLORATION_STARTED','FRONTIER_EXHAUSTED']
        assert summary['frontier_exhausted'] and summary['explorer_stop_reason']==reason
        assert summary['return_attempt_count']==summary['failed_return_attempt_count']==3
        assert log.count('Return-to-start goal accepted')==3 and log.count('RETURN_RETRY_SCHEDULED')==2
        return_chain(summary['return_attempts'],terms)
    return reason


def check_loss(e, reason, adm, fields):
    assert fields['exploration_termination']==reason and fields['exploration_complete'] in ('false','NOT_VERIFIED')
    assert adm['episode_final_admission']=='NOT_GRANTED' and adm['metric_admission_status']=='NOT_ADMITTED'
    assert adm['evidence_quality']['state']=='EVIDENCE_COMPLETE' and not adm['evidence_quality']['errors']
    assert adm['cleanup_validation']['process_cleanup_pass'] is True
    assert adm['cleanup_validation']['parsed']['fields']==fields
    if fields['oracle_cleanup']!='NOT_APPLICABLE':
        assert fields['oracle_cleanup']=='CONFIRMED' and fields['oracle_before']=='IDLE'
    assert set(adm['rejection_reasons']) <= {
        'RAW_BOUNDARY_EVENTS_INCOMPLETE','RAW_BOUNDARY_EVENT_ORDER_INVALID',
        'RAW_RETURN_DISPATCH_INVALID','RAW_RETURN_TERMINAL_INVALID',
        'RAW_RETURN_UUID_INVALID','RETURN_IDENTITY_MISMATCH'}
    assert adm['runner_exit_code']==0 and not adm['analyzer_return_success']
    runner=read(e/'runner_invocation_status.json')
    assert runner['runner_exit_code']==0 and runner['timeout_triggered'] is False
    final=read(e/'metric_finalization_status.json')
    assert final['metric_finalization_exit_code']==2 and final['metric_finalization_status']=='NOT_ADMITTED'
    maps=e/'metrics/full_map_artifacts'
    manifest=read(maps/'artifact_manifest.json')
    missing=['return_succeeded']
    if reason!='RETURN_TO_START_ABORTED':
        missing.insert(0,'exploration_end')
    assert manifest['missing_snapshots']==missing and not manifest['errors']
    names=[x['name'] for x in manifest['files']]
    assert len(names)==len(set(names)) and not set(missing).intersection(names)
    assert {'first_after_start','cleanup_final','terminal_failure_last_valid' if len(missing)==2 else 'exploration_end'}<=set(names)
    assert read(maps/manifest['tf_file'])['samples']['exploration_start']['status']=='PASS'
    assert read(e/'gazebo_initial_entity_pose.json')['status']=='PASS'
    obs=read(e/'nav_diagnostic/observer_status.json')
    assert obs['status']=='PASS' and not obs['costmap_truncated'] and obs['dropped_count']==0
    assert not obs['truncated'] and obs['output_complete'] and obs['flush_complete']
    assert (e/'metrics/episode_timeseries.csv').stat().st_size>0


def verify_budget(e):
    groups=read(e/'prestart_parameter_readback.json')['parameter_results']
    limit,=[x['actual_value'] for group in groups.values() for x in group if x['name']=='episode_query_budget']
    assert limit==450
    rows=read(e/'decision_navigation_closure_summary.json')['decisions']
    total=0
    for row in sorted(rows,key=lambda x:x['decision_id']):
        decision=read(e/('decision_%d.json'%row['decision_id']))
        assert decision['query_cleanup_confirmed'] and decision['submission_uncertain_query_count']==0
        assert decision['submitted_queries']>=0
        total+=decision['submitted_queries']
        # An input invalidation can return before the matrix copies the counter.
        if decision['reason']==('HARD_INVALIDATION:INITIAL_FREEZE_ACQUIRE:'
                'FULL_PLANCOST_INITIAL_INPUT_UNAVAILABLE:INPUT_REFRESH_REQUIRED:FORMAL_MAP_OR_COST_CHANGE'):
            assert decision['attempted_query_count']==decision['submitted_queries']==0
            assert decision['episode_cumulative_query_count'] in (0,total)
        else:
            assert decision['episode_cumulative_query_count']==total
    assert rows and decision['reason'].endswith(':RESOURCE_EXHAUSTED:EPISODE_QUERY_BUDGET_EXHAUSTED_BEFORE_MATRIX')
    assert decision['submitted_queries']==0 and 0<=limit-total<decision['candidate_count']**2



def navigation_diagnostics(original, explorer):
 # Preserve raw logs. Only classify a specific controller result inside
 # one accepted navigation UUID closed by a confirmed terminal.
 log=list(original)
 bounds={}
 for stamp,action,uuid in re.findall(r'\[([0-9]+\.[0-9]+)\].*?NavigateToPose (goal accepted|terminal_status=[456]) goal_uuid=(\w+)',explorer):
  bounds.setdefault(uuid,[]).append(float(stamp))
 for index,line in enumerate(log):
  match=re.fullmatch(r'\[controller_server-\d+\] \[ERROR\] \[(\d+\.\d+)\] \[controller_server\]: Failed to make progress',line)
  if match and sum(a<float(match[1])<b for a,b in bounds.values())==1:
   log[index]='NAV_NO_PROGRESS '+match[1]
 return log
