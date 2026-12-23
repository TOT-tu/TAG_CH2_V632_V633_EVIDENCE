"""Use the image implementation by exact path, independent of overlay import order."""
import hashlib
import importlib.util
from pathlib import Path
from geometry_msgs.msg import PoseStamped
from contracts import require

SOURCE = Path('/opt/benchmark_ws/exploration_packages/nav2_wavefront_frontier_exploration/nav2_wfd/wavefront_frontier.py')
SHA = '74901e638fad6d10f028bd444ae6770246035a3272cdbcb04ce3c762f1f5290a'
require(hashlib.sha256(SOURCE.read_bytes()).hexdigest()==SHA,'WFD_IMAGE_SOURCE')
spec = importlib.util.spec_from_file_location('benchmark_wavefront',SOURCE)
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)
Author = core.WavefrontFrontierExplorer


class Policy:
    global_frame = 'map'
    min_frontier_size = 5
    min_goal_distance_m = 0.35
    local_costmap_obstacle_threshold = 100
    local_costmap_grid = None
    transform_xy_between_frames = Author.transform_xy_between_frames

    def __init__(self,tf,trace):
        self.tf_buffer,self.trace = tf,trace

    def _throttled_log(self,**fields):
        self.trace('WFD_TF',**fields)

    def local(self,msg):
        self.local_costmap_grid = core.OccupancyGrid2D(msg)

    def decide(self,msg,pose):
        info = msg.info
        q = info.origin.orientation
        require(msg.header.frame_id=='map' and info.resolution>0
                and len(msg.data)==info.width*info.height and 0 in msg.data
                and (q.x,q.y,q.z,abs(q.w))==(0.,0.,0.,1.)
                and min(msg.data)>=-1 and max(msg.data)<=100,'INVALID_GRID')
        self.map_grid = core.OccupancyGrid2D(msg)
        robot = PoseStamped(pose=pose)
        clusters = core.frontier_clusters_from_pose(robot,self.map_grid,50)
        centers = Author.to_world_centroids(self,clusters)
        if not centers:
            return 'EMPTY_VALID',None,0
        goal = Author.select_goal(self,centers,robot)
        require(goal is not None,'NO_SELECTION')
        blocked = Author.is_goal_blocked_in_local_costmap(self,goal)
        return ('BLOCKED_WAIT' if blocked else 'DISPATCH'),goal,len(centers)
