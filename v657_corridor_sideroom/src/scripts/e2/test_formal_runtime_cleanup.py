"""Real host wrapper, isolated registrar and command doubles only."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.e2.test_ch2_formal_bookstore_source_gate import ROOT, _git, _init_temp_repo

STUB = r'''#!/usr/bin/python3
import hashlib, json, os, sys
from pathlib import Path
root = Path(os.environ["CASE_ROOT"])
case = root.name
args = sys.argv[1:]
cid = "a"*64
name = "tag_ch2_formal_s0_89001"
def finish(rc=0, text=""):
    with (root/"calls").open("a") as stream:
        print(json.dumps([args, rc]), file=stream)
    print(text)
    sys.exit(rc)
if Path(sys.argv[0]).name == "xdpyinfo":
    if case=="no_display": finish(1)
    finish(0 if os.environ["DISPLAY"] == ":0" and os.environ["XAUTHORITY"] == "/run/user/1000/gdm/Xauthority" else 99)
if args[:2] == ["image","inspect"]:
    finish(0,"sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59")
if args == ["ps","--format","{{.Names}}"]:
    finish(0, "tag_ch2_formal_existing" if case=="occupied" else "")
if args[0] == "create":
    (root/"argv").write_text(json.dumps(args))
    finish(1 if case=="create_fail" else 0, "bad" if case=="invalid" else cid)
started = (root/"started").exists()
removed = (root/"removed").exists()
status = "exited" if started else "created"
hanging = case in ("attach_timeout", "signal", "stop_fail", "foreign", "ready_timeout")
if hanging and started and not (root/"stopped").exists():
    status = "running"
if args == ["stop","--time","20",cid]:
    if case == "stop_fail":
        finish(1)
    (root/"stopped").touch()
    finish()
if args[:3] == ["ps","-a","--no-trunc"]:
    if removed and case=="daemon":
        finish(1)
    if removed and case=="collision":
        finish(0,"b"*64+" "+name+" created")
    if removed and case!="exists":
        finish()
    finish(0,("b"*64 if case=="wrong" else cid)+" "+name+" "+("running" if case=="busy" else status))
if args == ["inspect",cid]:
    if removed and case=="ready_inspect_timeout":
        finish(124)
    if removed or case=="first" or (started and case=="end"):
        finish(1)
    a = json.loads((root/"argv").read_text())
    env = [a[i+1] for i,x in enumerate(a) if x=="-e"]
    mounts = []
    for i,x in enumerate(a):
        if x=="-v":
            src,dst,mode=a[i+1].split(":")
            mounts.append(dict(Source=src,Destination=dst,RW=mode=="rw",Type="bind"))
    if case=="domain": env.append("ROS_DOMAIN_ID=224")
    if case=="missing": mounts.pop()
    if case=="duplicate": mounts.append(mounts[0])
    if case=="source": mounts[-1]["Source"]="/wrong"
    if case=="rw": mounts[4]["RW"]=False
    if case=="malformed": mounts[0]=None
    record=dict(Id="b"*64 if case=="wrong" else cid,Name="/"+name,State=dict(Status=status,Running=status=="running"),
        Image=dict(x.split("=",1) for x in env)["TAG_CH2_IMAGE_ID"],
        HostConfig=dict(Runtime="bad" if case=="g0" else "runc",NetworkMode="bridge",ShmSize=1073741824),
        Config=dict(User="",Env=env),Mounts=mounts)
    if started and case in ("end_wrong","foreign"): record["Id"]="b"*64
    finish(0,json.dumps([record]))
if args == ["start","-a",cid]:
    (root/"started").touch()
    if hanging:
        import time, signal
        with (root/"calls").open("a") as stream:
            print(json.dumps([args, None]), file=stream)
        print("attach pending", flush=True)
        if case=="signal":
            parent = Path("/proc",str(os.getppid()),"status").read_text()
            os.kill(int(parent.split("PPid:")[1].split()[0]),signal.SIGTERM)
        time.sleep(30)
    if case.startswith("ready"):
        ep=root/"ev"/"episode"
        ep.mkdir(parents=True)
        def emit(path,data):
            path.write_text(json.dumps(data))
        result=ep/"readiness_only_result.json"
        emit(result,dict(status="READY_NO_START",cleanup_status="PASS",start_request_state="NOT_SENT",explorer_start_sent=False))
        for base in (ep,ep.parent):
            emit(base/"critical_evidence_index.json",dict(files={str(result.relative_to(base)):dict(sha256=hashlib.sha256(result.read_bytes()).hexdigest())}))
        emit(ep/"episode_request.json",dict(status="READINESS_ONLY",formal_episode_admission="NOT_ADMITTED"))
        emit(ep/"runner_invocation_status.json",dict(runner_exit_code=0))
        emit(ep/"metric_finalization_status.json",dict(metric_finalization_status="NOT_APPLICABLE",episode_final_admission="NOT_APPLICABLE"))
    finish(17 if case=="nonzero" else 0)
if args == ["rm",cid]:
    (root/"removed").touch()
    finish(1 if case=="remove" else 0)
finish(99)
'''


class WrapperTests(unittest.TestCase):
    def test_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix="wrapper test ") as tmp:
            base = Path(tmp)
            repo = _init_temp_repo(base)
            rel = "scripts/c4/check_and_reserve_run_identity.py"
            registrar = repo / rel
            registrar.parent.mkdir()
            src = (ROOT / rel).read_text()
            default = "/home/robot/TAG_CH2_RUN_ID_REGISTRY.json"
            self.assertEqual(src.count(default), 1)
            registrar.write_text(src.replace(default, str(base / "registry.json")))
            monitor = repo / "scripts/e2/formal_attach.py"
            self.assertIn("ATTACH_SECONDS = 2100", monitor.read_text())
            monitor.write_text(monitor.read_text().replace("ATTACH_SECONDS = 2100", "ATTACH_SECONDS = 0.65"))
            _git(repo, "add", rel, str(monitor))
            _git(repo, "commit", "-m", "fixture only")
            (base / "deployment_manifest.json").write_text(json.dumps(
                {"algorithm_source_sha": _git(repo, "rev-parse", "HEAD")}))
            for tool in ("docker", "xdpyinfo"):
                (base / tool).write_text(STUB)
                (base / tool).chmod(0o700)
            for tool in ("git", "python3", "dirname", "basename", "id", "mkdir", "grep", "timeout"):
                (base / tool).symlink_to("/usr/bin/" + tool)
            early = "first g0 domain missing duplicate source rw malformed wrong".split()
            hangs = "attach_timeout signal stop_fail foreign ready_timeout".split()
            exits = "create_fail invalid normal ready ready_inspect_timeout nonzero end end_wrong remove exists daemon collision busy".split()
            for case in ["no_display", "occupied"] + early + hangs + exits:
                with self.subTest(case=case):
                    root = base / case
                    root.mkdir()
                    registry = base / "registry.json"
                    if registry.exists():
                        registry.rename(base / previous / "registry.json")
                    previous = case
                    mode = "--readiness-only" if case.startswith("ready") else "--real-execution-authorized"
                    proc = subprocess.run(["/bin/bash", "scripts/e2/run_ch2_formal_bookstore.sh",
                        mode, "--deployment", tmp, "--evidence", str(root / "ev"),
                        "--run-id", "89001", "--algorithm", "full_plancost", "--seed", "42"],
                        cwd=repo, env=dict(PATH=tmp, CASE_ROOT=str(root), PYTHONDONTWRITEBYTECODE="1"),
                        capture_output=True, text=True, timeout=10)
                    self.assertEqual(proc.returncode, {"normal": 0, "ready": 0, "nonzero": 17}.get(case, 78), proc.stderr)
                    calls = [json.loads(line) for line in (root / "calls").read_text().splitlines()]
                    print(case, proc.returncode, [args[0] for args, _ in calls if args], flush=True)
                    self.assertNotIn(99, [rc for _, rc in calls])
                    ops = [args[0] for args, _ in calls if args]
                    if case in ("no_display","occupied"):
                        reason = "BLOCKED_X11_ACCESS" if case=="no_display" else "RUNTIME_CONTAINER_CONFLICT"
                        self.assertIn(reason, proc.stderr)
                        self.assertNotIn("create", ops)
                        continue
                    self.assertEqual(ops[:3], ["image", "ps", "create"])
                    if case in ("create_fail", "invalid"):
                        self.assertEqual(len(ops), 3)
                        continue
                    self.assertEqual(ops[3], "inspect")
                    self.assertEqual(ops.count("start"), int(case not in early))
                    self.assertEqual(ops.count("rm"), int(case not in ("wrong", "busy", "end_wrong", "foreign", "stop_fail")))
                    if "rm" in ops:
                        self.assertEqual(ops[-3:], ["rm", "inspect", "ps"])
                    if case not in early:
                        self.assertEqual(ops[4:6], ["start", "inspect"])
                    if case in hangs:
                        audit = json.loads((root/"ev.attach.json").read_text())
                        self.assertEqual(audit["reason"], "INTERRUPTED" if case=="signal" else "TIMEOUT")
                        self.assertLess(audit["elapsed_s"], 4)
                        self.assertIn("attach pending", (root/"ev.container.log").read_text())
                        self.assertIn("Start=UNKNOWN", (root/"ev.blocked").read_text())
                        self.assertEqual(ops.count("stop"), int(case!="foreign"))
                        if case=="stop_fail":
                            self.assertIn("stop_exit=1", (root/"ev.blocked").read_text())
                        if case=="ready_timeout":
                            self.assertEqual(json.loads((root/"ev.readiness_final.json").read_text())["status"], "FAILED")
                    if case not in early:
                        self.assertEqual((root/"ev.blocked").exists(), case not in ("normal","ready"))
                    if case == "ready":
                        self.assertEqual(json.loads((root / "ev.readiness_final.json").read_text())["status"], "READY_NO_START")
                    if case == "ready_inspect_timeout":
                        result = json.loads((root / "ev.readiness_final.json").read_text())
                        self.assertEqual(result["status"], "FAILED")
                        self.assertFalse(result["outer_cleanup_checks"]["container_absent"])
                        self.assertIn("absent_verified=false", (root/"ev.cleanup.txt").read_text())
                    if case in early and case not in ("first", "malformed"):
                        self.assertIn("G0_RUNTIME_COMPARISON_FAILED", proc.stderr)
                    self.assertTrue((root / "ev.cleanup.txt").exists())
