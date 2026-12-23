import os
import signal
import subprocess
import tempfile
import time
import unittest
import rclpy
from geometry_msgs.msg import Pose, TransformStamped
from nav_msgs.msg import OccupancyGrid
from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionServer
from std_msgs.msg import Bool
from tf2_ros import StaticTransformBroadcaster
from external import me_command, me_status, wfd


def grid():
    g = OccupancyGrid()
    g.header.frame_id = 'map'
    g.info.width, g.info.height, g.info.resolution = 24, 16, 1.
    g.data = [-1 if x < 4 or x >= 18 else 0 for y in range(16) for x in range(24)]
    return g


class Tests(unittest.TestCase):
    def test_wfd(self):
        g, p = grid(), Pose()
        p.position.x, p.position.y = 6., 8.
        log = rclpy.logging.get_logger('test')
        self.assertEqual(wfd(g,p,log), (18.5,8.5))
        g.data = [0]*384
        self.assertIsNone(wfd(g,p,log))
        for x,y in [(24.,8.),(6.,16.)]:
            p.position.x, p.position.y = x,y
            with self.assertRaisesRegex(Exception,'Out of bounds'):
                wfd(g,p,log)
        g.data = [-1]*384
        with self.assertRaisesRegex(ValueError,'INVALID_GRID'):
            wfd(g,p,log)

    def test_protocol(self):
        log = 'ME_SUBMIT 1 2\nME_ACCEPT a\nME_END ALL_BLACKLISTED\nME_CANCEL_ACK 0\n'
        with self.assertRaisesRegex(ValueError,'PRESTART_ACTION'):
            me_status(log,False)
        self.assertIsNone(me_status(log,True))
        self.assertIsNone(me_status(log+'ME_TERMINAL b 4',True))
        self.assertEqual(me_status(log+'ME_TERMINAL a 6',True),'ALL_BLACKLISTED')

    def test_real_node_synthetic_navigation(self):
        rclpy.init()
        node = rclpy.create_node('fixture')
        g = grid()
        actions = []
        def execute(handle):
            actions.append(handle.request.pose.pose)
            handle.succeed()
            return NavigateToPose.Result()
        server = ActionServer(node,NavigateToPose,'navigate_to_pose',execute_callback=execute)
        pub = node.create_publisher(OccupancyGrid,'map',10)
        resume = node.create_publisher(Bool,'explore/resume',10)
        tf = StaticTransformBroadcaster(node)
        t = TransformStamped()
        t.header.frame_id, t.child_frame_id = 'map','base_footprint'
        t.transform.translation.x,t.transform.translation.y = 6.,8.
        tf.sendTransform(t)
        with tempfile.TemporaryFile() as out:
            proc = subprocess.Popen(me_command(),stdout=out,stderr=out,start_new_session=True)
            try:
                def pump(duration, check):
                    deadline = time.monotonic()+duration
                    while time.monotonic()<deadline:
                        pub.publish(g)
                        rclpy.spin_once(node,timeout_sec=.05)
                        log = os.pread(out.fileno(),30000,0).decode()
                        if check(log):
                            return log
                        self.assertIsNone(proc.poll(),log)
                    self.fail(log)
                pump(18,lambda s:'ME_WAITING_FOR_START' in s and resume.get_subscription_count()==1)
                start = time.monotonic()
                log = pump(7.5,lambda s:time.monotonic()-start>7.)
                self.assertIsNone(me_status(log,False))
                self.assertFalse(actions)
                resume.publish(Bool(data=True))
                pump(5,lambda s:bool(actions))
                g.data = [0]*384
                log = pump(14,lambda s:'ME_CANCEL_ACK' in s)
                self.assertEqual(me_status(log,True),'EMPTY_VALID',log)
                self.assertEqual(len(actions),1)
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid,signal.SIGINT)
                proc.wait(timeout=6)
                server.destroy()
                node.destroy_node()
                rclpy.shutdown()
