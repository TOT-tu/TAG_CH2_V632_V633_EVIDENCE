"""No Gazebo, no robot. Inject a failing upstream deadline into the episode entry."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import episode
import runtime
from contracts import plan
from adapters import Session


class EntryTests(unittest.TestCase):
    def test_external_end(self):
        from adapters import External
        from unittest.mock import Mock
        for reason,end in [('ALL_BLACKLISTED','ALL_BLACKLISTED'),('EMPTY_VALID','FRONTIER_EXHAUSTED')]:
            s = Mock()
            s.explore.return_value = reason
            s.navigate.return_value = ('a'*32,4)
            self.assertEqual(External.run(s),reason)
            self.assertEqual([c.args[0] for c in s.boundary.call_args_list],
                             ['EXPLORATION_STARTED',end,'RETURN_SUCCEEDED'])

    def test_refresh_before_attempt(self):
        from adapters import External
        from geometry_msgs.msg import TransformStamped
        from types import SimpleNamespace
        import time
        s = External.__new__(External)
        s.received = time.monotonic()
        t = TransformStamped()
        t.transform.translation.x = 1.25
        clock = SimpleNamespace(nanoseconds=5_000_000_000)
        s.node = SimpleNamespace(get_clock=lambda:SimpleNamespace(now=lambda:clock))
        samples = iter([1,1,5_000_000_000,5_100_000_000])
        s.transform = lambda:(t,next(samples))
        def poll(ready,limit):
            self.assertFalse(ready())
            clock.nanoseconds += 100_000_000
            self.assertFalse(ready())
            self.assertFalse(hasattr(s,'origin'))
            self.assertTrue(ready())
        s.wait = poll
        with patch('adapters.trace') as evidence:
            s.before_start()
            self.assertEqual(s.origin.position.x,1.25)
            evidence.assert_called_once()
            for delta in (10**9,-10**9):
                with self.assertRaisesRegex(ValueError,'STALE_TF'):
                    s.checked_pose(t,clock.nanoseconds+delta,clock.nanoseconds)

    def test_own_parameter_service(self):
        import rclpy
        rclpy.init()
        instance = Session(None,plan()[2])
        try:
            for value,outcome in ((True,'PASS'),(False,'FAIL')):
                instance.expected = {'/evaluation':{'use_sim_time':value}}
                status,data = instance.read_parameters()
                self.assertEqual(status,outcome)
                self.assertIs(data['parameter_results']['/evaluation'][0]['actual_value'],True)
        finally:
            instance.node.destroy_node()
            rclpy.shutdown()

    def test_prestart_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            from transport import write_request
            r=plan()[0]
            write_request(root,r)
            def expired(stack,r,cfg):
                stack.launch('fixture','sleep','120')
                raise TimeoutError('synthetic_get_state')
            with patch.object(episode,'E',root),patch.object(runtime,'E',root),\
                 patch.object(episode,'benchmark',expired),patch.object(episode,'collectors') as collectors:
                with self.assertRaisesRegex(TimeoutError,'synthetic_get_state'):
                    episode.main()
                collectors.assert_not_called()
                self.assertNotIn('START_ATTEMPT',(root/'timeline.jsonl').read_text())
                self.assertEqual(json.loads((root/'cleanup.json').read_text())['failed'],[])
                self.assertEqual((root/'request.json').read_bytes(),
                                 (root/'episode_request.json').read_bytes())

            import os
            import rclpy
            from scripts.e2.collect_episode_metrics import Collector
            from outcome import verify_map_identity
            env=json.loads((root/'timeline.jsonl').read_text().splitlines()[0])
            rclpy.init()
            try:
                with patch.dict(os.environ, TAG_CH2_ALGORITHM_RUNTIME_SHA=env['algorithm'],
                                TAG_CH2_EXPLORER_RUNTIME_SHA=env['explorer']):
                    node=Collector(root/'metrics',0.1,r['episode_id'],1,1)
                try:
                    manifest=dict(errors=[],source_identity=node.artifacts.identity)
                    verify_map_identity(root,r,env,manifest)
                    (root/'episode_request.json').write_text(json.dumps(r,indent=2))
                    with self.assertRaisesRegex(ValueError,'MAP_IDENTITY'):
                        verify_map_identity(root,r,env,manifest)
                finally:
                    node.destroy_node()
            finally:
                rclpy.shutdown()

    def test_idle(self):
        s = Session.__new__(Session)
        s.goals = {'a':4,'b':2}
        self.assertFalse(s.idle())
        s.goals['b'] = 5
        self.assertTrue(s.idle())

    def test_launch(self):
        import runpy
        with patch('pathlib.Path.read_text',autospec=True,side_effect=self.fixture_reader()):
            launch = runpy.run_path('benchmark.launch.py')['generate_launch_description']()
        self.assertGreater(len(launch.entities),10)

    def fixture_reader(self):
        original = Path.read_text
        def get(path,*args,**kwargs):
            if str(path)=='/episode/request.json':
                return json.dumps(plan()[0])
            return original(path,*args,**kwargs)
        return get


class BenchmarkTests(unittest.TestCase):
    def test_policy(self):
        from benchmark_wfd import Policy,Author
        from test_external import grid
        from geometry_msgs.msg import Pose,PoseStamped
        g,p = grid(),Pose()
        p.position.x,p.position.y = 6.,8.
        policy = Policy(None,None)
        local = grid()
        local.data[8*24+3] = 100
        policy.local(local)
        self.assertEqual(policy.decide(g,p),('BLOCKED_WAIT',(3.5,8.0),2))
        local.data[8*24+3] = 99
        self.assertEqual(policy.decide(g,p),('DISPATCH',(3.5,8.0),2))
        self.assertEqual(Author.select_goal(policy,[(6.2,8.),(6.1,8.)],PoseStamped(pose=p)),(6.1,8.))
        g.data = [0]*384
        self.assertEqual(policy.decide(g,p),('EMPTY_VALID',None,0))
        g.data = [-1]*384
        with self.assertRaisesRegex(ValueError,'INVALID_GRID'):
            policy.decide(g,p)

    def test_wait(self):
        from adapters import WFD
        from unittest.mock import Mock
        agent = Mock(spec=WFD)
        agent.grid = object()
        agent.node = Mock()
        agent.node.get_clock().now().nanoseconds = 1
        agent.policy = Mock()
        agent.policy.decide.side_effect = [('BLOCKED_WAIT',(1.,2.),1),('EMPTY_VALID',None,0)]
        with patch('adapters.trace') as trace:
            self.assertEqual(WFD.explore(agent),'EMPTY_VALID')
            agent.navigate.assert_not_called()
            self.assertEqual([x.kwargs['state'] for x in trace.call_args_list],['BLOCKED_WAIT','EMPTY_VALID'])

    def test_benchmark_goal_transport(self):
        from adapters import WFD
        from unittest.mock import Mock
        from builtin_interfaces.msg import Time
        for xy in [(3.144959526359,9.659894091801606),(5.161900732884354,10.486482339412833)]:
            a = Mock(spec=WFD)
            a.grid = object()
            a.cap,a.wall = 100,600
            a.node = Mock()
            now = a.node.get_clock().now()
            now.nanoseconds = 1
            now.to_msg.return_value = Time(sec=1)
            a.policy = Mock()
            a.policy.decide.side_effect = [('DISPATCH',xy,2),('EMPTY_VALID',None,0)]
            a.client = Mock()
            a.goals = {'01':4}
            a.navigate.side_effect = lambda p: WFD.navigate(a,p)
            handle = a.client.send_goal_async.return_value.result.return_value
            handle.goal_id.uuid = [1]
            handle.get_result_async.return_value.result.return_value.status = 4
            with patch('adapters.trace'):
                self.assertEqual(WFD.explore(a),'EMPTY_VALID')
            a.client.send_goal_async.assert_called_once()
            sent = a.client.send_goal_async.call_args.args[0].pose
            self.assertEqual(sent.header.frame_id,'map')
            self.assertEqual((sent.pose.position.x,sent.pose.position.y),xy)
            q = sent.pose.orientation
            self.assertEqual((q.x,q.y,q.z,q.w),(0.,0.,0.,1.))


class TimeoutTests(unittest.TestCase):
    def test_timeout_through_entry(self):
        from unittest.mock import Mock
        r = plan()[2]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'request.json').write_text(json.dumps(r))
            agent = Mock()
            agent.goals = {'01':5}
            agent.run.side_effect = ValueError('WALL_TIMEOUT')
            with patch.object(episode,'E',root),patch.object(runtime,'E',root),\
                 patch.object(episode,'benchmark'),patch.object(episode,'collectors'),\
                 patch.object(episode,'pose_gate'),patch.object(episode,'lifecycle',return_value=[]),\
                 patch.object(episode.guards,'validate_manifest'),\
                 patch.dict(episode.METHODS,WFD=Mock(return_value=agent)):
                episode.main()
            agent.stop.assert_called_once()
            self.assertEqual(json.loads((root/'actions.json').read_text()),{'01':5})
            self.assertEqual(json.loads((root/'result.json').read_text())['reason'],'WALL_TIMEOUT')
            self.assertEqual(json.loads((root/'cleanup.json').read_text())['failed'],[])

    def test_profile(self):
        from adapters import Native,SPECS
        from unittest.mock import Mock
        obj = Mock()
        obj.ep,obj.cap,obj.r = 'unit',80,{'method':'test_variant'}
        spec = dict(SPECS['JDA'],online={'da_direction_gate':False})
        with tempfile.TemporaryDirectory() as tmp,patch.dict(SPECS,test_variant=spec),\
             patch('adapters.E',Path(tmp)),patch('adapters.ControlSession'),\
             patch('adapters.save'),patch('adapters.guards.check_service_provider'),\
             patch('adapters.guards.capture_project_process'):
            Native.prepare(obj,{})
            self.assertIn('da_direction_gate:=false',obj.stack.launch.call_args_list[0].args)
            self.assertEqual(obj.expected['/frontier_explorer']['tag_ch2_max_navigate_submissions'],80)
            self.assertIn('tag_ch2_max_navigate_submissions: 80',(Path(tmp)/'native.yaml').read_text())

    def test_budget_stop_drain(self):
        import time
        from unittest.mock import Mock
        from adapters import External
        s=Session.__new__(Session)
        s.stack=Mock()
        s.deadline=time.monotonic()+10
        s.node=Mock()
        s.running=True
        s.cap=100
        s.goals={i:4 for i in range(100)}
        with patch('adapters.rclpy.spin_once'):
            with self.assertRaisesRegex(ValueError,'NAV_SUBMISSION_LIMIT'):
                s.spin()
            with self.assertRaisesRegex(ValueError,'NAV_SUBMISSION_LIMIT'):
                External.navigate(s,None)
            s.stopping=True
            s.spin()
            s.stack.check.side_effect=ValueError('EXIT_me')
            with self.assertRaisesRegex(ValueError,'EXIT_me'):
                s.spin()

    def test_limit_through_entry(self):
        from unittest.mock import Mock
        r=plan()[3]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'request.json').write_text(json.dumps(r))
            agent=Mock()
            agent.goals={str(i):4 for i in range(100)}
            agent.run.side_effect=ValueError('NAV_SUBMISSION_LIMIT')
            with patch.object(episode,'E',root),patch.object(runtime,'E',root), \
                 patch.object(episode,'benchmark'),patch.object(episode,'collectors'), \
                 patch.object(episode,'pose_gate'),patch.object(episode,'lifecycle',return_value=[]), \
                 patch.object(episode.guards,'validate_manifest'), \
                 patch.dict(episode.METHODS,ME=Mock(return_value=agent)):
                episode.main()
            agent.stop.assert_called_once()
            self.assertIs(agent.stopping,True)
            self.assertEqual(json.loads((root/'result.json').read_text())['reason'],'NAV_SUBMISSION_LIMIT')
            self.assertIn('STOP_CONFIRMED',(root/'timeline.jsonl').read_text())
            self.assertEqual(len(json.loads((root/'actions.json').read_text())),100)

    def test_return_cancel_retry(self):
        from adapters import External
        from unittest.mock import Mock
        a=Mock()
        a.explore.return_value='EMPTY_VALID'
        a.navigate.side_effect=[('a',5),('b',6),('c',4)]
        self.assertEqual(External.run(a),'EMPTY_VALID')
        a.navigate.side_effect=[('a',6),('b',5),('c',5)]
        with self.assertRaisesRegex(ValueError,'RETURN_FAILED'):
            External.run(a)
        self.assertEqual(a.navigate.call_count,6)

    def test_selection_only_age(self):
        from adapters import WFD
        from geometry_msgs.msg import TransformStamped
        a=WFD.__new__(WFD)
        from unittest.mock import Mock
        a.node=Mock()
        a.node.get_clock().now().nanoseconds=3000000000
        t=TransformStamped()
        a.received=0.
        with patch('adapters.trace'),patch('adapters.time.monotonic',return_value=14.99),patch.object(a,'transform',return_value=(t,1000000001)):
            a.pose()
            with self.assertRaisesRegex(ValueError,'STALE_MAP'):
                a.checked_pose(t,3000000000,3000000000)
            with self.assertRaisesRegex(ValueError,'STALE_TF'):
                a.checked_pose(t,1000000000,3000000000,selection=True)
            a.received=-0.02
            with self.assertRaisesRegex(ValueError,'STALE_MAP'):
                a.pose()
