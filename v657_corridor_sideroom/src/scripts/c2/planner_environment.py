"""Bounded, owned zero-Action Nav2 environment. No clear or Action client exists here."""
import argparse
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import rclpy
from rclpy.node import Node
from rclpy.parameter_client import AsyncParameterClient
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
from lifecycle_msgs.srv import ChangeState, GetState
from nav2_msgs.srv import GetCostmap
from nav_msgs.msg import OccupancyGrid
from tf2_msgs.msg import TFMessage

from c1_problem_reader import read_c1_problem, plain, c1
from fixed_map_source import restore_occupancy, verify_occupancy, frozen_transform
from reference_context import (identity, content_payload, typed_parameter, validate_parameters,
                               validate_ownership, validate_context, publish_context)
from controlled_execution_observation import PreboundQueryExecution


def save(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(c1.encoded(value)+b'\n')


def process_group(pgid):
    rows = []
    for path in Path('/proc').iterdir():
        if not path.name.isdigit(): continue
        try:
            stat = (path/'stat').read_text(); tail = stat[stat.rfind(')')+2:].split()
            if int(tail[2]) == pgid:
                rows.append(dict(pid=int(path.name), state=tail[0], pgid=pgid,
                                 start_ticks=tail[19], cmdline=(path/'cmdline').read_bytes().replace(b'\0',b' ').decode()))
        except (OSError, ValueError): pass
    return rows


class ControlledPlannerEnvironment:
    def __init__(self, problem, output, controlled_executable=None):
        self.problem = problem; self.output = Path(output)
        self.controlled_executable = Path(controlled_executable) if controlled_executable else None
        self.output.mkdir(parents=True, exist_ok=False)
        self.node = Node('c2_environment', namespace='/reference')
        self.owned = []; self.cleanup_report = None; self.received_map = None; self.received_tf = None
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.map_sub = self.node.create_subscription(OccupancyGrid, '/reference/map', self._map, qos)
        self.tf_sub = self.node.create_subscription(TFMessage, '/tf_static', self._tf, qos)
        self.duplicate = None

    def _map(self, msg): self.received_map = msg
    def _tf(self, msg): self.received_tf = msg

    def spin(self, duration):
        end = time.monotonic() + duration
        while time.monotonic() < end:
            rclpy.spin_once(self.node, timeout_sec=min(.05, max(0, end-time.monotonic())))

    def wait(self, future, timeout=15):
        rclpy.spin_until_future_complete(self.node, future, timeout_sec=timeout)
        c1.require(future.done(), 'bounded ROS future timeout')
        return future.result()

    def service(self, kind, name, request, timeout=15):
        client = self.node.create_client(kind, name)
        try:
            c1.require(client.wait_for_service(timeout_sec=timeout), 'missing service '+name)
            return self.wait(client.call_async(request), timeout)
        finally: self.node.destroy_client(client)

    def state(self, name, timeout=15):
        return self.service(GetState, name+'/get_state', GetState.Request(), timeout).current_state.id

    def transition(self, name, tid):
        request = ChangeState.Request(); request.transition.id = tid
        c1.require(self.service(ChangeState, name+'/change_state', request).success,
                   'PLANNER_LIFECYCLE_FAILURE: '+name+'/'+str(tid))

    def launch(self, role, command):
        log = (self.output/(role+'.log')).open('w')
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.owned.append((role, process, log))
        save(self.output/'owned_processes.json', [dict(role=n,pid=p.pid,pgid=p.pid,
             command=p.args, processes=process_group(p.pid)) for n,p,_ in self.owned])
        return process

    def parameters(self):
        result = {}
        for role, name in [('planner','/reference/planner_server'),
                           ('global_costmap','/reference/global_costmap/global_costmap')]:
            client = AsyncParameterClient(self.node, name)
            c1.require(client.wait_for_services(timeout_sec=15), 'parameter services missing: '+name)
            names = sorted(self.wait(client.list_parameters([],0)).result.names)
            values = self.wait(client.get_parameters(names)).values
            result[role] = dict(zip(names, [typed_parameter(v) for v in values]))
        return result

    def graph(self):
        def endpoints(topic):
            return [dict(node_name=e.node_name, node_namespace=e.node_namespace, topic_type=e.topic_type,
                         gid=list(e.endpoint_gid), reliability=e.qos_profile.reliability.name,
                         durability=e.qos_profile.durability.name)
                    for e in self.node.get_publishers_info_by_topic(topic)]
        specs = {
            'get_costmap': ('/reference/global_costmap/get_costmap','global_costmap','/reference/global_costmap','nav2_msgs/srv/GetCostmap'),
            'planner_get_state': ('/reference/planner_server/get_state','planner_server','/reference','lifecycle_msgs/srv/GetState'),
            'costmap_get_state': ('/reference/global_costmap/global_costmap/get_state','global_costmap','/reference/global_costmap','lifecycle_msgs/srv/GetState'),
            'send_goal': ('/reference/compute_path_to_pose/_action/send_goal','planner_server','/reference','nav2_msgs/action/ComputePathToPose_SendGoal'),
        }
        services = {}
        for key,(name,node,namespace,kind) in specs.items():
            owned = dict(self.node.get_service_names_and_types_by_node(node, namespace))
            services[key] = dict(name=name, type=kind, server_count=self.node.count_services(name),
                                 owned_by_expected_node=kind in owned.get(name, []))
        return dict(nodes=sorted(self.node.get_node_names_and_namespaces()),
                    map_publishers=endpoints('/reference/map'), tf_publishers=endpoints('/tf_static'),
                    services=services, owned_processes_alive=all(p.poll() is None for _,p,_ in self.owned),
                    isolated_domain=bool(os.environ.get('ROS_DOMAIN_ID')),
                    domain=os.environ.get('ROS_DOMAIN_ID'),
                    process_bindings=[dict(role=n,pid=p.pid,pgid=p.pid,processes=process_group(p.pid))
                                      for n,p,_ in self.owned])

    def start(self):
        self.spin(.4)
        c1.require(self.node.get_node_names_and_namespaces() == [('c2_environment','/reference')],
                   'PLANNER_INSTANCE_OWNERSHIP: ROS domain is not empty')
        self.launch('map', [sys.executable, str(Path(__file__).with_name('fixed_map_source.py')),
                            '--problem', str(self.problem.directory)])
        end = time.monotonic()+15
        while time.monotonic() < end and (self.received_map is None or self.received_tf is None): self.spin(.05)
        c1.require(self.received_map is not None and self.received_tf is not None, 'fixed map/TF unavailable')
        verify_occupancy(self.received_map, self.problem)
        expected_tf = frozen_transform(self.problem)
        c1.require(len(self.received_tf.transforms) == 1 and
                   self.received_tf.transforms[0].header.frame_id == expected_tf.header.frame_id and
                   self.received_tf.transforms[0].child_frame_id == expected_tf.child_frame_id and
                   self.received_tf.transforms[0].transform == expected_tf.transform, 'fixed TF roundtrip mismatch')
        frame = self.problem.loaded['maps']['occupancy']['frame_id']
        text = Path(__file__).with_name('controlled_planner.yaml').read_text()
        parameters = self.output/'actual_launch_parameters.yaml'
        parameters.write_text(text.replace('@MAP_FRAME@', json.dumps(frame)[1:-1]))
        self.launch('planner', ['/opt/ros/jazzy/lib/nav2_planner/planner_server','--ros-args',
                                 '-r','__ns:=/reference','--params-file',str(parameters)])
        self.transition('/reference/planner_server',1)
        self.transition('/reference/planner_server',3)
        self.spin(.7)
        before = self.parameters()
        save(self.output/'runtime_parameters_initial.json', before)
        validate_parameters(before, frame)
        graph = self.graph(); save(self.output/'graph_initial.json', graph)
        validate_ownership(graph)
        return before, graph

    def get_costmap(self):
        msg = self.service(GetCostmap, '/reference/global_costmap/get_costmap', GetCostmap.Request()).map
        origin = msg.metadata.origin; q = origin.orientation
        meta = dict(frame_id=msg.header.frame_id, encoding='uint8-row-major',
                    geometry=dict(width=msg.metadata.size_x, height=msg.metadata.size_y,
                                  resolution=msg.metadata.resolution, origin_x=origin.position.x,
                                  origin_y=origin.position.y, origin_z=origin.position.z,
                                  origin_yaw=math_yaw(q)), quaternion_xyzw=[q.x,q.y,q.z,q.w],
                    header_stamp_ns=str(msg.header.stamp.sec*10**9+msg.header.stamp.nanosec),
                    map_load_time_ns=str(msg.metadata.map_load_time.sec*10**9+msg.metadata.map_load_time.nanosec),
                    update_time_ns=str(msg.metadata.update_time.sec*10**9+msg.metadata.update_time.nanosec))
        return meta, bytes(msg.data)

    def implementation(self):
        import ament_index_python.packages as index
        packages = {name: ET.parse(Path(index.get_package_share_directory(name))/'package.xml').getroot().findtext('version')
                    for name in ('nav2_planner','nav2_navfn_planner','nav2_costmap_2d','nav2_msgs')}
        pid = next(p.pid for role,p,_ in self.owned if role == 'planner')
        paths = {Path(line.split()[-1]) for line in Path(f'/proc/{pid}/maps').read_text().splitlines()
                 if line.split()[-1].startswith('/') and '.so' in line.split()[-1]}
        paths.add(Path('/opt/ros/jazzy/lib/nav2_planner/planner_server'))
        binaries = {p.name:c1.sha(p.read_bytes()) for p in sorted(paths)}
        if self.controlled_executable is not None:
            c1.require(self.controlled_executable.is_file(), 'controlled probe binary unavailable')
            binaries[self.controlled_executable.name] = c1.sha(self.controlled_executable.read_bytes())
        c1.require(any('navfn' in p for p in binaries) and any('costmap' in p for p in binaries)
                   and any('layers' in p for p in binaries), 'implementation libraries not loaded')
        here = Path(__file__).resolve().parent; root = here.parents[1]
        files = list(here.glob('*.py')) + list(here.glob('*.yaml')) + [root/'scripts/verification/validate_c1_problem.py',
                                                  root/'scripts/verification/validate_c2_context.py']
        return dict(schema='planner_implementation_v1', image_id=os.environ['TAG_CH2_IMAGE_ID'],
                    packages=packages, binaries=binaries,
                    controller_files={str(p.relative_to(root)):c1.sha(p.read_bytes()) for p in sorted(files)})

    def establish(self, before, graph, controlled=False):
        samples = []; original = None; started = time.monotonic()
        period = 1/before['global_costmap']['update_frequency']['value']
        while time.monotonic()-started < 10:
            meta, raw = self.get_costmap()
            now = time.monotonic_ns(); h = identity(content_payload(meta,raw))
            samples.append(dict(content_id=h, steady_ns=str(now), metadata=meta))
            if original is not None and original[1] == raw and content_payload(original[0],original[1]) == content_payload(meta,raw): break
            original = (meta,raw); self.spin(period+.02)
        else: raise RuntimeError('BASELINE_UNSTABLE')
        # If initially unstable, only a final consecutive stable pair qualifies.
        samples = samples[-2:]
        after = self.parameters(); after_graph = self.graph()
        c1.require(before == after, 'PLANNER_CONFIGURATION_MISMATCH: changed during initialization')
        validate_ownership(after_graph)
        self.problem.assert_source_unchanged()
        implementation = self.implementation()
        runtime = dict(parameters=before, configuration_identity=identity(before), implementation=implementation,
                       implementation_identity=identity(implementation))
        baseline = dict(stable_samples=samples, planner_state=self.state('/reference/planner_server'),
                        costmap_state=self.state('/reference/global_costmap/global_costmap'),
                        map_roundtrip_verified=True, runtime_parameters_before=before,
                        runtime_parameters_after=after, graph_before=graph, graph_after=after_graph,
                        compute_path_submissions=0, navigate_submissions=0, clear_service_calls=0)
        save(self.output/'baseline_capture.json', baseline)
        return publish_context(self.output/'contexts', self.problem, meta, raw, runtime, baseline, controlled)

    def _legacy_controlled_request(self, target, relation):
        """Build the historical C2 request without any C3 binding fields."""
        target = Path(target)
        runtime_identity = c1.strict_json(target / 'planner_runtime_configuration.json')
        manifest = c1.strict_json(target / 'context_manifest.json')
        cost_identity = c1.strict_json(target / 'controlled_costmap_identity.json')
        values = self.problem.loaded['configuration']['values']
        return {
            'problem_id': self.problem.problem_id,
            'reference_context_id': manifest['reference_context_id'],
            'baseline_hash': cost_identity['content_id'],
            'baseline_frame_id': cost_identity['metadata']['frame_id'],
            'baseline_geometry': cost_identity['metadata']['geometry'],
            'planner_configuration_identity': runtime_identity['configuration_identity'],
            'relation_identity': c1.sha(c1.encoded(plain(relation))),
            'source_node_id': int(relation['source_node_id']),
            'target_node_id': int(relation['target_node_id']),
            'start': {'x': relation['requested_start_x'], 'y': relation['requested_start_y'],
                      'yaw': relation['requested_start_yaw'], 'frame_id': relation['frame_id']},
            'goal': {'x': relation['requested_goal_x'], 'y': relation['requested_goal_y'],
                     'yaw': relation['requested_goal_yaw'], 'frame_id': relation['frame_id']},
            'action_name': '/reference' + self.problem.loaded['configuration']['source_identity']['planner']['action_name'],
            'planner_id': relation['planner_id'], 'use_start': relation['planner_use_start'] == 'true',
            'target_information_gain': relation['target_information_gain'],
            'heuristic_cost': relation['heuristic_cost'],
            'unified_cost': {'w_d': values['distance_weight'], 'r_s': values['sensor_range_m'],
                             'gamma': values['gain_exponent'], 'epsilon': values['cost_epsilon']},
            'query_id': int(relation['source_node_id']) * 100 + int(relation['target_node_id']) + 1}

    def _controlled_pre_query_qualification(self, target):
        target = Path(target)
        validate_context(target, self.problem.directory, controlled=True)
        runtime_identity = c1.strict_json(target / 'planner_runtime_configuration.json')
        current_parameters = self.parameters()
        validate_parameters(current_parameters, self.problem.loaded['maps']['occupancy']['frame_id'])
        graph = self.graph()
        validate_ownership(graph)
        qualification = {
            'status': 'PASS',
            'context_id': c1.strict_json(target / 'context_manifest.json')['reference_context_id'],
            'configuration_identity_expected': runtime_identity['configuration_identity'],
            'configuration_identity_observed': identity(current_parameters),
            'planner_parameters_match': current_parameters == runtime_identity['parameters'],
            'graph': graph,
        }
        if not qualification['planner_parameters_match']:
            raise RuntimeError('PLANNER_CONFIGURATION_MISMATCH before controlled query')
        return runtime_identity, qualification

    def run_controlled_query(self, target, relation, executable, run_output):
        target = Path(target); run_output = Path(run_output)
        _, qualification = self._controlled_pre_query_qualification(target)
        run_output.mkdir(parents=True, exist_ok=True)
        save(run_output / 'pre_query_qualification.json', qualification)
        request = self._legacy_controlled_request(target, relation)
        request_file = self.output / ('controlled_request_%d_%d.json' %
                                      (relation['source_node_id'], relation['target_node_id']))
        audit_file = Path(run_output) / 'controlled_query_audit.json'; Path(run_output).mkdir(parents=True, exist_ok=True)
        request_file.write_bytes(c1.encoded(request) + b'\n')
        baseline_file = Path(target) / 'controlled_costmap.bin'
        command = [executable, '--ros-args', '-p', 'request_file:=' + str(request_file),
                   '-p', 'audit_file:=' + str(audit_file), '-p', 'baseline_costmap_file:=' + str(baseline_file),
                   '-p', 'pre_query_qualification_file:=' + str(run_output / 'pre_query_qualification.json')]
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                timeout=45, check=False)
        (Path(run_output) / 'probe.log').write_text(result.stdout)
        return result.returncode, audit_file

    def run_prebound_controlled_query(self, context_dir, request_path, audit_path,
                                      executable, plan, outer_timeout=90.0,
                                      deployment_image_id=None):
        """Run one already-bound C3 request without rewriting any evidence bytes."""
        context_dir = Path(context_dir).resolve()
        request_source = Path(request_path)
        audit_source = Path(audit_path)
        executable_source = Path(executable)
        if (isinstance(outer_timeout, bool) or not isinstance(outer_timeout, (int, float)) or
                outer_timeout <= 0):
            raise RuntimeError('INVALID_OUTER_TIMEOUT')
        if (executable_source.is_symlink() or not executable_source.is_file() or
                not stat.S_ISREG(executable_source.stat().st_mode) or
                not os.access(executable_source, os.X_OK)):
            raise RuntimeError('PROBE_EXECUTABLE_INVALID')
        if request_source.is_symlink() or not request_source.is_file():
            raise RuntimeError('PREBOUND_REQUEST_INVALID')
        if audit_source.exists() or audit_source.is_symlink():
            raise RuntimeError('PREBOUND_AUDIT_ALREADY_EXISTS')
        request_path = request_source.resolve()
        audit_path = audit_source.resolve()
        executable = executable_source.resolve()

        runtime, qualification = self._controlled_pre_query_qualification(context_dir)
        observed_implementation = self.implementation()
        if (observed_implementation != runtime['implementation'] or
                identity(observed_implementation) != runtime['implementation_identity']):
            raise RuntimeError('PLANNER_IMPLEMENTATION_MISMATCH')
        expected_image = runtime['implementation']['image_id']
        if observed_implementation.get('image_id') != expected_image:
            raise RuntimeError('DOCKER_IMAGE_MISMATCH')
        if not isinstance(deployment_image_id, str) or deployment_image_id != expected_image:
            raise RuntimeError('DEPLOYMENT_IMAGE_ID_MISMATCH')
        probe_sha = c1.sha(executable.read_bytes())
        if runtime['implementation']['binaries'].get(executable.name) != probe_sha:
            raise RuntimeError('PROBE_IMPLEMENTATION_MISMATCH')

        request_bytes = request_path.read_bytes()
        request_sha = c1.sha(request_bytes)
        request = c1.strict_json(request_path)
        scripts = Path(__file__).resolve().parents[1]
        c3_dir = scripts / 'c3'
        if str(c3_dir) not in sys.path:
            sys.path.insert(0, str(c3_dir))
        from c3_controlled_request_adapter import validate_c3_bound_request
        validate_c3_bound_request(plan, request, self.problem.directory, context_dir)
        manifest = c1.strict_json(context_dir / 'context_manifest.json')
        cost = c1.strict_json(context_dir / 'controlled_costmap_identity.json')
        if (request['reference_context_id'] != manifest['reference_context_id'] or
                request['planner_configuration_identity'] != runtime['configuration_identity'] or
                request['baseline_hash'] != cost['content_id'] or
                request['baseline_frame_id'] != cost['metadata']['frame_id'] or
                request['baseline_geometry'] != cost['metadata']['geometry']):
            raise RuntimeError('PREBOUND_REQUEST_CONTEXT_MISMATCH')

        audit_path.parent.mkdir(parents=True, exist_ok=True)
        qualification.update({
            'implementation_identity_expected': runtime['implementation_identity'],
            'implementation_identity_observed': identity(observed_implementation),
            'docker_image_id': expected_image,
            'deployment_image_id': deployment_image_id,
            'deployment_image_record_source': 'DEPLOYMENT_LAUNCHER_RECORD',
            'probe_binary_sha256': probe_sha,
            'request_sha256': request_sha,
            'instance_ownership': 'VERIFIED',
            'implementation_identity': 'MATCHED',
        })
        qualification_path = audit_path.parent / 'pre_query_qualification.json'
        save(qualification_path, qualification)
        qualification_sha_before = c1.sha(qualification_path.read_bytes())
        log_path = audit_path.parent / 'probe.log'
        command = [str(executable), '--ros-args', '-p', 'request_file:=' + str(request_path),
                   '-p', 'audit_file:=' + str(audit_path), '-p',
                   'baseline_costmap_file:=' + str(context_dir / 'controlled_costmap.bin'), '-p',
                   'pre_query_qualification_file:=' + str(qualification_path)]
        def liveness_snapshot(label):
            """Capture owned process and Python graph state without changing the query."""
            processes = {}
            for role, owned_process, _ in getattr(self, 'owned', []):
                processes[role] = {
                    'pid': owned_process.pid,
                    'pgid': owned_process.pid,
                    'alive': owned_process.poll() is None,
                    'returncode': owned_process.returncode,
                    'processes': process_group(owned_process.pid),
                }
            try:
                graph = self.graph() if hasattr(self, 'graph') else None
                graph_error = None
            except Exception as error:
                graph = None
                graph_error = f'{type(error).__name__}: {error}'
            snapshot = {
                'label': label,
                'steady_time_ns': time.monotonic_ns(),
                'processes': processes,
                'graph': graph,
                'graph_error': graph_error,
            }
            save(audit_path.parent / f'probe_liveness_{label}.json', snapshot)
            return snapshot
        liveness_snapshot('before')
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, start_new_session=True)
        execution_status = 'NORMAL_EXIT'
        try:
            output, _ = process.communicate(timeout=float(outer_timeout))
        except subprocess.TimeoutExpired:
            execution_status = 'OUTER_TIMEOUT'
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                output, _ = process.communicate(timeout=3.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    output, _ = process.communicate(timeout=2.0)
                except subprocess.TimeoutExpired:
                    output = ''
            if process_group(process.pid):
                execution_status = 'PROCESS_TERMINATION_UNCONFIRMED'
        if execution_status == 'NORMAL_EXIT' and process.returncode != 0:
            execution_status = 'NONZERO_EXIT'
        log_path.write_text(output or '')
        liveness_snapshot('after')
        if c1.sha(request_path.read_bytes()) != request_sha:
            raise RuntimeError('PREBOUND_REQUEST_SHA_CHANGED')
        if c1.sha(qualification_path.read_bytes()) != qualification_sha_before:
            raise RuntimeError('PRE_QUERY_QUALIFICATION_SHA_CHANGED')
        if execution_status == 'OUTER_TIMEOUT':
            returncode = 124
        elif execution_status == 'PROCESS_TERMINATION_UNCONFIRMED':
            returncode = 125
        else:
            returncode = int(process.returncode)
        return PreboundQueryExecution(
            returncode=returncode, audit_path=audit_path, log_path=log_path,
            qualification_path=qualification_path, request_path=request_path,
            probe_path=executable,
            execution_status=execution_status, request_sha256=request_sha,
            probe_sha256=probe_sha, reference_context_id=manifest['reference_context_id'],
            planner_configuration_identity=runtime['configuration_identity'],
            planner_implementation_identity=runtime['implementation_identity'],
            docker_image_id=expected_image, deployment_image_id=deployment_image_id)

    def close(self):
        if self.duplicate is not None: self.node.destroy_publisher(self.duplicate)
        errors = []; details = []
        if any(role == 'planner' and process.poll() is None for role,process,_ in self.owned):
            try:
                state = self.state('/reference/planner_server',3)
                if state == 3: self.transition('/reference/planner_server',4); state = 2
                if state == 2: self.transition('/reference/planner_server',2); state = 1
                if state == 1: self.transition('/reference/planner_server',5)
            except Exception as error: errors.append(str(error))
        for role, process, log in reversed(self.owned):
            signals = []
            for sig, limit in ((signal.SIGTERM,3),(signal.SIGKILL,2)):
                if process_group(process.pid):
                    try: os.killpg(process.pid,sig); signals.append(sig.name)
                    except ProcessLookupError: pass
                try: process.wait(timeout=limit)
                except subprocess.TimeoutExpired: continue
                if not process_group(process.pid): break
            log.close()
            details.append(dict(role=role,pid=process.pid,pgid=process.pid,returncode=process.poll(),
                                signals=signals,remaining=process_group(process.pid)))
        end = time.monotonic()+7
        while True:
            self.spin(.2)
            nodes = self.node.get_node_names_and_namespaces()
            maps = len(self.node.get_publishers_info_by_topic('/reference/map'))
            tf = len(self.node.get_publishers_info_by_topic('/tf_static'))
            service_counts = {n:self.node.count_services(n) for n,_ in self.node.get_service_names_and_types()
                              if n.startswith(('/reference/planner_server/', '/reference/global_costmap/',
                                               '/reference/compute_path_to_pose/'))}
            if (nodes == [('c2_environment','/reference')] and maps == tf == 0 and
                    not any(service_counts.values())) or time.monotonic() >= end: break
        clean = all(d['returncode'] is not None and not d['remaining'] for d in details) and maps == tf == 0 and \
                nodes == [('c2_environment','/reference')] and not any(service_counts.values())
        self.cleanup_report = dict(status='PASS' if clean and not errors else 'FAIL', lifecycle_errors=errors,
                                   processes=details, nodes=nodes, map_publishers=maps, tf_publishers=tf,
                                   service_server_counts=service_counts)
        save(self.output/'cleanup_audit.json', self.cleanup_report)
        self.node.destroy_node()
        c1.require(self.cleanup_report['status'] == 'PASS', 'CLEANUP_FAILURE')


def math_yaw(q):
    import math
    return math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--problem', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inject-duplicate-map-source', action='store_true',
                        help='one minimal exception-cleanup regression; never publishes L1')
    parser.add_argument('--controlled-executable', type=Path, default=None)
    parser.add_argument('--controlled-relations', type=str, default='',
                        help='comma-separated directed relation indices, e.g. 0,1')
    args = parser.parse_args()
    problem = read_c1_problem(args.problem); restore_occupancy(problem)
    rclpy.init(); environment = None
    summary = dict(status='INCOMPLETE',problem_id=problem.problem_id, compute_path_submissions=0,
                   navigate_submissions=0,clear_service_calls=0)
    try:
        environment = ControlledPlannerEnvironment(problem,args.output,args.controlled_executable)
        before, graph = environment.start()
        if args.inject_duplicate_map_source:
            environment.duplicate = environment.node.create_publisher(OccupancyGrid,'/reference/map',
                QoSProfile(depth=1,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.TRANSIENT_LOCAL))
            environment.spin(.3)
            graph = environment.graph(); save(args.output/'duplicate_source_graph.json',graph)
            try: validate_ownership(graph)
            except ValueError as error:
                c1.require(str(error) == 'DUPLICATE_MAP_SOURCE', 'unexpected fault')
                summary.update(status='PASS', evidence_type='REAL_ROS_VERIFIED',
                               duplicate_source_rejected=True, expected_exception=str(error))
            else: raise RuntimeError('duplicate map source was accepted')
        else:
            target, report = environment.establish(before, graph, bool(args.controlled_executable))
            summary.update(report)
            summary.update(evidence_type='REAL_ROS_VERIFIED', context_directory=str(target))
            if args.controlled_executable:
                indices = [int(x) for x in args.controlled_relations.split(',') if x]
                for index in indices:
                    relation = problem.loaded['relations'][index]
                    code, audit = environment.run_controlled_query(target, relation,
                                                                  str(args.controlled_executable), args.output / ('query_%d' % index))
                    summary.setdefault('controlled_queries', []).append({'relation_index': index,
                        'returncode': code, 'audit': str(audit)})
                    if code != 0: raise RuntimeError('controlled query failed: relation index %d' % index)
    except Exception as error:
        summary.update(status='FAIL', error=str(error))
        raise
    finally:
        try:
            if environment: environment.close()
        except Exception as error:
            summary.update(status='FAIL',cleanup_error=str(error)); raise
        finally:
            problem.assert_source_unchanged()
            if environment:
                summary['cleanup'] = environment.cleanup_report
                save(args.output/'run_result.json',summary)
            if rclpy.ok(): rclpy.shutdown()
    print(json.dumps(summary, allow_nan=False))


if __name__ == '__main__':
    main()
