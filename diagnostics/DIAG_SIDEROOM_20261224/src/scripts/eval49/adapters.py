"""One boundary contract. Native methods retain their own return controller."""
import json
import time
import yaml
import rclpy
from action_msgs.msg import GoalStatusArray
from geometry_msgs.msg import Pose
from nav2_msgs.action import NavigateToPose
from nav_msgs.msg import OccupancyGrid
from rclpy.action import ActionClient
from rclpy.qos import QoSProfile,DurabilityPolicy
from rclpy.parameter import Parameter
from std_msgs.msg import Bool,String
from tf2_ros import Buffer,TransformListener
from scripts.e1.e1_control_session import ControlSession,ControlExploration
from scripts.e1 import prestart_parameter_gate as gate
from contracts import D,DOC,read,require,limits,METHODS as SPECS
from runtime import E,E2,guards,save,trace,ready
from external import me_command,me_status,me_evidence

TOPIC = '/explore/episode_boundary_event'
Q = QoSProfile(depth=32,durability=DurabilityPolicy.TRANSIENT_LOCAL)


class Session:
    stopping = False
    running = False
    awaiting_handle = False
    def __init__(self,stack,r):
        self.stack,self.r = stack,r
        self.wall,self.cap = limits(r)["wall_s"],limits(r)["nav_limit"]
        self.ep = r['episode_id']
        self.node = rclpy.create_node('evaluation',parameter_overrides=[
            Parameter('use_sim_time',value=True)])
        self.events,self.goals = [],{}
        self.node.create_subscription(String,TOPIC,lambda msg:self.events.append(json.loads(msg.data)),Q)
        self.node.create_subscription(GoalStatusArray,'/navigate_to_pose/_action/status',self.status,Q)
        self.deadline = time.monotonic()+120

    def status(self,msg):
        for item in msg.status_list:
            self.goals[bytes(item.goal_info.goal_id.uuid).hex()] = item.status

    def idle(self):
        return all(s in (4,5,6) for s in self.goals.values())

    def spin(self):
        self.stack.check()
        require(time.monotonic()<self.deadline,'WALL_TIMEOUT')
        rclpy.spin_once(self.node,timeout_sec=.05)
        if self.running and not self.stopping and not self.awaiting_handle and len(self.goals)>=self.cap:
            raise ValueError('NAV_SUBMISSION_LIMIT')

    def wait(self,condition,limit=30):
        end = time.monotonic()+limit
        while not condition():
            require(time.monotonic()<end,'WAIT_TIMEOUT_'+condition.__name__)
            self.spin()

    def discovered(self):
        names = self.node.get_node_names()
        for target in ('frontier_explorer','tag_ch2_online_decision_node','explore_node','evaluation'):
            if names.count(target)!=int('/'+target in self.expected or target=='evaluation'):
                return False
        return (self.node.count_publishers(TOPIC)==1 and self.node.count_subscribers(TOPIC)>=2
                and ready(self.stack,self.ep))

    def read_parameters(self):
        specs = {target:[gate._spec(k,v) for k,v in params.items()]
                 for target,params in self.expected.items()}
        # The shared parameter client spins the global executor. Include our
        # server while synchronously checking the in-process adapter.
        executor = rclpy.get_global_executor()
        added = '/evaluation' in specs and executor.add_node(self.node)
        try:
            return gate.read_from_ros('evaluation',specs,5.)
        finally:
            if added:
                executor.remove_node(self.node)

    def before_start(self):
        self.spin()

    def gate(self,*,probe_only=False):
        self.wait(self.discovered,45)
        status,data = self.read_parameters()
        data['episode_id'] = self.ep
        save('prestart_parameter_readback.json',data)
        require(status=='PASS','PARAMETERS')
        self.before_start()
        require(self.discovered() and not self.goals and not self.events,'PRESTART')
        now = time.monotonic_ns()
        require(0<now-data['readback_completed_monotonic_ns']<5e9,'READBACK_STALE')
        save('prestart_start_gate_audit.json',dict(episode_id=self.ep,
             readback_completed_monotonic_ns=data['readback_completed_monotonic_ns'],
             gate_completed_monotonic_ns=now,start_attempted_monotonic_ns=None if probe_only else now))
        self.deadline = time.monotonic()+self.wall


