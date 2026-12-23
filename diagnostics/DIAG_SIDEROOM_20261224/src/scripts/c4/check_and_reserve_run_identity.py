#!/usr/bin/env python3
"""Bounded, host-side identity reservation for formal single-episode runs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys_path_root = Path(__file__).resolve().parents[2]
if str(sys_path_root) not in sys.path:
    sys.path.insert(0, str(sys_path_root))
from scripts.e2.multistart_contract import identity_contract_error, verify_episode_identity

DEFAULT_REGISTRY = Path("/home/robot/TAG_CH2_RUN_ID_REGISTRY.json")
HISTORY_ROOTS = (
    Path("/home/robot/TAG_CH2_C4_3_SINGLE_EPISODE_CAPTURE_20261126_EP01_RUN3_ATTEMPT_02_200650"),
    Path("/home/robot/TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126"),
)
METADATA_NAMES = {"container_state.json", "real_execution_summary.json", "post_cleanup_verification.json", "command.txt"}
KNOWN_HISTORICAL_RUN_IDS = {"43001", "43002", "43020"}


def _historical_run_ids() -> dict[str, str]:
    found: dict[str, str] = {value: "historical TAG_CH2 C4-3 execution records" for value in KNOWN_HISTORICAL_RUN_IDS}
    for root in HISTORY_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.name not in METADATA_NAMES:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for value in re.findall(r"(?:--run-id[ =]|\"run_id\"\s*:\s*)'?([1-9][0-9]*)", text):
                found.setdefault(value, str(path))
    return found


def _load(path: Path) -> dict:
    if not path.exists():
        return {"schema": "tag_ch2_run_identity_registry_v1", "reservations": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "tag_ch2_run_identity_registry_v1" or not isinstance(data.get("reservations"), list):
        raise ValueError("invalid run identity registry schema")
    return data


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def prestart_evidence(parent, root):
    """Fail closed on missing, ambiguous or conflicting runner evidence."""
    from scripts.e2.formal_slot import verify_binding
    def require(ok, message):
        if not ok:
            raise ValueError('RECOVERY_' + message)
    def load(path):
        return json.loads(path.read_bytes())
    e = root/'episode'
    identity = load(e/'identity_manifest.json')
    verify_binding(parent['plan_index'], identity)
    prior = load(root.with_suffix('.identity.json'))['entry']
    require(prior['identity_sha256']==identity['identity_sha256'] and
            prior['run_id']==parent['formal_run_id'] and prior['output']==parent['evidence_path']
            and prior['episode_id']==parent['episode_id'] and prior['plan_key']==parent['plan_key'], 'IDENTITY')
    req = load(e/'episode_request.json')
    require(req['episode_id']==prior['episode_id'] and req['formal_slot']==parent['plan_index']
            and req['real_ros_start_count']==req['real_action_submission_count']==0, 'ACTION')
    lines = (e/'process_cleanup_summary.txt').read_text().splitlines()
    def field(key):
        values = [l.split('=',1)[1] for l in lines if l.startswith(key+'=')]
        require(len(values)==1,key)
        return values[0]
    require(field('start_request_state')=='NOT_SENT' and field('application_stop')=='NOT_RUN'
            and field('exploration_termination')=='NOT_RUN','START')
    boundary = e/'metrics/episode_boundary_events.jsonl'
    require(not any((e/name).exists() for name in ('gazebo_seed_check.json',
            'explorer_start.log','decision_navigation_closure_summary.json'))
            and (not boundary.exists() or boundary.read_bytes()==b'')
            and not list(e.glob('decision_[0-9]*.json')), 'ACTION')
    explorer = e/'frontier_explorer.log'
    if explorer.exists():
        text = explorer.read_text()
        require(not any(x in text for x in ('EXPLORATION_STARTED','NavigateToPose goal accepted',
                                             'EXPLORATION_SESSION_STARTED')), 'ACTION')
    status = load(e/'runner_invocation_status.json')
    require(status['runner_exit_code']!=0 and status['timeout_triggered'] is False, 'EXIT')
    diag = json.loads((e/'runner_exit_diagnostics.jsonl').read_text().splitlines()[-1])
    require(diag['run_id']==prior['episode_id'] and diag['cleanup_entered'] is True, 'RUNNER')
    # Only failures directly evidenced by the startup infrastructure qualify.
    if boundary.exists():
        # The collector can create a zero-byte event stream before the final
        # response audit. Authorization timestamps do not prove RPC delivery.
        require(diag['cleanup_trigger']=='EXIT_STATUS_1' and diag['exit_code']==1
                and diag['stage']=='GAZEBO_ENTITY_POSE_READBACK'
                and status['runner_exit_code']==1, 'READINESS_EXIT')
        pose=load(e/'gazebo_initial_entity_pose.json')
        audit=load(e/'prestart_start_gate_audit.json')
        require(pose['episode_id']==audit['run_id']==prior['episode_id'] and pose['status']=='PASS'
                and audit['gate_status']=='PASS' and not audit['validation_errors'], 'READINESS_GATE')
        require([t['kind'] for t in load(e/'runtime_stop_timeline.json')['events']]==['SESSION_STARTED']
                and 'Explorer is in cold idle' in explorer.read_text()
                and '"state":"running"' not in explorer.read_text(), 'START')
        obs=load(e/'nav_diagnostic/observer_status.json')
        require(obs['run_id']==prior['episode_id'] and obs['status']=='PASS'
                and obs['flush_complete'] and not obs['truncated']
                and set(obs['record_counts'])=={'observer_clock_anchors.jsonl','odom_pose.jsonl'}
                and not list((e/'nav_diagnostic').glob('navigate*')), 'OBSERVER')
        errors=[l for l in (e/'benchmark.log').read_text().splitlines()
                if re.search(r'failed to send response|client will not receive response|rmw_response\.cpp|'
                             r'failed to change state|change_state.*(?:timeout|timed out)',l,re.I)]
        if prior['run_id']==635059:
            # V6.35L: this archived failure alone, after all no-Start checks.
            require(hashlib.sha256((e/'benchmark.log').read_bytes()).hexdigest()==
                    '2b6086e2f2635dc0d073f407aea81cf43e1ca01e461a6295ecddf1c6b289f469'
                    and len(errors)==1 and errors[0].endswith(
                        'bt_navigator/get_state service client: async_send_request failed.')
                    and field('oracle_cleanup')=='CONFIRMED', 'ARCHIVED_635059')
        else:
            require(len(errors)==2 and all(re.search(
                r'failed to send response to /[a-z_]+/get_state \(timeout\): client will not receive response',l)
                for l in errors), 'DOUBLE_GET_STATE')
    elif diag['cleanup_trigger']=='PERSISTENT_LIFECYCLE_GATE_FAILED':
        nav = load(e/'nav2_startup_failure.json')
        require(field('stage_aborted')=='PRE_START_LIFECYCLE_FAIL' and
                nav['run_id']==prior['episode_id'] and nav['counts']['all_active']==0 and
                diag['stage']=='NAV2_LIFECYCLE_WAIT' and not explorer.exists(), 'LIFECYCLE')
    else:
        pose = load(e/'gazebo_initial_entity_pose.json')
        require(pose['episode_id']==prior['episode_id'] and pose['status']=='GAZEBO_ENTITY_POSE_NOT_VERIFIED'
                and diag['exit_code']==78 and pose.get('error')!='GAZEBO_START_POSE_MISMATCH','POSE')
    oracle = field('oracle_cleanup')
    if oracle=='CONFIRMED':
        o = load(e/'oracle_cleanup_status.json')
        require(o['status']=='ORACLE_IDLE_CONFIRMED' and o['active_decision'] is False, 'ORACLE')
    else:
        require(oracle=='NOT_APPLICABLE' and not (e/'tag_ch2_process_identity.json').exists()
                and not (e/'oracle_cleanup_status.json').exists(), 'ORACLE')
    require(field('cleanup_control_session')==field('cleanup_benchmark_process')=='CONFIRMED','CLEANUP')
    last = {}
    for line in (e/'process_cleanup_trace.jsonl').read_text().splitlines():
        t = json.loads(line)
        require(t['event'] not in ('FAILED','MEMBERS_REMAIN'), 'TRACE')
        last[t['identity_file']] = t
    required = {f.name for f in e.glob('*_identity.json') if load(f).get('termination_scope')=='process_group'}
    require({'control_session_identity.json','benchmark_process_identity.json'} <= required <= set(last), 'GROUPS')
    for name,t in last.items():
        require(t['identity']==load(e/name) and t['event'] in ('EMPTY','DRAINED')
                and all(m['state']=='Z' for m in t['members']), 'RESIDUAL')
    cid = load(root.with_suffix('.container_state.json'))[0]['Id']
    summary = root.with_suffix('.cleanup.txt').read_text().splitlines()
    require(len(summary)==2 and summary[0].endswith(' remove_exit=0 absent_exit=1')
            and summary[1]==f'id={cid} phase=finished inspect_exit=0 absent_verified=true'
            and root.with_suffix('.container_remove.log').read_text().strip()==cid
            and cid in root.with_suffix('.after_remove.log').read_text(), 'CONTAINER')
    return prior


def eligible_parent(parent, reservations):
    root = Path(parent['evidence_path'])
    prior = prestart_evidence(parent, root)
    if [x for x in reservations if x.get('plan_key')==prior['plan_key']] != [prior]:
        raise ValueError('RECOVERY_PARENT_MISMATCH')
    return prior


def verify_recovery(existing, identity):
    """The only permitted repeat plan key is the archived pre-Start HOLD."""
    from scripts.e2.formal_slot import row_for, verify_binding
    verify_binding(61, identity)
    old = row_for(15)
    prefix = old['evidence_path']
    expected = {
        ".identity.json": "19b4cbb39dac592012947e1288f5175f04b49623489356ff983dc378930cd3e3",
        ".cleanup.txt": "5ef94ee59dbef8614241ee7df24c6598ccd86bccad67493cb9db72479a96de0a",
        "/episode/process_cleanup_summary.txt": "ee91986899fa9d10f9ffbf79dc075e17cf7019d60687154a99c94f92d192381c",
        "/episode/oracle_cleanup_status.json": "4e9891a858b74872786a429fb3544a075d0db41d4caeb32d717235f05b1c0d72",
        "/episode/gazebo_initial_entity_pose.json": "a3056b67ad3226b782f5273d6569a9efa691460452ce77e2ead4e657592846f5",
        "/episode/process_cleanup_trace.jsonl": "a0801ef4a20a95ec2f6caeb5c494d85ea62f69b73d0f523be0fcb94954ba013f"
}
    for suffix, sha in expected.items():
        if hashlib.sha256(Path(prefix + suffix).read_bytes()).hexdigest() != sha:
            raise ValueError('RECOVERY_EVIDENCE_CHANGED')
    prior = json.loads(Path(prefix + '.identity.json').read_bytes())['entry']
    matches = [v for v in existing.values() if v.get('plan_key') == identity['plan_key']]
    if matches != [prior] or existing.get('635015') != prior:
        raise ValueError('RECOVERY_PARENT_MISMATCH')


def reserve(run_id: str, episode_id: str, output: Path, registry: Path,
            identity: dict | None = None) -> dict:
    data = _load(registry)
    historical = _historical_run_ids()
    existing = {str(item.get("run_id")): item for item in data["reservations"]}
    for value, evidence in historical.items():
        existing.setdefault(value, {"run_id": int(value), "status": "HISTORICAL", "evidence": evidence})
    if run_id in existing:
        raise ValueError(f"RUN_ID_ALREADY_USED:{run_id}:{existing[run_id].get('evidence', 'registry')}")
    entry = {"run_id": int(run_id), "episode_id": episode_id,
             "output": str(output), "status": "RESERVED"}
    if 635062 <= int(run_id) <= 635120:
        from scripts.e2.formal_slot import row_for, verify_binding
        if not identity:
            raise ValueError('RECOVERY_IDENTITY_REQUIRED')
        row = verify_binding(int(run_id)-635000, identity)
        parent = row_for(row['original_plan_index'])
        eligible_parent(parent, data['reservations'])
        entry['recovery_of'] = parent['formal_run_id']
    if run_id == '635061':
        if not identity:
            raise ValueError('RECOVERY_IDENTITY_REQUIRED')
        verify_recovery(existing, identity)
        entry['recovery_of'] = 635015
    if identity is not None:
        if not verify_episode_identity(identity):
            raise ValueError("IDENTITY_DIGEST_INVALID")
        required = ("scene_id", "start_alias", "start_name", "start_pose_world",
                    "world_sha256", "start_config_sha256", "roi_definition_sha256",
                    "algorithm_id", "strategy", "repetition", "seed", "plan_key",
                    "run_id", "episode_id", "evidence_path")
        if any(key not in identity for key in required):
            raise ValueError("IDENTITY_FIELDS_MISSING")
        error = identity_contract_error(identity)
        if error:
            raise ValueError(error)
        if (identity["run_id"] != int(run_id) or identity["episode_id"] != episode_id or
                Path(identity["evidence_path"]).resolve() != output.resolve()):
            raise ValueError("IDENTITY_BINDING_MISMATCH")
        if "recovery_of" not in entry and any(item.get("plan_key") == identity["plan_key"] for item in existing.values()):
            raise ValueError(f"PLAN_KEY_ALREADY_USED:{identity['plan_key']}")
        entry.update({
            "identity_sha256": identity["identity_sha256"],
            "scene_id": identity["scene_id"],
            "start_alias": identity["start_alias"],
            "start_name": identity["start_name"],
            "plan_key": identity["plan_key"],
        })
    data["reservations"] = list(existing.values()) + [entry]
    _atomic_write(registry, data)
    return entry


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--episode-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--identity-manifest", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[1-9][0-9]*", args.run_id):
        parser.error("run-id must be a positive integer")
    try:
        identity = (json.loads(args.identity_manifest.read_text(encoding="utf-8"))
                    if args.identity_manifest else None)
        entry = reserve(args.run_id, args.episode_id, args.output, args.registry, identity)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(str(exc), flush=True)
        return 1
    print(json.dumps({"status": "RESERVED", "entry": entry}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
