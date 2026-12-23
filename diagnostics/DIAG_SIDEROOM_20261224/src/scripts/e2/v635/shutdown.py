"""Attribute teardown diagnostics only after independent data and cleanup gates."""
from decimal import Decimal
import re


def audit(log, bridge_exit, trace, end, sent, recovered=0):
    if any(x.get('action')=='SIGKILL' for x in trace):
        raise ValueError('forced cleanup')
    group, = [x for x in trace if x['identity_file']=='benchmark_process_identity.json'
              and x['event']=='AFTER' and x.get('action')=='SIGINT']
    sig, = [x for x in trace if x['event']=='BRIDGE_SIGINT']
    warnings = []
    handled = set()

    def live(rec, pid):
        return any(m['pid']==pid and m['state']!='Z' for m in rec['members'])

    def after_signal(tag, pid, index):
        first, = [i for i,l in enumerate(log) if f'[{tag}]: process started with pid [{pid}]' in l]
        stop, = [i for i,l in enumerate(log) if l.startswith(f'[{tag}]') and 'signal_handler(SIGINT/SIGTERM)' in l]
        stamp = re.search(r'\[(\d+\.\d+)\]',log[stop])
        if not stamp or Decimal(stamp[1])*10**9 <= sent:
            raise ValueError('signal timestamp')
        bridge = pid==sig['target']
        if not (first<stop<index and live(sig if bridge else end,pid)
                and (index<=bridge_exit if bridge else bridge_exit<stop)):
            raise ValueError('shutdown signature/order')
        return Decimal(stamp[1])

    for i,line in enumerate(log):
        if 'process has died' not in line:
            continue
        match = re.search(r'\[([^\]]+)\]: process has died \[pid (\d+), exit code (-?\d+),',line)
        if not match:
            raise ValueError('unapproved death')
        tag,pid,code = match.groups()
        after_signal(tag,int(pid),i)
        if code in ('-9','137','0'):
            raise ValueError('unapproved death')
        if tag.startswith('async_slam_toolbox-') or tag.startswith('async_slam_toolbox_node-'):
            label='SLAM'
        else:
            label=tag
        warnings.append(f'WARN_{label}_SHUTDOWN_RAW_FAIL_{code.replace("-","MINUS")}')
        handled.add(i)

    for i,line in enumerate(log):
        if i in handled:
            continue
        if 'Traceback (most recent call last):' in line:
            # The tracker has no rclcpp signal log. Require live membership after
            # group SIGINT, a shutdown context exception and no earlier traceback.
            pid, = map(int,re.findall(r'frontier_path_tracker.py started \(pid=(\d+)\)', '\n'.join(log)))
            context = next((k for k in range(i+1,min(i+50,len(log)))
                            if log[k].startswith('rclpy.') and 'context is not valid' in log[k]
                            and 'rcl_shutdown()' in log[k]),None)
            if not (context and 'frontier_path_tracker.py' in log[i+1]
                    and any('rclpy.spin(node)' in l for l in log[i:context])
                    and live(group,pid) and bridge_exit<i
                    and any('signal_handler(SIGINT/SIGTERM)' in l for l in log[bridge_exit:i])):
                raise ValueError('runtime fault')
            warnings.append('WARN_TRACKER_SHUTDOWN_RCLError')
            continue
        if 'terminate called' in line or '[FATAL]' in line or '[ERROR]' in line or 'Traceback' in line:
            if (('[planner_server-' in line and 'Failed to create a plan from potential when a legal potential was found.' in line)
                    or ('[bt_navigator-' in line and line.endswith('Failed to get result for follow_path in node halt!'))):
                continue
            if recovered and '[bt_navigator-' in line and line.endswith('[bt_navigator]: Goal failed'):
                recovered-=1
                continue
            tag=line.split(']')[0].lstrip('[')
            if not re.fullmatch(r'[\w.-]+-\d+',tag):
                raise ValueError('runtime fault')
            pid, = [int(l.split('pid [')[1].split(']')[0]) for l in log[:i]
                    if f'[{tag}]: process started with pid [' in l]
            when=after_signal(tag,pid,i)
            stamp=re.search(r'\[(\d+\.\d+)\]',line)
            if stamp and Decimal(stamp[1])<when:
                raise ValueError('runtime fault')
            if 'terminate called' in line:
                if not any(k>i and f'[{tag}]' in log[k] for k in handled):
                    raise ValueError('shutdown signature/order')
                if not any(l.startswith(f'[{tag}]') and 'what():' in l and
                           ('context' in l or 'shutdown' in l) for l in log[i+1:i+10]):
                    raise ValueError('shutdown signature/order')
            elif not any(f'[{tag}]: process has finished cleanly [pid {pid}]' in l or
                         f'[{tag}]: process has died [pid {pid},' in l for l in log[i+1:]):
                raise ValueError('missing exit')
            warnings.append('WARN_SHUTDOWN_'+tag)
    return '+'.join(dict.fromkeys(warnings)) or 'PASS'