class Native(Session):
    def prepare(self,manifest):
        spec = SPECS[self.r["method"]]
        full = "online" in spec
        yaml_name = spec["yaml"]
        if full:
            self.expected = read(DOC/'v647/release.json')['shared_parameters']
            online = self.expected['/tag_ch2_online_decision_node']
            online.update(spec["online"])
            online['output_directory'] = str(E)
            keys = ('required_source_revision output_directory tag_ch2_selection_strategy '
                    'distance_weight sensor_range_m gain_exponent candidate_gain_exponent '
                    'relative_cost_slack orientation_weight path_tangent reverse_guard da_direction_gate '
                    'reserve_largest_frontier full_plancost_episode_query_budget '
                    'full_plancost_max_decision_requests planning_horizon max_candidates query_budget').split()
            self.stack.launch('online','ros2','launch','tag_ch2_ros_adapter',
                'tag_ch2_online_decision.launch.py',*[f'{k}:={str(online[k]).lower() if isinstance(online[k],bool) else online[k]}' for k in keys])
        else:
            self.expected = {'/frontier_explorer':read(D/spec["expected"])}
        params_file = E2/'config'/yaml_name
        expected = self.expected['/frontier_explorer']
        overrides = dict(spec.get('explorer',{}),tag_ch2_max_navigate_submissions=self.cap)
        if any(expected.get(k)!=v for k,v in overrides.items()):
            config = yaml.safe_load(params_file.read_text())
            config['frontier_explorer']['ros__parameters'].update(overrides)
            params_file = E/'native.yaml'
            with params_file.open('x') as out:
                yaml.safe_dump(config,out)
            expected.update(overrides)
        self.expected['/frontier_explorer'].update(episode_boundary_episode_id=self.ep,
                                                  ours_endgame_evidence_directory=str(E))
        self.stack.launch('explorer','ros2','launch','frontier_exploration_ros2',
            'frontier_explorer.launch.py','params_file:='+str(params_file),
            'use_sim_time:=true','autostart:=false','ours_endgame_policy_mode:=off',
            'ours_endgame_evidence_directory:='+str(E),'episode_boundary_observation_enabled:=true',
            'episode_boundary_episode_id:='+self.ep,'episode_boundary_event_topic:='+TOPIC)
        self.control = ControlSession(E/'control.sock',E/'control.json')
        self.wait(self.discovered,50)
        save('provider.json',guards.check_service_provider('/control_exploration',
             'frontier_exploration_ros2/srv/ControlExploration','/frontier_explorer'))
        save('explorer.json',guards.capture_project_process('frontier_explorer','explorer',manifest))
        if full:
            save('online.json',guards.capture_project_process('tag_ch2_online_decision_node','tag_ch2',manifest))

    def run(self):
        require(self.control._call(ControlExploration.Request.ACTION_START)['accepted'],'START')
        self.wait(lambda:len(self.events)>=3,self.wall+1)
        self.wait(self.idle)
        return 'EMPTY_VALID'

    def stop(self):
        result = self.control._call(ControlExploration.Request.ACTION_STOP)
        require(result['accepted'] and self.control._wait_idle(30,result['sent_monotonic_ns'])['confirmed'],'STOP')
        self.control.server.close()
        self.control.node.destroy_node()


class External(Session):
    grid = None
    active = None
    sequence = 0

    def prepare(self,manifest):
        self.tf = Buffer()
        self.listener = TransformListener(self.tf,self.node)
        self.pub = self.node.create_publisher(String,TOPIC,Q)
        self.node.create_subscription(OccupancyGrid,'/map',self.map_update,Q)
        self.client = ActionClient(self.node,NavigateToPose,'navigate_to_pose')
        self.expected = {'/evaluation':{'use_sim_time':True}}
        self.setup()
        self.wait(lambda:self.grid and self.client.server_is_ready() and
                  self.tf.can_transform('map','base_footprint',rclpy.time.Time()))

    def map_update(self,msg):
        self.grid,self.received = msg,time.monotonic()

    def before_start(self):
        # Pose readback and parameter RPCs can leave queued clock/TF samples.
        # Require a new transform and advancing clock before recording an attempt.
        clock = self.node.get_clock()
        initial = clock.now().nanoseconds
        baseline = self.transform()[1]

        def refreshed():
            t,stamp = self.transform()
            now = clock.now().nanoseconds
            if (now>initial and stamp>max(initial,baseline) and
                    abs(now-stamp)<1_000_000_000 and time.monotonic()-self.received<5):
                self.origin = self.checked_pose(t,stamp,now)
                return True
            return False

        self.wait(refreshed,4.)

    def transform(self):
        t = self.tf.lookup_transform('map','base_footprint',rclpy.time.Time())
        return t,rclpy.time.Time.from_msg(t.header.stamp).nanoseconds

    def pose(self):
        t,stamp = self.transform()
        return self.checked_pose(t,stamp,self.node.get_clock().now().nanoseconds,selection=True)

    def checked_pose(self,t,stamp,now,*,selection=False):
        age = now-stamp
        map_age = time.monotonic()-self.received
        trace('POSE_SAMPLE',clock_ns=now,tf_ns=stamp,age_ns=age,map_receive_age_s=map_age)
        require(0<=map_age<(15 if selection else 5),'STALE_MAP')
        require(abs(age)<(2e9 if selection else 1e9),'STALE_TF')
        p = Pose()
        p.position.x,p.position.y = t.transform.translation.x,t.transform.translation.y
        p.orientation = t.transform.rotation
        return p

    def boundary(self,name,uid=None):
        self.sequence += 1
        event = dict(schema='tag_ch2_episode_boundary_event_v1',event=name,episode_id=self.ep,
            clock_domain='ROS_SIM_TIME',sim_time_ns=self.node.get_clock().now().nanoseconds,
            event_seq=self.sequence,dispatch_id=len(self.goals) if uid else None,
            goal_uuid=uid,terminal_status=4 if uid else None)
        self.pub.publish(String(data=json.dumps(event)))
        self.wait(lambda:event in self.events,3)

    def navigate(self,pose):
        require(self.idle(),'ACTION_BUSY')
        require(len(self.goals)<self.cap,'NAV_SUBMISSION_LIMIT')
        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = 'map'
        goal.pose.header.stamp = self.node.get_clock().now().to_msg()
        goal.pose.pose = pose
        trace('SUBMIT',x=pose.position.x,y=pose.position.y)
        future = self.client.send_goal_async(goal)
        self.awaiting_handle = True
        try:
            self.wait(future.done,10)
            self.active = future.result()
        finally:
            self.awaiting_handle = False
        require(self.active.accepted,'REJECTED')
        uid = bytes(self.active.goal_id.uuid).hex()
        result = self.active.get_result_async()
        self.wait(result.done,self.wall+1)
        status = result.result().status
        trace('RESULT',uid=uid,status=status)
        require(status in (4,5,6),'UNKNOWN_RESULT')
        self.wait(lambda:self.goals.get(uid)==status)
        self.active = None
        return uid,status

    def run(self):
        origin = self.origin
        self.boundary('EXPLORATION_STARTED')
        reason = self.explore()
        self.wait(self.idle)
        require(self.goals,'ZERO_GOALS')
        require(reason in ('EMPTY_VALID','ALL_BLACKLISTED'),'END_REASON')
        self.boundary('FRONTIER_EXHAUSTED' if reason=='EMPTY_VALID' else reason)
        for delay in (0,1,2):
            end = time.monotonic()+delay
            self.wait(lambda:time.monotonic()>=end)
            uid,status = self.navigate(origin)
            if status==4:
                self.boundary('RETURN_SUCCEEDED',uid)
                return reason
            require(status in (5,6),'UNKNOWN_RESULT')
        raise ValueError('RETURN_FAILED')

    def stop(self):
        self.deadline = time.monotonic()+16
        if self.active and self.active.accepted:
            f = self.active.cancel_goal_async()
            self.wait(f.done,5)
            self.wait(self.active.get_result_async().done,8)
        self.wait(self.idle,10)


