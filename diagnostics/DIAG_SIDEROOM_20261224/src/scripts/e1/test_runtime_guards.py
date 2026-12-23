#!/usr/bin/env python3
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from runtime_guards import (
    bounded_terminate,
    capture_project_process,
    process_identity,
    sha256_file,
    validate_manifest,
)


class RuntimeGuardTests(unittest.TestCase):
    def test_manifest_accepts_and_rejects_artifact_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "artifact"
            artifact.write_bytes(b"debug artifact")
            explorer = root / "lib" / "frontier_exploration_ros2" / "frontier_explorer"
            explorer.parent.mkdir(parents=True)
            explorer.write_bytes(b"explorer")
            explorer.chmod(0o755)
            tag = root / "tag_ch2_online_decision_node"
            tag.write_bytes(b"tag")
            tag.chmod(0o755)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({
                "algorithm_source_sha": "a" * 40,
                "explorer_source_sha": "b" * 40,
                "build_configuration": "Debug",
                "expected_explorer_executable": str(explorer),
                "expected_tag_ch2_executable": str(tag),
                "critical_artifacts": [
                    {"path": str(explorer), "sha256": sha256_file(explorer), "process_role": "explorer"},
                    {"path": str(artifact), "sha256": sha256_file(artifact), "process_role": "explorer"},
                    {"path": str(tag), "sha256": sha256_file(tag), "process_role": "tag_ch2"}],
            }))
            validate_manifest(manifest, "a" * 40, "b" * 40)
            artifact.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                validate_manifest(manifest, "a" * 40, "b" * 40)

    def test_process_identity_and_bounded_exit(self):
        child = subprocess.Popen(["sleep", "30"])
        try:
            identity = process_identity(child.pid)
            self.assertTrue(identity["exe"].endswith("/sleep"))
            self.assertTrue(bounded_terminate(identity, 0.5))
            self.assertIsNotNone(child.poll())
        finally:
            if child.poll() is None:
                child.kill()

    def test_process_group_bounded_exit(self):
        child = subprocess.Popen(
            ["bash", "-c", "sleep 30 & wait"], start_new_session=True)
        try:
            identity = process_identity(child.pid, process_group=True)
            self.assertEqual(identity["pgid"], child.pid)
            self.assertTrue(bounded_terminate(identity, 0.5))
            child.wait(timeout=1.0)
        finally:
            if child.poll() is None:
                child.kill()

    def test_embedded_revision_is_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "library.so"
            artifact.write_bytes(b"prefix revision-123 suffix")
            explorer = root / "lib" / "frontier_exploration_ros2" / "frontier_explorer"; explorer.parent.mkdir(parents=True); explorer.write_bytes(b"e"); explorer.chmod(0o755)
            tag = root / "tag_ch2_online_decision_node"; tag.write_bytes(b"t"); tag.chmod(0o755)
            manifest = root / "manifest.json"
            payload = {
                "algorithm_source_sha": "a" * 40,
                "explorer_source_sha": "b" * 40,
                "build_configuration": "Debug",
                "expected_explorer_executable": str(explorer),
                "expected_tag_ch2_executable": str(tag),
                "critical_artifacts": [{"path": str(explorer), "sha256": sha256_file(explorer), "process_role": "explorer"}, {
                    "path": str(artifact),
                    "sha256": sha256_file(artifact),
                    "process_role": "explorer",
                    "required_revision": "revision-123",
                }, {"path": str(tag), "sha256": sha256_file(tag), "process_role": "tag_ch2"}],
            }
            manifest.write_text(json.dumps(payload))
            validate_manifest(manifest, "a" * 40, "b" * 40)
            payload["critical_artifacts"][0]["required_revision"] = "wrong"
            manifest.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "embedded revision mismatch"):
                validate_manifest(manifest, "a" * 40, "b" * 40)

    def test_capture_process_requires_unique_expected_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "tag_ch2_guard_test_sleep_unique"
            shutil.copy2("/bin/sleep", executable)
            child = subprocess.Popen([str(executable), "30"])
            try:
                manifest = {
                    "expected_explorer_executable": str(executable),
                    "expected_tag_ch2_executable": str(executable),
                    "critical_artifacts": [],
                }
                captured = capture_project_process(executable.name, "tag_ch2", manifest)
                self.assertEqual(captured["pid"], child.pid)
                self.assertEqual(captured["role"], "tag_ch2")
                manifest["expected_tag_ch2_executable"] = "/bin/false"
                with self.assertRaisesRegex(ValueError, "executable mismatch"):
                    capture_project_process(executable.name, "tag_ch2", manifest)
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait()

    def test_manifest_generator_maps_build_root_to_runtime_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            install = root / "install"
            explorer = install / "frontier_exploration_ros2" / "frontier_explorer"
            tag = install / "tag_ch2_online_decision_node"
            library = install / "libexplorer.so"
            explorer.parent.mkdir(parents=True)
            explorer.write_bytes(b"explorer")
            explorer.chmod(0o755)
            tag.write_bytes(b"a" * 40)
            tag.chmod(0o755)
            library.write_bytes(b"b" * 40)
            output = root / "manifest.json"
            subprocess.run([
                "python3", str(Path(__file__).with_name("create_deployment_manifest.py")),
                "--algorithm-sha", "a" * 40,
                "--explorer-sha", "b" * 40,
                "--explorer-executable", str(explorer),
                "--tag-ch2-executable", str(tag),
                "--explorer-library", str(library),
                "--install-root", str(install),
                "--runtime-install-root", "/evidence/deployment_ws/install",
                "--output", str(output),
            ], check=True)
            manifest = json.loads(output.read_text())
            self.assertEqual(
                manifest["expected_explorer_executable"],
                "/evidence/deployment_ws/install/frontier_exploration_ros2/frontier_explorer")
            self.assertTrue(all(
                item["path"].startswith("/evidence/deployment_ws/install/")
                for item in manifest["critical_artifacts"]))

    def test_manifest_generator_rejects_role_and_duplicate_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            install = root / "install"
            install.mkdir()
            explorer = install / "frontier_explorer"
            tag = install / "tag_ch2_online_decision_node"
            library = install / "libfrontier_exploration_ros2_node.so"
            for path, data in ((explorer, b"e"), (tag, b"t"), (library, b"l")):
                path.write_bytes(data)
            explorer.chmod(0o755)
            tag.chmod(0o755)
            command = ["python3", str(Path(__file__).with_name("create_deployment_manifest.py")),
                       "--algorithm-sha", "a" * 40, "--explorer-sha", "b" * 40,
                       "--explorer-executable", str(library), "--tag-ch2-executable", str(tag),
                       "--explorer-library", str(library), "--output", str(root / "bad.json")]
            result = subprocess.run(command, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("MANIFEST_ROLE_MISMATCH", result.stderr)

    def test_validate_manifest_rejects_duplicate_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            explorer = root / "lib" / "frontier_exploration_ros2" / "frontier_explorer"; explorer.parent.mkdir(parents=True); explorer.write_bytes(b"e"); explorer.chmod(0o755)
            tag = root / "tag_ch2_online_decision_node"; tag.write_bytes(b"t"); tag.chmod(0o755)
            library = root / "libfrontier_exploration_ros2_node.so"; library.write_bytes(b"l")
            item = lambda p, role: {"path": str(p), "sha256": sha256_file(p), "process_role": role, "must_be_loaded": True}
            payload = {"algorithm_source_sha": "a"*40, "explorer_source_sha": "b"*40,
                       "build_configuration":"Debug", "expected_explorer_executable":str(explorer),
                       "expected_tag_ch2_executable":str(tag),
                       "critical_artifacts":[item(explorer,"explorer"), item(library,"explorer"), item(library,"explorer"), item(tag,"tag_ch2")]}
            manifest = root / "manifest.json"; manifest.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "MANIFEST_DUPLICATE_ARTIFACT"):
                validate_manifest(manifest, "a"*40, "b"*40)


if __name__ == "__main__":
    unittest.main()
