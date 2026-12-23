#!/usr/bin/env python3
"""Isolated ROS-domain test of the production parameter gate."""
import pathlib
import os
import subprocess
import tempfile
import threading
import time
import unittest

import rclpy
from rclpy.context import Context
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter

from prestart_parameter_gate import expected_parameters


ROOT = pathlib.Path(__file__).resolve().parents[2]
REVISION = "a" * 40


def node_from_specs(name, specs, context):
    values = {item.name: item.value for item in specs}
    overrides = [Parameter(key, value=value) for key, value in values.items()]
    return Node(name.lstrip("/"), namespace="/", parameter_overrides=overrides,
                allow_undeclared_parameters=True, automatically_declare_parameters_from_overrides=True,
                context=context)


class PrestartParameterGateRosTest(unittest.TestCase):
    def run_gate(self, mode):
        domain_id = int(os.environ.get("ROS_DOMAIN_ID", "42"))
        context = Context()
        rclpy.init(context=context, domain_id=domain_id)
        expected = expected_parameters(
            mode,
            ROOT / "scripts/e2/config" / {
                "ORIGINAL_MRTSP": "original_mrtsp_explorer.yaml",
                "HEURISTIC_DP_ONLINE": "tag_ch2_online_explorer_heuristic.yaml",
                "TWO_STAGE_OURS_ONLINE": "tag_ch2_online_explorer_ours.yaml",
            }[mode],
            ROOT / "scripts/e2/e2_pilot_configuration.json",
            REVISION, "ROS-GATE-1", "/tmp/ROS-GATE-1")
        nodes = [node_from_specs("frontier_explorer", expected["/frontier_explorer"], context)]
        if mode != "ORIGINAL_MRTSP":
            nodes.append(node_from_specs(
                "tag_ch2_online_decision_node", expected["/tag_ch2_online_decision_node"], context))
        executor = MultiThreadedExecutor(context=context)
        for node in nodes:
            executor.add_node(node)
        thread = threading.Thread(target=executor.spin, daemon=True)
        thread.start()
        time.sleep(1.0)
        with tempfile.TemporaryDirectory(prefix="tag_ch2_prestart_ros_gate_") as directory:
            output_path = pathlib.Path(directory) / "readback.json"
            result = subprocess.run([
                "python3", str(ROOT / "scripts/e1/prestart_parameter_gate.py"),
                "--mode", mode,
                "--explorer-yaml", str(ROOT / "scripts/e2/config" / {
                    "ORIGINAL_MRTSP": "original_mrtsp_explorer.yaml",
                    "HEURISTIC_DP_ONLINE": "tag_ch2_online_explorer_heuristic.yaml",
                    "TWO_STAGE_OURS_ONLINE": "tag_ch2_online_explorer_ours.yaml",
                }[mode]),
                "--e2-configuration", str(ROOT / "scripts/e2/e2_pilot_configuration.json"),
                "--source-revision", REVISION, "--run-id", "ROS-GATE-1",
                "--output-directory", "/tmp/ROS-GATE-1", "--output", str(output_path),
                "--timeout-s", "5"], capture_output=True, text=True,
                env={**os.environ, "ROS_DOMAIN_ID": str(domain_id)})
            result.readback = output_path.read_text() if output_path.exists() else "NO_READBACK"
        executor.shutdown()
        thread.join(timeout=5)
        for node in nodes:
            node.destroy_node()
        rclpy.shutdown(context=context)
        return result

    def test_heuristic_formal_ros_readback_passes(self):
        result = self.run_gate("HEURISTIC_DP_ONLINE")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + result.readback)

    def test_ours_formal_ros_readback_passes(self):
        result = self.run_gate("TWO_STAGE_OURS_ONLINE")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + result.readback)

    def test_original_does_not_require_online_node(self):
        result = self.run_gate("ORIGINAL_MRTSP")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + result.readback)


if __name__ == "__main__":
    unittest.main(verbosity=2)