class WFD(External):
    def setup(self):
        from benchmark_wfd import Policy,SHA
        from rclpy.qos import ReliabilityPolicy
        self.policy = Policy(self.tf,trace)
        self.node.create_subscription(OccupancyGrid,'/local_costmap/costmap',self.policy.local,
            QoSProfile(depth=1,reliability=ReliabilityPolicy.BEST_EFFORT))
        self.wait(lambda:self.policy.local_costmap_grid is not None)
        trace('WFD_SOURCE',sha256=SHA)

    def explore(self):
        clock = self.node.get_clock()
        tick = clock.now().nanoseconds
        while True:
            self.wait(lambda:clock.now().nanoseconds>=tick)
            tick = clock.now().nanoseconds+10**9
            t = time.monotonic_ns()
            state,xy,count = self.policy.decide(self.grid,self.pose())
            trace('WFD_SELECTION',xy=xy,state=state,centroids=count,elapsed_ns=time.monotonic_ns()-t)
            if state=='BLOCKED_WAIT':
                continue
            if state=='EMPTY_VALID':
                return 'EMPTY_VALID'
            require(state=='DISPATCH','UNKNOWN_SELECTION')
            p = Pose()
            p.position.x,p.position.y = map(float,xy)
            self.navigate(p)


class ME(External):
    def log(self):
        return (E/'me.log').read_text(errors='replace')

    def setup(self):
        self.expected['/explore_node'] = yaml.safe_load((D/'me.yaml').read_text())['/**']['ros__parameters']
        self.resume = self.node.create_publisher(Bool,'explore/resume',10)
        self.stack.launch('me',*me_command())
        self.wait(lambda:'ME_WAITING_FOR_START' in self.log() and self.resume.get_subscription_count()==1,40)
        me_status(self.log(),False,self.cap)

    def explore(self):
        me_status(self.log(),False,self.cap)
        self.resume.publish(Bool(data=True))
        while True:
            self.spin()
            reason = me_status(self.log(),True,self.cap)
            if reason:
                return reason

    def stop(self):
        if 'Exploration stopped.' not in self.log():
            self.resume.publish(Bool(data=False))
            self.deadline = time.monotonic()+15
            self.wait(lambda:'ME_CANCEL_ACK' in self.log(),10)
        def closed():
            log=self.log()
            accepted,_,_=me_evidence(log)
            return ('ME_CANCEL_ACK 0' in log and len(accepted)==log.count('ME_SUBMIT ')
                    and set(accepted)<=set(self.goals) and self.idle())
        self.wait(closed,10)
        super().stop()


TYPES = {"native":Native,"me":ME,"wfd":WFD}
METHODS = {k:TYPES[v["adapter"]] for k,v in SPECS.items()}
