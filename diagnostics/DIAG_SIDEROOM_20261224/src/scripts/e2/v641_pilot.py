"""V6.41 engineering identities. Reference numbers only select an archived seed."""
from scripts.e2.formal_slot import row_for

REFERENCES = {641001: 12, 641006: 30, 641003: 32, 641004: 50, 641005: 25}
MODE = 'FULL_PLANCOST_DA_DIRECTION_V1'


def reference(run_id, scene, alias, repetition, seed):
    slot = REFERENCES.get(int(run_id))
    if slot is None:
        raise ValueError('V641_ID')
    row = row_for(slot)
    if (scene, alias, int(repetition), int(seed), 'J') != (
            row['scene_id'], row['block_id'].split('-')[0],
            int(row['block_id'][-1]), row['seed'], row['method']):
        raise ValueError('V641_PAIR')
    return slot


def recovery_parent():
    import json
    from pathlib import Path
    root = Path('/home/robot/TAG_CH2_V641/runs')
    e = root/'641002/episode'
    def require(ok):
        if not ok:
            raise ValueError('V641_RECOVERY_PARENT')
    reg = json.loads((root.parents[1]/'TAG_CH2_RUN_ID_REGISTRY.json').read_text())['reservations']
    parent = json.loads((root/'641002.identity.json').read_text())['entry']
    require([x for x in reg if x['run_id'] in (641002,641006)] == [parent])
    require(parent['run_id']==641002 and parent['start_alias']=='C2')
    fields = (e/'process_cleanup_summary.txt').read_text().splitlines()
    require(all(x in fields for x in ['start_request_state=NOT_SENT','stage_aborted=PRE_START_LIFECYCLE_FAIL',
        'cleanup_control_session=CONFIRMED','cleanup_benchmark_process=CONFIRMED','oracle_cleanup=NOT_APPLICABLE']))
    require(not (e/'explorer_start.log').exists() and not (e/'frontier_explorer.log').exists())
    require([x['kind'] for x in json.loads((e/'runtime_stop_timeline.json').read_text())['events']]==['SESSION_STARTED'])
    require('absent_verified=true' in (root/'641002.cleanup.txt').read_text())
    require(not list(root.glob('641006*')))


if __name__ == '__main__':
    import sys
    if sys.argv[1] == "641006":
        recovery_parent()
    print(reference(*sys.argv[1:]))
