import math,json,rclpy,time,os
from rclpy.utilities import get_rmw_implementation_identifier
from rcl_interfaces.srv import GetParameters
from sensor_msgs.msg import LaserScan
from rclpy.qos import qos_profile_sensor_data
from tf2_ros import Buffer,TransformListener
from rclpy.time import Time
from nav_msgs.msg import OccupancyGrid
rclpy.init()
node=rclpy.create_node('v632_read_only')
buf=Buffer(); listener=TransformListener(buf,node)
hits={}
for key,t in [('/scan',LaserScan),('/local_costmap/costmap',OccupancyGrid)]:
 node.create_subscription(t,key,lambda msg,k=key:hits.update({k:msg}),qos_profile_sensor_data)
out=dict(actual_rmw=get_rmw_implementation_identifier(),configured_rmw=os.getenv('RMW_IMPLEMENTATION'),uid=os.getuid())
for area in ('local_costmap','global_costmap'):
 c=node.create_client(GetParameters,f'/{area}/{area}/get_parameters')
 assert c.wait_for_service(timeout_sec=30)
 names=['footprint','footprint_padding','resolution','robot_base_frame']
 f=c.call_async(GetParameters.Request(names=names))
 rclpy.spin_until_future_complete(node,f,timeout_sec=5)
 out[area]={k:(v.string_value if v.type==4 else v.double_value) for k,v in zip(names,f.result().values)}
base=out['local_costmap']['robot_base_frame']
end=time.monotonic()+35
while time.monotonic()<end:
 rclpy.spin_once(node,timeout_sec=.2)
 if len(hits)==2 and all(buf.can_transform(base,m.header.frame_id,Time()) for m in hits.values()):break
for k,m in hits.items():
 tr=buf.lookup_transform(base,m.header.frame_id,Time()).transform
 v=tr.translation;q=tr.rotation
 x,y,z,w=q.x,q.y,q.z,q.w
 def xy(a,b):return [v.x+(1-2*(y*y+z*z))*a+2*(x*y-z*w)*b,v.y+2*(x*y+z*w)*a+(1-2*(x*x+z*z))*b]
 data=dict(frame=m.header.frame_id,translation=[v.x,v.y,v.z],rotation=[x,y,z,w],stamp=[m.header.stamp.sec,m.header.stamp.nanosec])
 if k=='/scan':
  data.update(angle_min=m.angle_min,step=m.angle_increment,ranges=[d if math.isfinite(d) and m.range_min<=d<=m.range_max else None for d in m.ranges])
 else:
  a=m.info; o=a.origin.position
  assert abs(a.origin.orientation.w)>0.9999
  data.update(width=a.width,resolution=a.resolution,origin=[o.x,o.y],cells=list(m.data))
 out[k]=data
print(json.dumps(out),flush=True)
node.destroy_node();rclpy.shutdown()
