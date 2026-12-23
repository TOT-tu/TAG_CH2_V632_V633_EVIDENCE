"""V2 startup and terminal evidence checks; no ROS imports or Actions."""
import re


def is_v2(config):
    return config.get('configuration_version') in {'V2', 'V3'}


def explorer_overrides(config):
    values = {'dp_solver_candidate_limit': 12, 'tag_ch2_decision_mode': 'original_mrtsp'}
    if is_v2(config):
        values['return_to_start_on_complete'] = True
    if config.get('configuration_version') == 'V3':
        values['tag_ch2_max_navigate_submissions'] = 30
    return [part for key, value in values.items()
            for part in ('-p', f'{key}:={str(value).lower() if type(value) is bool else value}')]


def return_readback(parameters, config):
    from experiment1_capture_chain import validate_runtime_parameter_contract
    result = validate_runtime_parameter_contract(parameters, config)
    result['status'] = 'PASS' if result['status'] == 'PASS' else 'RETURN_CONFIGURATION_GATE_FAIL'
    return result


def terminal_contract(summary, cleanup_ok, explorer_log):
    """Require episode + in-window event + accepted return UUID + success result.

    Return dispatch identity comes from Explorer's own ordered dispatch log;
    ordinary frontier success cannot serve as a return success.
    """
    episode = summary.get('episode_id')
    start = int(summary.get('explorer_start_requested_monotonic_ns') or 0)
    stop = int(summary.get('stop_requested_at_steady_ns') or 0)
    events = summary.get('capture_observations', {}).get('episode_boundary_events', [])
    current = [e for e in events if e.get('episode_id') == episode
               and start > 0 and stop > start
               and start <= int(e.get('received_steady_ns') or 0) < stop]
    exhausted = any(e.get('event') == 'FRONTIER_EXHAUSTED' for e in current)
    exhaustion_times = [int(e['received_steady_ns']) for e in current if e.get('event') == 'FRONTIER_EXHAUSTED']
    accepted, terminals, returns = {}, {}, set()
    return_pending = False
    for line in explorer_log.splitlines():
        if 'Exploration finished, returning to start pose:' in line:
            return_pending = True
        match = re.search(r'dispatch_id=(\d+) NavigateToPose goal accepted goal_uuid=([0-9a-f]{32})', line)
        if match:
            dispatch, uuid = match.groups()
            accepted[dispatch] = uuid
            if return_pending:
                returns.add(dispatch)
                return_pending = False
        match = re.search(r'dispatch_id=(\d+) NavigateToPose terminal_status=(\d+) goal_uuid=([0-9a-f]{32})', line)
        if match:
            dispatch, status, uuid = match.groups()
            terminals[dispatch] = (int(status), uuid)
    valid_returns = [e for e in current if e.get('event') == 'RETURN_SUCCEEDED'
                     and e.get('terminal_status') == 4
                     and e.get('goal_uuid') != '0' * 32
                     and exhaustion_times and int(e['received_steady_ns']) > min(exhaustion_times)
                     and summary.get('goal_states', {}).get(e.get('goal_uuid')) == 4
                     and str(e.get('dispatch_id')) in returns
                     and accepted.get(str(e.get('dispatch_id'))) == e.get('goal_uuid')
                     and terminals.get(str(e.get('dispatch_id'))) == (4, e.get('goal_uuid'))]
    actions_ok = bool(accepted) and all(terminals.get(d, (None, None))[0] in (4, 5, 6)
                                       and terminals[d][1] == uuid for d, uuid in accepted.items())
    actions_ok = actions_ok and summary.get('active_nonterminal_goals_after_stop') == {}
    complete = exhausted and bool(valid_returns) and actions_ok and cleanup_ok and summary.get('stop_status') == 'PASS'
    status = ('FULL_EXPLORATION_RETURN_COMPLETED' if complete else
              'FRONTIER_EXHAUSTED_RETURN_INCOMPLETE' if exhausted else 'FULL_EXPLORATION_INCOMPLETE')
    return {'status': status, 'frontier_exhausted': exhausted,
            'return_succeeded': bool(valid_returns), 'return_events': valid_returns,
            'action_terminality_pass': actions_ok, 'cleanup_pass': cleanup_ok,
            'stop_pass': summary.get('stop_status') == 'PASS',
            'at_start_no_return_goal_observed': 'Exploration finished at the start pose' in explorer_log,
            'termination_reason': summary.get('capture_termination_reason')}
