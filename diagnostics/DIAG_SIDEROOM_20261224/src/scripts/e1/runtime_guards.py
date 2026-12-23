#!/usr/bin/env python3
"""Small, production-used E1 deployment and process identity guards."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
import select
import signal
import socket
import struct
import sys
import time
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_manifest(path: Path, algorithm_sha: str, explorer_sha: str) -> dict:
    if not path.is_file():
        raise ValueError(f"missing deployment manifest: {path}")
    data = json.loads(path.read_text())
    required = (
        "algorithm_source_sha", "explorer_source_sha", "build_configuration",
        "expected_explorer_executable", "expected_tag_ch2_executable",
        "critical_artifacts",
    )
    missing = [key for key in required if key not in data]
    if missing:
        raise ValueError("manifest missing keys: " + ",".join(missing))
    if data["algorithm_source_sha"] != algorithm_sha:
        raise ValueError("algorithm source revision mismatch")
    if data["explorer_source_sha"] != explorer_sha:
        raise ValueError("explorer source revision mismatch")
    if data["build_configuration"] != "Debug":
        raise ValueError("deployment is not a Debug build")
    artifacts = data["critical_artifacts"]
    paths = [str(Path(item["path"]).resolve()) for item in artifacts]
    if len(paths) != len(set(paths)):
        raise ValueError("MANIFEST_DUPLICATE_ARTIFACT")
    expected_explorer = Path(data["expected_explorer_executable"])
    expected_tag = Path(data["expected_tag_ch2_executable"])
    if expected_explorer.name != "frontier_explorer" or expected_explorer.suffix in {".so", ".dylib", ".dll"}:
        raise ValueError("MANIFEST_ROLE_MISMATCH: Explorer executable is not frontier_explorer")
    if expected_explorer.parent.name != "frontier_exploration_ros2" or expected_explorer.parent.parent.name != "lib":
        raise ValueError("MANIFEST_ROLE_MISMATCH: Explorer launch executable layout mismatch")
    if not expected_explorer.is_file() or not os.access(expected_explorer, os.X_OK):
        raise ValueError("MANIFEST_ROLE_MISMATCH: Explorer executable is not executable")
    explorer_items = [item for item in artifacts if item.get("process_role") == "explorer"]
    if not any(Path(item["path"]).resolve() == expected_explorer.resolve() for item in explorer_items):
        raise ValueError("MANIFEST_ROLE_MISMATCH: Explorer executable missing from artifacts")
    explorer_libraries = [item for item in explorer_items if Path(item["path"]).resolve() != expected_explorer.resolve()]
    if not explorer_libraries:
        raise ValueError("MANIFEST_ROLE_MISMATCH: Explorer library missing")
    if any(Path(item["path"]).resolve() == expected_explorer.resolve() for item in explorer_libraries):
        raise ValueError("MANIFEST_ROLE_MISMATCH: Explorer executable equals library")
    if not expected_tag.is_file() or not os.access(expected_tag, os.X_OK):
        raise ValueError("MANIFEST_ROLE_MISMATCH: TAG_CH2 executable is not executable")
    for item in artifacts:
        artifact = Path(item["path"])
        if not artifact.is_file() or sha256_file(artifact) != item["sha256"]:
            raise ValueError(f"artifact identity mismatch: {artifact}")
        required_revision = item.get("required_revision")
        if required_revision and required_revision.encode() not in artifact.read_bytes():
            raise ValueError(f"embedded revision mismatch: {artifact}")
    return data


def proc_start_ticks(pid: int) -> int:
    text = Path(f"/proc/{pid}/stat").read_text()
    # comm may contain spaces and parentheses; the final ')' terminates it.
    fields = text[text.rfind(")") + 2 :].split()
    return int(fields[19])  # field 22 in proc stat, relative to field 3


def proc_state(pid: int) -> str:
    text = Path(f"/proc/{pid}/stat").read_text()
    return text[text.rfind(")") + 2 :].split()[0]


def process_identity(pid: int, process_group: bool = False) -> dict:
    path = Path(f"/proc/{pid}")
    identity = {
        "pid": pid,
        "start_ticks": proc_start_ticks(pid),
        "state": proc_state(pid),
        "exe": os.readlink(path / "exe"),
    }
    if process_group:
        identity["termination_scope"] = "process_group"
        identity["pgid"] = os.getpgid(pid)
        identity["sid"] = os.getsid(pid)
        identity["ppid"] = int((path / "stat").read_bytes().rsplit(b") ", 1)[1].split()[1])
        if proc_start_ticks(pid) != identity["start_ticks"]:
            raise ValueError("PID changed during capture")
    return identity


def processes_by_executable(basename: str) -> list[dict]:
    matches = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            identity = process_identity(int(entry.name))
        except (FileNotFoundError, PermissionError, ProcessLookupError, OSError, ValueError):
            continue
        if Path(identity["exe"]).name == basename:
            matches.append(identity)
    return matches


def mapped_files(pid: int) -> set[str]:
    paths: set[str] = set()
    for line in Path(f"/proc/{pid}/maps").read_text().splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) == 6 and fields[5].startswith("/"):
            try:
                paths.add(str(Path(fields[5]).resolve()))
            except OSError:
                paths.add(fields[5])
    return paths


def capture_project_process(basename: str, role: str, manifest: dict) -> dict:
    matches = processes_by_executable(basename)
    if len(matches) != 1:
        raise ValueError(
            f"expected one {basename} process, found {len(matches)}")
    identity = matches[0]
    expected_key = (
        "expected_explorer_executable" if role == "explorer" else
        "expected_tag_ch2_executable")
    expected = str(Path(manifest[expected_key]).resolve())
    if str(Path(identity["exe"]).resolve()) != expected:
        raise ValueError(
            f"{role} executable mismatch: expected={expected} actual={identity['exe']}")
    loaded = mapped_files(identity["pid"])
    for item in manifest["critical_artifacts"]:
        if item.get("process_role") != role or not item.get("must_be_loaded", False):
            continue
        artifact = str(Path(item["path"]).resolve())
        if artifact != expected and artifact not in loaded:
            raise ValueError(f"required {role} artifact is not loaded: {artifact}")
    identity["role"] = role
    identity["mapped_project_files"] = sorted(
        path for path in loaded if "frontier_exploration_ros2" in path or "tag_ch2" in path)
    return identity


def capture_group(pid: int, timeout_s: float = 2.0) -> dict:
    # $! can still refer to the forked shell or setsid before exec.
    if pid <= 1:
        raise ValueError("invalid group leader")
    ticks = proc_start_ticks(pid)
    deadline = time.monotonic() + timeout_s
    previous = None
    while time.monotonic() < deadline:
        item = process_identity(pid, process_group=True)
        if item["start_ticks"] != ticks:
            raise ValueError("PID changed during setsid")
        if (item["sid"] == item["pgid"] == pid and item["state"] != "Z"
                and Path(item["exe"]).name != "setsid"):
            if previous == item["exe"]:
                return item
            previous = item["exe"]
        else:
            previous = None
        time.sleep(0.02)
    raise ValueError("independent session leader not confirmed")


def _members(pid: int, group: bool):
    entries = Path("/proc").iterdir() if group else (Path(f"/proc/{pid}"),)
    for entry in entries:
        if entry.name.isdigit():
            try:
                stat = (entry / "stat").read_bytes().rsplit(b") ", 1)[1].split()
            except (FileNotFoundError, ProcessLookupError):
                continue
            if not group or int(stat[2]) == pid:
                yield dict(pid=int(entry.name), state=stat[0].decode(), ppid=int(stat[1]),
                           pgid=int(stat[2]), sid=int(stat[3]), start_ticks=int(stat[19]))


def _group_alive(pgid: int) -> bool:
    return any(m["state"] != "Z" for m in _members(pgid, True))


def _quit_session(path: str, pid: int) -> str:
    # Do not send even QUIT to a stale or substituted socket.
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(0.5)
            client.connect(path)
            peer, _, _ = struct.unpack("3i", client.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            if peer != pid:
                return "PEER_MISMATCH"
            client.sendall(b"QUIT\n")
            reply = json.loads(client.recv(256))
            return "ACK" if isinstance(reply, dict) and reply.get("ok") is True else "REJECTED"
    except (OSError, ValueError) as exc:
        return type(exc).__name__


def _pin_members(leader, stack):
    """Keep OS references only for live members observed in this owned session."""
    pinned = {}
    for member in _members(leader, True):
        pid = member["pid"]
        if pid == leader or member["state"] == "Z":
            continue
        if member["sid"] != leader or pid <= 1 or pid in (os.getpid(), os.getppid()):
            raise ValueError("unsafe benchmark member")
        try:
            fd = os.pidfd_open(pid)
        except ProcessLookupError:
            continue
        stack.callback(os.close, fd)
        pinned[pid] = (fd, member["start_ticks"])
    return pinned


def _signal_pinned(leader, pinned, sig):
    # Recheck the entire live set. Never use killpg or bare PIDs after leader loss.
    targets = {}
    for member in _members(leader, True):
        if member["state"] == "Z":
            continue
        pid = member["pid"]
        if (pid not in pinned or member["sid"] != leader or member["pgid"] != leader
                or pinned[pid][1] != member["start_ticks"]):
            raise ValueError("unverified leaderless benchmark member")
        targets[pid] = pinned[pid][0]
    sent = []
    for pid, fd in targets.items():
        try:
            signal.pidfd_send_signal(fd, sig)
            sent.append(pid)
        except ProcessLookupError:
            continue
    return sent


def _stop_bridge(leader, pinned, record):
    """Signal only a unique, still-owned Jazzy bridge. Retain normal group cleanup."""
    matches = []
    for m in _members(leader, True):
        pid = m["pid"]
        if (pid not in pinned or m["state"] == "Z" or m["sid"] != leader
                or m["pgid"] != leader or m["start_ticks"] != pinned[pid][1]):
            continue
        try:
            exe = os.readlink(f"/proc/{pid}/exe")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if exe == "/opt/ros/jazzy/lib/ros_gz_bridge/parameter_bridge":
            matches.append(pid)
    if len(matches) != 1:
        record("BRIDGE_SKIPPED", matches=matches)
        return
    pid = matches[0]
    fd, ticks = pinned[pid]
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    try:
        sent_ns = time.monotonic_ns()
        wall_ns = time.time_ns()
        signal.pidfd_send_signal(fd, signal.SIGINT)
        record("BRIDGE_SIGINT", target=pid, start_ticks=ticks,
               sent_ns=sent_ns, wall_ns=wall_ns)
        exited = any(mask & select.POLLIN for _, mask in poll.poll(2000))
        record("BRIDGE_EXITED" if exited else "BRIDGE_TIMEOUT", target=pid)
    except OSError as exc:
        record("BRIDGE_ERROR", target=pid, reason=str(exc))


def bounded_terminate(identity: dict, timeout_s: float = 3.0, *, trace=None, quit_socket=None,
                      owned_benchmark=False) -> bool:
    with ExitStack() as stack:
        return _terminate(identity, timeout_s, trace, quit_socket, stack if owned_benchmark else None)


def _terminate(identity, timeout_s, trace, quit_socket, benchmark_stack):
    pid = int(identity["pid"])
    group = identity.get("termination_scope") == "process_group"
    if pid <= 1 or pid in (os.getpid(), os.getppid()):
        raise ValueError("unsafe termination PID")
    if group:
        if (identity.get("pgid") != pid or identity.get("sid") != pid
                or not identity.get("ppid")
                or pid in (os.getpgrp(), os.getsid(0), os.getpgid(os.getppid()))
                or Path(identity["exe"]).name == "setsid" or identity.get("state") == "Z"):
            raise ValueError("unsafe saved process group")
    elif "termination_scope" in identity or "pgid" in identity or "sid" in identity:
        raise ValueError("invalid termination scope")

    def alive() -> bool:
        if group:
            return _group_alive(pid)
        try:
            return proc_state(pid) != "Z"
        except (FileNotFoundError, ProcessLookupError):
            return False

    def record(event, **fields):
        if trace:
            trace(event, members=list(_members(pid, group)), **fields)

    def gone_within(seconds):
        deadline = time.monotonic() + seconds
        while alive():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.02, remaining))
        return True

    def validate():
        current = process_identity(pid, process_group=group)
        if (current["start_ticks"] != identity["start_ticks"]
                or current["exe"] != identity["exe"] or current["state"] == "Z"
                or (group and current["ppid"] != identity["ppid"])
                or (group and not current["pgid"] == current["sid"] == pid)):
            raise ValueError("PID identity changed; refusing to signal")

    stages = [(signal.SIGINT, timeout_s), (signal.SIGTERM, min(timeout_s, 2.0)),
              (signal.SIGKILL, 1.0)]
    if quit_socket:
        if not group:
            raise ValueError("QUIT requires an owned session")
        stages.insert(0, (None, 1.0))
    pinned = None
    for index, (sig, grace) in enumerate(stages):
        action = sig.name if sig else "QUIT"
        if not alive():
            record("EMPTY")
            return True
        record("BEFORE", action=action)
        try:
            validate()
            if (benchmark_stack is not None and group and pinned is None
                    and hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal")):
                snapshot = _pin_members(pid, benchmark_stack)
                validate()
                pinned = snapshot
                record("PINNED", pids=sorted(pinned))
                _stop_bridge(pid, pinned, record)
                validate()
            if sig is None:
                result = _quit_session(quit_socket, pid)
            else:
                (os.killpg if group else os.kill)(pid, sig)
                result = "SENT"
        except (FileNotFoundError, ProcessLookupError):
            # No positive ownership evidence means wait only, within the original budget.
            remaining = sum(limit for _, limit in stages[index:])
            record("LEADER_GONE" if group else "PID_GONE", action=action)
            if pinned:
                for residual_signal, budget in stages[index:]:
                    sent = _signal_pinned(pid, pinned, residual_signal)
                    record("PIDFD_SENT", action=residual_signal.name, pids=sent)
                    if gone_within(budget):
                        record("DRAINED", action=residual_signal.name)
                        return True
                record("MEMBERS_REMAIN", action=action)
                return False
            done = gone_within(remaining)
            record("DRAINED" if done else "MEMBERS_REMAIN", action=action)
            return done
        record("AFTER", action=action, result=result)
        if gone_within(grace):
            record("EMPTY", action=action)
            return True
        record("GRACE_EXPIRED", action=action)
    return False


def check_service_provider(
        name: str, expected_type: str, expected_node: str,
        timeout_s: float = 10.0) -> dict:
    import rclpy
    owns_context = not rclpy.ok()
    if owns_context:
        rclpy.init(args=None)
    node = rclpy.create_node("tag_ch2_e1_service_identity_guard")
    try:
        deadline = time.monotonic() + timeout_s
        last = "not observed"
        while time.monotonic() < deadline:
            count = node.count_services(name)
            graph_types = dict(node.get_service_names_and_types()).get(name, [])
            node_name = expected_node.rsplit("/", 1)[-1]
            namespace = expected_node[: -(len(node_name) + 1)] or "/"
            try:
                owned = dict(
                    node.get_service_names_and_types_by_node(node_name, namespace)).get(name, [])
            except Exception as error:
                owned = []
                last = f"owner lookup: {error}"
            if count == 1 and expected_type in graph_types and expected_type in owned:
                return {"name": name, "count": count, "type": expected_type, "node": expected_node}
            last = f"count={count} graph_types={graph_types} owner_types={owned}; {last}"
            rclpy.spin_once(node, timeout_sec=0.1)
        raise ValueError(f"service identity invalid after {timeout_s}s: {last}")
    finally:
        node.destroy_node()
        if owns_context:
            rclpy.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    manifest = sub.add_parser("validate-manifest")
    manifest.add_argument("path", type=Path)
    manifest.add_argument("--algorithm-sha", required=True)
    manifest.add_argument("--explorer-sha", required=True)
    process = sub.add_parser("process-test")
    process.add_argument("pid", type=int)
    capture = sub.add_parser("capture-process")
    capture.add_argument("--basename", required=True)
    capture.add_argument("--role", choices=("explorer", "tag_ch2"), required=True)
    capture.add_argument("--manifest", required=True, type=Path)
    capture.add_argument("--algorithm-sha", required=True)
    capture.add_argument("--explorer-sha", required=True)
    capture.add_argument("--output", required=True, type=Path)
    capture_pid = sub.add_parser("capture-pid")
    capture_pid.add_argument("pid", type=int)
    capture_pid.add_argument("--output", required=True, type=Path)
    capture_pid.add_argument("--process-group", action="store_true")
    terminate = sub.add_parser("terminate-identity")
    terminate.add_argument("path", type=Path)
    terminate.add_argument("--owner-pid", type=int)
    terminate.add_argument("--trace", type=Path)
    terminate.add_argument("--quit-socket")
    terminate.add_argument("--timeout", type=float, default=5.0)
    service = sub.add_parser("check-service")
    service.add_argument("--name", required=True)
    service.add_argument("--type", required=True)
    service.add_argument("--node", required=True)
    service.add_argument("--output", required=True, type=Path)
    service.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args()
    try:
        if args.command == "validate-manifest":
            validate_manifest(args.path, args.algorithm_sha, args.explorer_sha)
            print("MANIFEST_VALID")
        elif args.command == "process-test":
            identity = process_identity(args.pid)
            print(json.dumps(identity, sort_keys=True))
            if not bounded_terminate(identity):
                raise ValueError("bounded termination failed")
            print("PROCESS_TERMINATED")
        elif args.command == "capture-process":
            manifest_data = validate_manifest(
                args.manifest, args.algorithm_sha, args.explorer_sha)
            identity = capture_project_process(args.basename, args.role, manifest_data)
            args.output.write_text(json.dumps(identity, indent=2, sort_keys=True) + "\n")
            print("PROCESS_IDENTITY_VALID")
        elif args.command == "capture-pid":
            identity = capture_group(args.pid) if args.process_group else process_identity(args.pid)
            if args.process_group and identity["ppid"] != os.getppid():
                raise ValueError("group leader is not a child of the runner")
            args.output.write_text(json.dumps(identity, indent=2, sort_keys=True) + "\n")
            print("PROCESS_IDENTITY_CAPTURED")
        elif args.command == "terminate-identity":
            identity = json.loads(args.path.read_text())
            def trace(event, **fields):
                if args.trace:
                    row = dict(monotonic_ns=time.monotonic_ns(), event=event,
                               identity_file=args.path.name, identity=identity, **fields)
                    with args.trace.open("a") as stream:
                        print(json.dumps(row, sort_keys=True), file=stream)

            try:
                if (args.owner_pid is not None and identity.get("termination_scope") == "process_group"
                        and identity.get("ppid") != args.owner_pid):
                    raise ValueError("group owner mismatch")
                if args.quit_socket and (not args.owner_pid or args.path.name != "control_session_identity.json"):
                    raise ValueError("QUIT requires control session ownership")
                benchmark = (args.path.name == "benchmark_process_identity.json"
                             and args.owner_pid is not None and args.owner_pid == identity.get("ppid")
                             and args.trace is not None and not args.quit_socket)
                if not bounded_terminate(identity, args.timeout, trace=trace, quit_socket=args.quit_socket,
                                         owned_benchmark=benchmark):
                    raise ValueError("bounded termination failed")
            except (ValueError, OSError, KeyError) as exc:
                trace("FAILED", reason=str(exc))
                raise
            print("PROCESS_TERMINATED")
        else:
            result = check_service_provider(
                args.name, args.type, args.node, args.timeout)
            args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
            print("SERVICE_IDENTITY_VALID")
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"RUNTIME_GUARD_FAILED: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
