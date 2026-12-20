import pathlib,sys,rclpy,os
from rclpy.action import ActionClient,ActionServer
from rclpy.utilities import get_rmw_implementation_identifier
from example_interfaces.srv import AddTwoInts as Sum
from example_interfaces.action import Fibonacci as Fib
from rclpy.qos import qos_profile_services_default as qos
rclpy.init()
a=rclpy.create_node('server'); b=rclpy.create_node('client')
from rclpy.executors import SingleThreadedExecutor
x=SingleThreadedExecutor()
for n in a,b:x.add_node(n)
def wait(f):
 x.spin_until_future_complete(f,timeout_sec=6)
 assert f.done()
 return f.result()
def add(req,res):
 res.sum=req.a+req.b
 return res
def act(g):
 g.succeed()
 return Fib.Result(sequence=[g.request.order])
s=a.create_service(Sum,'sum',add,qos_profile=qos)
c=b.create_client(Sum,'sum',qos_profile=qos)
server=ActionServer(a,Fib,'fib',execute_callback=act)
client=ActionClient(b,Fib,'fib')
assert c.wait_for_service(timeout_sec=5) and client.wait_for_server(timeout_sec=5)
assert wait(c.call_async(Sum.Request(a=2,b=4))).sum==6
goal=wait(client.send_goal_async(Fib.Goal(order=4)))
assert goal.accepted and list(wait(goal.get_result_async()).result.sequence)==[4]
shm=[p.name for p in pathlib.Path('/dev/shm').iterdir() if not p.name.startswith('lttng-ust-')]; print(shm)
print(get_rmw_implementation_identifier(),os.getenv('FASTRTPS_DEFAULT_PROFILES_FILE'),len(shm),'service action OK')
assert bool(shm)==(sys.argv[1]=='default'),shm
rclpy.shutdown()
