"""Immutable C1 map and frozen TF publisher. No Action or dynamic-map clients."""
import argparse
import array
import math
from pathlib import Path

from c1_problem_reader import read_c1_problem, plain, c1

GEOMETRY_TOLERANCE = 1e-12  # rad / m; preserve input, never round/rewrite it


def check_geometry(meta):
    g = meta['geometry']
    x, y, z, w = meta['quaternion_xyzw']
    yaw = math.atan2(2 * (w*z + x*y), 1 - 2 * (y*y + z*z))
    c1.require(abs(sum(v*v for v in (x, y, z, w))-1) <= 1e-9 and
               abs(x) <= GEOMETRY_TOLERANCE and abs(y) <= GEOMETRY_TOLERANCE and
               abs(yaw) <= GEOMETRY_TOLERANCE and
               abs(g['origin_yaw']) <= GEOMETRY_TOLERANCE and
               abs(g['origin_z']) <= GEOMETRY_TOLERANCE, 'UNSUPPORTED_MAP_GEOMETRY')


def set_time(target, value):
    ns = int(value)
    c1.require(0 <= ns < 2**31 * 10**9, 'invalid ROS map time')
    target.sec, target.nanosec = divmod(ns, 10**9)


def restore_occupancy(problem):
    from nav_msgs.msg import OccupancyGrid
    meta = problem.loaded['maps']['occupancy']
    check_geometry(meta)
    g = meta['geometry']
    c1.require(len(problem.occupancy) == g['width'] * g['height'], 'invalid occupancy size')
    msg = OccupancyGrid()
    msg.header.frame_id = meta['frame_id']
    set_time(msg.header.stamp, meta['header_stamp_ns'])
    set_time(msg.info.map_load_time, meta['map_load_time_ns'])
    msg.info.width, msg.info.height, msg.info.resolution = g['width'], g['height'], g['resolution']
    for name in ('x', 'y', 'z'):
        setattr(msg.info.origin.position, name, g['origin_' + name])
    for name, value in zip(('x', 'y', 'z', 'w'), meta['quaternion_xyzw']):
        setattr(msg.info.origin.orientation, name, value)
    msg.data = array.array('b', problem.occupancy)
    # Read the actual ROS message back; not a parallel hand-built expected JSON.
    verify_occupancy(msg, problem)
    return msg


def verify_occupancy(msg, problem):
    meta = problem.loaded['maps']['occupancy']; g = meta['geometry']
    require = c1.require
    require(bytes(msg.data) == problem.occupancy, 'OCCUPANCY_LOSSLESS_RESTORE: bytes')
    require(msg.header.frame_id == meta['frame_id'] and
            msg.info.width == g['width'] and msg.info.height == g['height'] and
            msg.info.resolution == g['resolution'], 'OCCUPANCY_LOSSLESS_RESTORE: geometry')
    require(all(getattr(msg.info.origin.position, n) == g['origin_' + n] for n in ('x','y','z')) and
            tuple(getattr(msg.info.origin.orientation, n) for n in ('x','y','z','w')) ==
            tuple(meta['quaternion_xyzw']), 'OCCUPANCY_LOSSLESS_RESTORE: origin')
    require(str(msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec) == meta['header_stamp_ns'] and
            str(msg.info.map_load_time.sec * 10**9 + msg.info.map_load_time.nanosec) ==
            meta['map_load_time_ns'], 'OCCUPANCY_LOSSLESS_RESTORE: time')


def frozen_transform(problem):
    from geometry_msgs.msg import TransformStamped
    robot = problem.loaded['candidates']['robot_pose']
    tf = TransformStamped()
    tf.header.frame_id = robot['frame_id']; tf.child_frame_id = 'c2_reference_base'
    tf.transform.translation.x = robot['robot_x']; tf.transform.translation.y = robot['robot_y']
    tf.transform.translation.z = 0.0
    tf.transform.rotation.z = math.sin(robot['robot_yaw'] / 2)
    tf.transform.rotation.w = math.cos(robot['robot_yaw'] / 2)
    return tf


def main():
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
    from nav_msgs.msg import OccupancyGrid
    from tf2_ros.static_transform_broadcaster import StaticTransformBroadcaster
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--problem', type=Path, required=True)
    args = parser.parse_args()
    problem = read_c1_problem(args.problem)
    message = restore_occupancy(problem)
    rclpy.init()
    node = Node('fixed_map_source', namespace='/reference')
    publisher = node.create_publisher(OccupancyGrid, '/reference/map', QoSProfile(
        depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    broadcaster = StaticTransformBroadcaster(node)
    tf = frozen_transform(problem); tf.header.stamp = node.get_clock().now().to_msg()
    broadcaster.sendTransform(tf)
    publisher.publish(message)
    try:
        rclpy.spin(node)
    except rclpy.executors.ExternalShutdownException:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok(): rclpy.shutdown()


if __name__ == '__main__':
    main()
