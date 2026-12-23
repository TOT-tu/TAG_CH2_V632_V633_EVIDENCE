#!/usr/bin/env python3
"""ROS graph behavior tests for the production E1 service identity guard."""
import threading
import time
import unittest

import rclpy
from rclpy.executors import SingleThreadedExecutor
from std_srvs.srv import Trigger

from runtime_guards import check_service_provider


class ServiceProviderGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rclpy.init(args=None)

    @classmethod
    def tearDownClass(cls):
        rclpy.shutdown()

    def setUp(self):
        self.executor = SingleThreadedExecutor()
        self.provider = rclpy.create_node("frontier_explorer")
        self.service = self.provider.create_service(
            Trigger, "/control_exploration", lambda request, response: response)
        self.executor.add_node(self.provider)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True)
        self.thread.start()
        time.sleep(0.15)

    def tearDown(self):
        self.executor.shutdown()
        self.thread.join(timeout=1.0)
        self.provider.destroy_node()

    def test_unique_provider_and_owner_pass(self):
        result = check_service_provider(
            "/control_exploration", "std_srvs/srv/Trigger", "/frontier_explorer", 1.0)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["node"], "/frontier_explorer")

    def test_duplicate_provider_is_rejected(self):
        duplicate = rclpy.create_node("unexpected_control_provider")
        duplicate_service = duplicate.create_service(
            Trigger, "/control_exploration", lambda request, response: response)
        self.executor.add_node(duplicate)
        try:
            time.sleep(0.15)
            with self.assertRaisesRegex(ValueError, "service identity invalid"):
                check_service_provider(
                    "/control_exploration", "std_srvs/srv/Trigger", "/frontier_explorer", 0.4)
        finally:
            self.executor.remove_node(duplicate)
            duplicate.destroy_service(duplicate_service)
            duplicate.destroy_node()


if __name__ == "__main__":
    unittest.main()
