"""Run in isolated Jazzy. Real executor, synthetic sensor input and real OS signals."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


def verify(out, reason):
    def read(name):
        return json.loads((out/name).read_bytes())
    status = read('collector_status.json')
    assert status['close_reason'] == reason and status['shutdown_observed']
    assert status['status'] == 'PASS' and status['samples'] == 3
    assert len((out/'episode_timeseries.csv').read_text().splitlines()) == 4
    events = [json.loads(l) for l in (out/'episode_boundary_events.jsonl').read_text().splitlines()]
    assert [e['event_seq'] for e in events] == [1, 2, 3]
    assert read('episode_boundary_associations.json')
    metrics = read('episode_interval_metrics.json')
    assert metrics['time_measurement_status'] == metrics['distance_measurement_status'] == 'PASS', metrics
    assert metrics['total_time_s'] == 32 and metrics['return_goal_uuid'] == 'a'*32
    root = Path('full_map_artifacts')
    manifest = read(root/'artifact_manifest.json')
    assert manifest['status'] == 'PASS' and not manifest['missing_snapshots'], manifest
    assert read(root/manifest['tf_file'])['samples']['exploration_start']['status'] == 'PASS'
    names = {f['name'] for f in manifest['files']}
    assert names == {'first_after_start','intermediate_30s','exploration_end','return_succeeded','cleanup_final'}
    for name in names:
        meta = read(root/(name+'.json'))
        data = (out/root/(name+'.int8.gz')).read_bytes()
        assert hashlib.sha256(data).hexdigest() == meta['compressed_sha256']
        raw = gzip.decompress(data)
        assert len(raw) == 100000 and hashlib.sha256(raw).hexdigest() == meta['data_sha256']


def child(out, signals):
    import collect_episode_metrics as m
    from geometry_msgs.msg import TransformStamped
    from test_episode_metric_ros_transport import boundary
    order = []
    real_shutdown = m.rclpy.shutdown
    real_spin = m.rclpy.spin_once

    def shutdown():
        order.append('shutdown')
        return real_shutdown()

    def spin(node, timeout_sec):
        assert timeout_sec == 0.1
        return real_spin(node, timeout_sec=timeout_sec)

    class Fixture(m.Collector):
        def sample(self):
            assert not order
            order.append('callback')
            grid = m.OccupancyGrid()
            grid.header.frame_id = 'map'
            grid.info.width, grid.info.height, grid.info.resolution = 400, 250, .05
            grid.data = [0]*100000
            for step in range(19, 86):
                odom = m.Odometry()
                odom.header.frame_id = 'odom'
                odom.header.stamp.sec = step//2
                odom.header.stamp.nanosec = (step%2)*500000000
                odom.pose.pose.position.x = step*.05
                self.on_odom(odom)
            for seq, (sec, event) in enumerate([(10,'EXPLORATION_STARTED'), (40,'FRONTIER_EXHAUSTED'),
                                                  (42,'RETURN_SUCCEEDED')], 1):
                clock = m.Clock()
                clock.clock.sec = sec
                self.on_clock(clock)
                tf = m.TFMessage()
                for a,b in [('map','odom'),('odom','base_link')]:
                    t = TransformStamped()
                    t.header.frame_id, t.child_frame_id, t.header.stamp.sec = a,b,sec
                    tf.transforms.append(t)
                self.on_tf(tf)
                grid.header.stamp.sec = sec
                self.on_map(grid)
                extra = dict(dispatch_id=7,goal_uuid='a'*32,terminal_status=4) if seq==3 else {}
                self.on_boundary_event(m.String(data=boundary('TEST',seq,event,sec*10**9,**extra)))
                if seq == 1:
                    self.on_map(grid)
                super().sample()
            print(time.monotonic(), flush=True)
            for name in signals:
                os.kill(os.getpid(), getattr(signal,name))
                assert self.shutdown_observed and m.rclpy.ok() and order == ['callback']
            order.append('callback_done')

        def close(self):
            assert order == ['callback','callback_done'] and m.rclpy.ok()
            super().close()
            order.append('closed')

        def destroy_node(self):
            assert m.rclpy.ok()
            verify(out, signals[0])
            order.append('destroy')
            return super().destroy_node()

    m.Collector, m.rclpy.shutdown, m.rclpy.spin_once = Fixture, shutdown, spin
    sys.argv = [sys.argv[0],'--episode-id','TEST','--output',str(out)]
    m.main()
    assert order == ['callback','callback_done','closed','destroy','shutdown'] and not m.rclpy.ok(), order


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    if len(sys.argv)>1:
        child(Path(sys.argv[1]),sys.argv[2:])
    else:
        for signals in [('SIGINT',),('SIGTERM',),('SIGINT','SIGTERM'),('SIGTERM','SIGINT')]:
            times=[]
            for i in range(10):
                with tempfile.TemporaryDirectory() as tmp:
                    p = subprocess.run([sys.executable,'-B',__file__,tmp,*signals],timeout=8,
                                       stdout=subprocess.PIPE,text=True,check=True)
                    elapsed = time.monotonic()-float(p.stdout.splitlines()[-1])
                    assert 0 < elapsed < 8
                    verify(Path(tmp),signals[0])
                    times.append(elapsed)
            print(signals,len(times),'PASS max_signal_to_exit_s',round(max(times),4),flush=True)
