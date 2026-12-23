import json
import pathlib
import subprocess
import tempfile
import unittest

from scripts.e2.formal_runtime_environment import compare_runtime_environment


def valid_record():
    return {
        "Image": "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59",
        "HostConfig": {"Runtime": "runc", "NetworkMode": "bridge", "ShmSize": 1073741824},
        "Config": {
            "User": "1000:1000",
            "Env": [
                "ROS_LOCALHOST_ONLY=0",
                "DISPLAY=:0",
                "XAUTHORITY=/tmp/c1_xauth",
                "LIBGL_ALWAYS_SOFTWARE=0",
                "NVIDIA_DRIVER_CAPABILITIES=all",
                "QT_X11_NO_MITSHM=1",
            ],
        },
        "Mounts": [{"Destination": "/tmp/c1_xauth", "RW": False}],
    }


class FormalRuntimeEnvironmentTests(unittest.TestCase):
    def test_valid_fixture_matches_frozen_contract(self):
        result = compare_runtime_environment(valid_record(), "--readiness-only")
        self.assertTrue(result["pass"])
        self.assertTrue(result["xauthority_read_only"])
        self.assertEqual(result["actual_rmw"], "NOT_VERIFIED_UNTIL_CAPTURE_DIRECT_QUERY")

    def test_each_frozen_field_rejects_a_mutation(self):
        mutations = {
            "Image": "sha256:wrong",
            "Runtime": "other",
            "NetworkMode": "host",
            "ShmSize": 1,
        }
        for field, value in mutations.items():
            record = valid_record()
            if field == "Image":
                record[field] = value
            else:
                record["HostConfig"][field] = value
            with self.subTest(field=field):
                self.assertFalse(compare_runtime_environment(record, "--readiness-only")["pass"])
        for variable in ("ROS_LOCALHOST_ONLY", "DISPLAY", "XAUTHORITY", "LIBGL_ALWAYS_SOFTWARE", "NVIDIA_DRIVER_CAPABILITIES", "QT_X11_NO_MITSHM"):
            record = valid_record()
            record["Config"]["Env"] = [
                (entry if not entry.startswith(variable + "=") else variable + "=mutated")
                for entry in record["Config"]["Env"]
            ]
            with self.subTest(variable=variable):
                self.assertFalse(compare_runtime_environment(record, "--readiness-only")["pass"])

    def test_auth_mount_must_be_read_only_and_input_must_be_structured(self):
        record = valid_record()
        record["Mounts"][0]["RW"] = True
        self.assertFalse(compare_runtime_environment(record, "--readiness-only")["pass"])
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            inspect_path = root / "inspect.json"
            output_path = root / "comparison.json"
            inspect_path.write_text("[]")
            proc = subprocess.run(
                ["python3", "scripts/e2/formal_runtime_environment.py", "--inspect", str(inspect_path), "--output", str(output_path), "--mode=--readiness-only"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 78)
            self.assertFalse(output_path.exists())


if __name__ == "__main__":
    unittest.main()
