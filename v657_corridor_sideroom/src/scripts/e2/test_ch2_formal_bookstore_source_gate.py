#!/usr/bin/env python3
"""Isolated tests for scripts/e2/run_ch2_formal_bookstore.sh deployment source gate."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT_SRC = ROOT / "scripts/e2/run_ch2_formal_bookstore.sh"


def _git(repo: pathlib.Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args],
        text=True,
    ).strip()


def _init_temp_repo(root: pathlib.Path, omit=None) -> pathlib.Path:
    repo = root / "algo_repo"
    repo.mkdir(parents=True, exist_ok=True)
    for rel in (
        "scripts/e2/run_ch2_formal_bookstore.sh",
        "scripts/e2/formal_runtime_environment.py",
        "scripts/e2/formal_attach.py",
        "scripts/e2/validate_ch2_formal_bookstore.py",
        "scripts/e2/multistart_contract.py",
        "scripts/e2/e2_pilot_configuration.json",
        "scripts/e2/e2_experiment_config.py",
        "scripts/e1/prestart_parameter_gate.py",
        "scripts/e2/config/original_mrtsp_explorer.yaml",
        "scripts/e2/config/tag_ch2_online_explorer_heuristic.yaml",
        "scripts/e2/config/tag_ch2_online_explorer_ours.yaml",
        "scripts/e2/config/tag_ch2_online_explorer_full_plancost_dp.yaml",
        "scripts/e2/config/tag_ch2_online_explorer_full_plancost_da.yaml",
        "scripts/e2/config/tag_ch2_online_explorer_full_plancost_direction.yaml",
        "scripts/e2/config/tag_ch2_online_explorer_full_plancost_da_direction.yaml",
        "scripts/e2/config/bookstore_multistart_starts.json",
        "scripts/e2/config/bookstore_roi_definition.json",
    ):
        if rel == omit:
            continue
        dst = repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, dst)
    (repo / "scripts/__init__.py").write_text("", encoding="utf-8")
    (repo / "scripts/e1/__init__.py").write_text("", encoding="utf-8")
    (repo / "scripts/e2/__init__.py").write_text("", encoding="utf-8")
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


class FormalBookstoreSourceGateTests(unittest.TestCase):
    def _run_gate(
        self,
        repo: pathlib.Path,
        deployment: pathlib.Path,
        evidence: pathlib.Path,
        runtime_checkout: pathlib.Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        cmd = [
            "bash",
            str(repo / "scripts/e2/run_ch2_formal_bookstore.sh"),
            "--preflight",
            "--deployment",
            str(deployment),
            "--evidence",
            str(evidence),
            "--run-id",
            "89001",
            "--algorithm",
            "full_plancost",
            "--seed",
            "42",
            "--start",
            "S0",
        ]
        if runtime_checkout is not None:
            cmd.extend(["--runtime-checkout", str(runtime_checkout)])
        stub_dir = repo.parent / "external_command_stubs"
        stub_dir.mkdir(parents=True, exist_ok=True)
        docker_stub = stub_dir / "docker"
        docker_stub.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"$R1_DOCKER_STUB_LOG\"\n"
            "echo R1_DOCKER_BLOCKED >&2\n"
            "exit 97\n",
            encoding="utf-8",
        )
        docker_stub.chmod(0o700)
        env = os.environ.copy()
        env["PATH"] = f"{stub_dir}:{env['PATH']}"
        env["R1_DOCKER_STUB_LOG"] = str(repo.parent / "docker_stub.log")
        return subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True)

    def test_matching_deployment_passes_source_gate_and_reaches_downstream_static_gate(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            repo = _init_temp_repo(tmp)
            sha = _git(repo, "rev-parse", "HEAD")
            dep = tmp / "deployment"
            dep.mkdir()
            (dep / "deployment_manifest.json").write_text(
                json.dumps({"algorithm_source_sha": sha}), encoding="utf-8"
            )
            ev = tmp / "ev_ok"
            proc = self._run_gate(repo, dep, ev)
            # Downstream validate_ch2_formal_bookstore runs and writes static_gate.json
            # (it passes static gate and then stops at docker/identity or later, proving
            # the source delta gate passed cleanly without false rejection).
            self.assertNotIn("PRODUCTION_SOURCE_DELTA_FROM_DEPLOYMENT", proc.stderr)
            self.assertNotIn("DEPLOYMENT_SOURCE_DIFF_FAILED", proc.stderr)
            self.assertNotIn("DEPLOYMENT_MANIFEST_SHA_MISMATCH", proc.stderr)
            self.assertTrue(
                (tmp / "ev_ok.static_gate.json").is_file(),
                f"exit={proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
            )
            static_gate = json.loads((tmp / "ev_ok.static_gate.json").read_text(encoding="utf-8"))
            self.assertEqual(static_gate["status"], "PASS_STATIC")
            self.assertEqual(static_gate["algorithm_id"], "FULL_PLANCOST_DA_DIRECTION_V1")

    def test_source_gate_checks_untracked_yaml_and_dirty_config_on_both_sides(self):
        for role in ("repo", "runtime_checkout"):
            for change in ("untracked", "dirty"):
                with self.subTest(role=role, change=change), tempfile.TemporaryDirectory() as d:
                    root = pathlib.Path(d)
                    repo = _init_temp_repo(root)
                    rel = "scripts/e2/config/tag_ch2_online_explorer_full_plancost_dp.yaml"
                    if change == "untracked":
                        # Start from a snapshot predating the new YAML.
                        _git(repo, "rm", rel)
                        _git(repo, "commit", "-m", "fixture without DP YAML")
                    runtime = root / "runtime"
                    shutil.copytree(repo, runtime)
                    target = repo if role == "repo" else runtime
                    if change == "untracked":
                        shutil.copyfile(ROOT / rel, target / rel)
                        reason = f"PRODUCTION_SOURCE_UNTRACKED:{role}:{rel}"
                    else:
                        with (target / "scripts/e2/e2_experiment_config.py").open("a") as f:
                            f.write("\n# local change\n")
                        reason = f"PRODUCTION_SOURCE_DIRTY_UNCOMMITTED:{role}"
                    (root / "deployment_manifest.json").write_text(json.dumps({
                        "algorithm_source_sha": _git(runtime, "rev-parse", "HEAD")
                    }))
                    proc = self._run_gate(repo, root, root / "ev", runtime)
                    self.assertEqual(proc.returncode, 78, proc.stderr)
                    self.assertIn(reason, proc.stderr)
                    self.assertFalse((root / "ev.static_gate.json").exists())
                    self.assertFalse((root / "docker_stub.log").exists())

    def test_each_full_plancost_yaml_commit_is_rejected_by_source_delta_gate(self):
        yaml_paths = (
            "scripts/e2/formal_runtime_environment.py",
            "scripts/e2/formal_attach.py",
            "scripts/e2/e2_experiment_config.py",
            "scripts/e2/config/tag_ch2_online_explorer_full_plancost_dp.yaml",
            "scripts/e2/config/tag_ch2_online_explorer_full_plancost_da.yaml",
            "scripts/e2/config/tag_ch2_online_explorer_full_plancost_direction.yaml",
            "scripts/e2/config/tag_ch2_online_explorer_full_plancost_da_direction.yaml",
        )
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            for index, relative_path in enumerate(yaml_paths):
                case = root / f"mutation_{index}"
                case.mkdir()
                repo = _init_temp_repo(case)
                base_sha = _git(repo, "rev-parse", "HEAD")
                runtime_repo = case / "runtime_repo"
                shutil.copytree(repo, runtime_repo)
                deployment = case / "deployment"
                deployment.mkdir()
                (deployment / "deployment_manifest.json").write_text(
                    json.dumps({"algorithm_source_sha": base_sha}), encoding="utf-8"
                )
                yaml_path = repo / relative_path
                yaml_path.write_text(
                    yaml_path.read_text(encoding="utf-8") + "\n# R1 mutation\n",
                    encoding="utf-8",
                )
                _git(repo, "add", relative_path)
                _git(repo, "commit", "-m", f"modify {pathlib.Path(relative_path).name}")

                evidence = case / "ev_delta"
                proc = self._run_gate(repo, deployment, evidence, runtime_checkout=runtime_repo)
                self.assertEqual(
                    proc.returncode,
                    78,
                    f"{relative_path}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
                )
                self.assertIn("PRODUCTION_SOURCE_DELTA_FROM_DEPLOYMENT", proc.stderr)
                self.assertIn(pathlib.Path(relative_path).name, proc.stderr)
                self.assertFalse(evidence.exists())
                self.assertFalse((case / "ev_delta.static_gate.json").exists())

    def test_unresolvable_runtime_sha_in_repo_fails_with_diff_error_not_empty_stdout(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            repo = _init_temp_repo(tmp)
            # Create an unrelated runtime repo whose HEAD SHA does not exist in `repo`
            runtime_repo = _init_temp_repo(tmp / "other")
            (runtime_repo / "README.txt").write_text("unrelated\n", encoding="utf-8")
            _git(runtime_repo, "add", "README.txt")
            _git(runtime_repo, "commit", "-m", "unrelated commit")
            foreign_sha = _git(runtime_repo, "rev-parse", "HEAD")

            dep = tmp / "deployment"
            dep.mkdir()
            (dep / "deployment_manifest.json").write_text(
                json.dumps({"algorithm_source_sha": foreign_sha}), encoding="utf-8"
            )
            ev = tmp / "ev_bad_diff"
            proc = self._run_gate(repo, dep, ev, runtime_checkout=runtime_repo)
            self.assertEqual(proc.returncode, 78)
            self.assertIn("DEPLOYMENT_SOURCE_DIFF_FAILED", proc.stderr)
            self.assertFalse(ev.exists())
            self.assertFalse((tmp / "ev_bad_diff.static_gate.json").exists())

    def test_manifest_sha_mismatch_is_rejected_with_exit_78(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            repo = _init_temp_repo(tmp)
            dep = tmp / "deployment"
            dep.mkdir()
            (dep / "deployment_manifest.json").write_text(
                json.dumps({"algorithm_source_sha": "0" * 40}), encoding="utf-8"
            )
            ev = tmp / "ev_manifest_mismatch"
            proc = self._run_gate(repo, dep, ev)
            self.assertEqual(proc.returncode, 78)
            self.assertIn("DEPLOYMENT_MANIFEST_SHA_MISMATCH", proc.stderr)
            self.assertFalse(ev.exists())
            self.assertFalse((tmp / "ev_manifest_mismatch.static_gate.json").exists())

    def test_dirty_uncommitted_repo_is_rejected_even_when_manifest_matches_head(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            repo = _init_temp_repo(tmp)
            sha = _git(repo, "rev-parse", "HEAD")
            dep = tmp / "deployment"
            dep.mkdir()
            (dep / "deployment_manifest.json").write_text(
                json.dumps({"algorithm_source_sha": sha}), encoding="utf-8"
            )
            cfg = repo / "scripts/e2/e2_pilot_configuration.json"
            cfg.write_text(cfg.read_text(encoding="utf-8") + " ", encoding="utf-8")
            ev = tmp / "ev_dirty"
            proc = self._run_gate(repo, dep, ev)
            self.assertEqual(proc.returncode, 78)
            self.assertIn("PRODUCTION_SOURCE_DIRTY_UNCOMMITTED:repo", proc.stderr)
            self.assertFalse(ev.exists())


    def test_environment_module_drift(self):
        rel = "scripts/e2/formal_runtime_environment.py"
        for role in ("repo", "runtime_checkout"):
            for kind in ("untracked", "dirty", "staged"):
                with self.subTest(role=role, kind=kind), tempfile.TemporaryDirectory() as d:
                    root = pathlib.Path(d)
                    repo = _init_temp_repo(root, rel if kind == "untracked" else None)
                    runtime = root / "runtime"
                    shutil.copytree(repo, runtime)
                    target = repo if role == "repo" else runtime
                    (target / rel).write_text((ROOT / rel).read_text() + "\n# mutation\n")
                    if kind == "staged":
                        _git(target, "add", rel)
                    (root / "deployment_manifest.json").write_text(json.dumps({
                        "algorithm_source_sha": _git(runtime, "rev-parse", "HEAD")}))
                    proc = self._run_gate(repo, root, root / "ev", runtime)
                    code = "UNTRACKED" if kind == "untracked" else "DIRTY_UNCOMMITTED"
                    self.assertEqual(proc.returncode, 78)
                    self.assertIn(f"PRODUCTION_SOURCE_{code}:{role}", proc.stderr)
                    self.assertFalse((root / "docker_stub.log").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
