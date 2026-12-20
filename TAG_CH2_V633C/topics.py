import time, rclpy
from rclpy.qos import qos_profile_sensor_data
from rosgraph_msgs.msg import Clock
from nav_msgs.msg import OccupancyGrid
from nav2_msgs.msg import Costmap
from sensor_msgs.msg import LaserScan
from collections import Counter
rclpy.init()
node=rclpy.create_node('v633c_passive_samples')
counts=Counter()
samples={}
def hit(m,k):
 t=m.clock if k=='/clock' else m.header.stamp
 counts[k]+=1
 samples[k]=round(t.sec+t.nanosec*1e-9,3)
for t,m in [('/clock',Clock),('/map',OccupancyGrid),('/global_costmap/costmap_raw',Costmap),('/global_costmap/costmap',OccupancyGrid),('/local_costmap/costmap',OccupancyGrid),('/scan',LaserScan)]:
 node.create_subscription(m,t,lambda v,k=t:hit(v,k),qos_profile_sensor_data if t=='/scan' else 10)
for _ in range(6):
 end=time.monotonic()+2
 while time.monotonic()<end:
  rclpy.spin_once(node,timeout_sec=.3)
 print(time.monotonic(),counts,samples,flush=True)
print(node.get_node_names())
node.destroy_node()
rclpy.shutdown()
