"""Read-only diagnostic. Collect raw and navigation grids from one dedicated run."""
import json,time,gzip,sys
import rclpy
from rclpy.qos import qos_profile_sensor_data
from nav_msgs.msg import OccupancyGrid
rclpy.init()
node=rclpy.create_node('ch2_v633_grid_observer')
samples={}
def collect(name,m):
    o=m.info.origin
    samples[name]=dict(stamp=m.header.stamp.sec*10**9+m.header.stamp.nanosec,
        frame=m.header.frame_id,x=o.position.x,y=o.position.y,qw=o.orientation.w,
        width=m.info.width,height=m.info.height,res=m.info.resolution,data=list(m.data))
for name in ['/map','/global_costmap/costmap','/local_costmap/costmap']:
    node.create_subscription(OccupancyGrid,name,lambda m,k=name:collect(k,m),qos_profile_sensor_data)
with gzip.GzipFile(fileobj=sys.stdout.buffer,mode='wb') as stream:
    deadline=time.monotonic()+27
    for i in range(3):
        samples.clear()
        start=time.monotonic()
        while time.monotonic()<deadline and (len(samples)<3 or time.monotonic()-start<4):
            rclpy.spin_once(node,timeout_sec=.3)
        stream.write((json.dumps(samples)+'\n').encode())
node.destroy_node()
rclpy.shutdown()
