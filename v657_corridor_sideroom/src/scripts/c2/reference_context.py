"""C2 content identities, runtime qualification, comparison and atomic L1 publisher."""
import ctypes
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
from collections import Counter

from c1_problem_reader import c1, plain, read_c1_problem
from fixed_map_source import GEOMETRY_TOLERANCE

L1 = 'CONTROLLED_PLANNER_INITIALIZED'
DATA_FILES = ('controlled_occupancy_identity.json', 'controlled_costmap.bin',
              'controlled_costmap_identity.json', 'planner_runtime_configuration.json',
              'map_comparison.json', 'baseline_validation.json')


def identity(value):
    return c1.sha(c1.encoded(c1.canonical(plain(value))))


def content_payload(meta, raw, kind='costmap'):
    g = plain(meta['geometry'])
    g['quaternion_xyzw'] = plain(meta['quaternion_xyzw'])
    c1.require(type(g['width']) is int and type(g['height']) is int and
               len(raw) == g['width'] * g['height'] > 0, 'invalid content dimensions')
    return dict(schema=kind + '_content_v1',
                encoding='int8-row-major' if kind == 'occupancy' else 'uint8-row-major',
                frame_id=meta['frame_id'], geometry=g, raw_values_sha256=c1.sha(raw))


def policy(problem):
    robot = plain(problem.loaded['candidates']['robot_pose'])
    return dict(schema='c2_map_construction_v1', map_topic='/reference/map',
                map_frame=robot['frame_id'], base_frame='c2_reference_base',
                fixed_tf=dict(x=robot['robot_x'], y=robot['robot_y'], z=0.0, yaw=robot['robot_yaw']),
                source_time_policy='PRESERVE_C1_HEADER_AND_LOAD_TIME',
                use_sim_time=False, geometry_tolerance_rad_m=GEOMETRY_TOLERANCE,
                qos=dict(depth=1, reliability='RELIABLE', durability='TRANSIENT_LOCAL'),
                layers=['static_layer', 'inflation_layer'],
                action='/reference/compute_path_to_pose',
                static_footprint_clearing=False, subscribe_to_updates=False)


def query_policy(controlled=False):
    if controlled:
        return dict(schema='c2_2_controlled_query_policy_v1', compute_path_goals_allowed=1,
                    navigate_goals_allowed=0, clear_service_calls_allowed=1,
                    single_inflight=True, baseline_verification='FULL_CONTENT',
                    restore_method='ClearEntireCostmap', restore_confirmation_reads=2,
                    server_wait_seconds=5.0, query_seconds=15.0, cleanup_seconds=5.0,
                    service_wait_seconds=5.0, service_response_seconds=5.0,
                    restore_confirmation_interval_seconds=0.45, restore_total_timeout_seconds=5.0,
                    outer_query_deadline_seconds=30.0, baseline_check_policy='FULL_CONTENT',
                    post_query_mutation_policy='NO_CHANGE_OR_EXPECTED_NAVFN_START_CLEAR',
                    stable_read_min_update_periods=1, query_restore_policy_status='IMPLEMENTED')
    # C2-1 executes neither query nor restoration. Future policy changes create another ID.
    return dict(schema='c2_1_zero_action_policy_v1', compute_path_goals_allowed=0,
                navigate_goals_allowed=0, clear_service_calls_allowed=0,
                lifecycle_timeout_s=15.0, baseline_timeout_s=10.0,
                stable_read_min_update_periods=1, query_restore_policy_status='NOT_IMPLEMENTED')


def expected_parameters(frame):
    return {
        'planner': {'use_sim_time': False, 'planner_plugins': ['GridBased'],
                    'GridBased.plugin': 'nav2_navfn_planner::NavfnPlanner',
                    'GridBased.use_astar': False, 'GridBased.tolerance': 0.5,
                    'GridBased.allow_unknown': True, 'GridBased.use_final_approach_orientation': False,
                    'expected_planner_frequency': 20.0, 'costmap_update_timeout': 1.0},
        'global_costmap': {'use_sim_time': False, 'global_frame': frame,
                    'robot_base_frame': 'c2_reference_base', 'rolling_window': False,
                    'track_unknown_space': True, 'plugins': ['static_layer', 'inflation_layer'],
                    'filters': [], 'update_frequency': 3.0, 'publish_frequency': 2.0,
                    'footprint_padding': 0.01,
                    'static_layer.plugin': 'nav2_costmap_2d::StaticLayer',
                    'static_layer.enabled': True, 'static_layer.map_topic': '/reference/map',
                    'static_layer.subscribe_to_updates': False,
                    'static_layer.map_subscribe_transient_local': True,
                    'static_layer.footprint_clearing_enabled': False,
                    'inflation_layer.plugin': 'nav2_costmap_2d::InflationLayer',
                    'inflation_layer.enabled': True, 'inflation_layer.inflation_radius': 0.7,
                    'inflation_layer.cost_scaling_factor': 3.0}}


TYPE_NAMES = ('NOT_SET', 'BOOL', 'INTEGER', 'DOUBLE', 'STRING', 'BYTE_ARRAY',
              'BOOL_ARRAY', 'INTEGER_ARRAY', 'DOUBLE_ARRAY', 'STRING_ARRAY')


def typed_parameter(value):
    i = value.type
    c1.require(0 <= i < len(TYPE_NAMES), 'invalid ROS parameter type')
    attrs = (None, 'bool_value', 'integer_value', 'double_value', 'string_value',
             'byte_array_value', 'bool_array_value', 'integer_array_value',
             'double_array_value', 'string_array_value')
    v = getattr(value, attrs[i]) if i else None
    if i >= 5:
        v = list(v)
    if i == 2:
        v = str(v)
    if i == 7:
        v = [str(x) for x in v]
    return dict(type=TYPE_NAMES[i], value=v)


def validate_typed(params):
    for role, values in params.items():
        c1.require(role in ('planner', 'global_costmap') and bool(values), 'missing runtime role')
        for name, item in values.items():
            t, v = item['type'], item['value']
            c1.require(t in TYPE_NAMES and set(item) == {'type', 'value'}, 'invalid typed parameter')
            base = t[:-6] if t.endswith('_ARRAY') else t
            vs = v if t.endswith('_ARRAY') else [v]
            if t.endswith('_ARRAY'):
                c1.require(isinstance(v, list), 'parameter array required')
            for x in vs:
                if base == 'INTEGER':
                    c1.require(isinstance(x, str) and str(int(x)) == x and -2**63 <= int(x) < 2**63,
                               'parameter int64 must be decimal string')
                elif base == 'BOOL': c1.require(type(x) is bool, 'parameter bool type')
                elif base == 'DOUBLE': c1.require(type(x) is float and math.isfinite(x), 'parameter double type')
                elif base == 'STRING': c1.require(isinstance(x, str), 'parameter string type')
                elif base == 'BYTE': c1.require(type(x) is int and 0 <= x <= 255, 'parameter byte type')
                elif base == 'NOT_SET': c1.require(x is None, 'NOT_SET must be null')
    c1.require(set(params) == {'planner', 'global_costmap'}, 'incomplete runtime parameters')


def validate_parameters(params, frame):
    validate_typed(params)
    for role, fields in expected_parameters(frame).items():
        for name, expected in fields.items():
            actual = params.get(role, {}).get(name, {})
            c1.require(actual.get('value') == expected,
                       'PLANNER_CONFIGURATION_MISMATCH: ' + role + '/' + name)
    footprint = params['global_costmap'].get('footprint', {}).get('value')
    c1.require(isinstance(footprint, str) and json.loads(footprint) ==
               [[.22,.19],[.22,-.19],[-.22,-.19],[-.22,.19]],
               'PLANNER_CONFIGURATION_MISMATCH: footprint')
    radius = params['global_costmap'].get('robot_radius', {}).get('value')
    c1.require(type(radius) is float and radius > 0, 'PLANNER_CONFIGURATION_MISMATCH: robot_radius missing')


def validate_ownership(graph):
    pubs = graph['map_publishers']
    c1.require(len(pubs) == 1, 'DUPLICATE_MAP_SOURCE')
    c1.require(pubs[0]['node_name'] == 'fixed_map_source' and pubs[0]['node_namespace'] == '/reference'
               and pubs[0]['topic_type'] == 'nav_msgs/msg/OccupancyGrid'
               and pubs[0]['reliability'] == 'RELIABLE'
               and pubs[0]['durability'] == 'TRANSIENT_LOCAL', 'FIXED_MAP_SOURCE_INVALID')
    names = [tuple(x) for x in graph['nodes']]
    required = [('fixed_map_source','/reference'), ('planner_server','/reference'),
                ('global_costmap','/reference/global_costmap'), ('c2_environment','/reference')]
    c1.require(all(names.count(x) == 1 for x in required), 'PLANNER_INSTANCE_OWNERSHIP: nodes')
    extra = [x for x in names if x not in required]
    c1.require(len(extra) == 1 and extra[0][0].startswith('transform_listener_impl_'),
               'PLANNER_INSTANCE_OWNERSHIP: unexpected node')
    for key in ('get_costmap', 'planner_get_state', 'costmap_get_state', 'send_goal'):
        item = graph['services'][key]
        c1.require(item['server_count'] == 1 and item['owned_by_expected_node'],
                   'PLANNER_INSTANCE_OWNERSHIP: ' + key)
    c1.require(len(graph['tf_publishers']) == 1 and
               graph['tf_publishers'][0]['node_name'] == 'fixed_map_source', 'TF_SOURCE_INVALID')
    c1.require(graph['owned_processes_alive'] and graph['isolated_domain'], 'PLANNER_INSTANCE_OWNERSHIP')


def compare_maps(problem, meta, raw):
    old_meta = plain(problem.loaded['maps']['cost'])
    a = content_payload(old_meta, problem.raw_costmap)
    b = content_payload(meta, raw)
    geometry_equal = a['geometry'] == b['geometry'] and a['frame_id'] == b['frame_id']
    result = dict(c1_original_costmap_hash=identity(a), c2_controlled_costmap_hash=identity(b),
                  c1_costmap_geometry=a['geometry'], c2_costmap_geometry=b['geometry'],
                  geometry_comparison='EXACT' if geometry_equal else 'DIFFERENT',
                  comparison_method='EXACT_ROW_MAJOR' if geometry_equal else 'NONE',
                  costmap_comparison_status='COMPARABLE' if geometry_equal else 'NOT_COMPARABLE_GEOMETRY',
                  risk_input_policies=['ORIGINAL_FROZEN_INPUT', 'CONTROLLED_INPUT_VARIANT'],
                  strict_map_association='NOT_VERIFIED', corridor_analysis='DEFERRED',
                  different_cells=None, different_ratio=None, value_difference_histogram=None,
                  unknown_transitions=None, category_transitions=None, endpoint_neighborhoods=None)
    if not geometry_equal:
        return result
    def category(v):
        return 'unknown' if v == 255 else 'lethal' if v == 254 else 'inscribed' if v == 253 else 'free' if v == 0 else 'cost'
    pairs = list(zip(problem.raw_costmap, raw))
    count = sum(x != y for x,y in pairs)
    result.update(different_cells=count, identical_cells=len(raw)-count,
                  different_ratio=count/len(raw),
                  value_difference_histogram=dict(sorted(Counter(str(y-x) for x,y in pairs).items())),
                  unknown_transitions=dict(sorted(Counter(f'{x==255}->{y==255}' for x,y in pairs).items())),
                  category_transitions=dict(sorted(Counter(category(x)+'->'+category(y) for x,y in pairs).items())),
                  category_thresholds=dict(unknown=255, lethal=254, inscribed=253, free=0),
                  endpoint_neighborhoods=[])
    # 0.5 m square neighborhoods, integer centers use ordinary geometry here;
    # these are map diagnostics, not NavFn's planning worldToMap.
    g = meta['geometry']; robot = problem.loaded['candidates']['robot_pose']
    points = [(0, robot['robot_x'], robot['robot_y'])] + [
        (c['candidate_id'], c['representative_position_x'], c['representative_position_y'])
        for c in problem.loaded['candidates']['candidates']]
    for i,x,y in points:
        indices = [row*g['width']+col for row in range(g['height']) for col in range(g['width'])
                   if abs(g['origin_x']+(col+.5)*g['resolution']-x) <= .5 and
                      abs(g['origin_y']+(row+.5)*g['resolution']-y) <= .5]
        result['endpoint_neighborhoods'].append(dict(node=i, half_width_m=.5, cells=len(indices),
                  different_cells=sum(problem.raw_costmap[k] != raw[k] for k in indices)))
    return result


def context_payload(problem, occupancy, cost, runtime, construction, queries):
    return dict(context_identity_schema='tag_ch2_reference_context_v1', problem_id=problem.problem_id,
                controlled_occupancy_content_id=occupancy['content_id'], costmap_baseline_hash=cost['content_id'],
                planner_runtime_configuration_identity=runtime['configuration_identity'],
                planner_implementation_identity=runtime['implementation_identity'],
                map_construction_policy=construction, query_and_restore_policy=queries)


def validate_context(directory, problem_directory, require_report=True, controlled=False):
    root = Path(directory); problem = read_c1_problem(problem_directory)
    c1.require(root.is_dir() and not root.is_symlink(), 'unsafe context directory')
    manifest = c1.strict_json(root/'context_manifest.json')
    c1.require(type(manifest['schema_version']) is int and manifest['schema_version'] == 1 and manifest['validity_level'] == L1,
               'invalid L1 schema/level')
    c1.require(manifest['problem_id'] == problem.problem_id, 'context C1 problem identity mismatch')
    c1.require(set(manifest['file_sha256']) == set(DATA_FILES), 'context file list mismatch')
    for name in DATA_FILES:
        file = root/name
        c1.require(file.is_file() and not file.is_symlink() and
                   c1.sha(file.read_bytes()) == manifest['file_sha256'][name], 'context file hash: '+name)
    c1.require(manifest['source_identity'] == plain(problem.manifest['source_identity']) and
               manifest['c1_file_sha256'] == plain(problem.manifest['file_sha256']) and
               manifest['c1_manifest_sha256'] == c1.sha((problem.directory/'problem_manifest.json').read_bytes()),
               'context C1 source binding mismatch')
    occ = c1.strict_json(root/'controlled_occupancy_identity.json')
    cost = c1.strict_json(root/'controlled_costmap_identity.json')
    runtime = c1.strict_json(root/'planner_runtime_configuration.json')
    baseline = c1.strict_json(root/'baseline_validation.json')
    raw = (root/'controlled_costmap.bin').read_bytes()
    for obj, meta, data, kind in [(occ, plain(problem.loaded['maps']['occupancy']), problem.occupancy, 'occupancy'),
                                  (cost, cost['metadata'], raw, 'costmap')]:
        payload = content_payload(meta, data, kind)
        c1.require(obj['content_payload'] == payload and obj['content_id'] == identity(payload), 'forged content identity')
    c1.require(occ['source_metadata'] == plain(problem.loaded['maps']['occupancy']), 'occupancy metadata mismatch')
    validate_parameters(runtime['parameters'], problem.loaded['maps']['occupancy']['frame_id'])
    c1.require(identity(runtime['parameters']) == runtime['configuration_identity'], 'parameter identity mismatch')
    implementation = runtime['implementation']
    c1.require(implementation['schema'] == 'planner_implementation_v1' and
               implementation['image_id'].startswith('sha256:') and implementation['packages'] and
               all(implementation[k] for k in ('binaries', 'controller_files')), 'missing implementation identity')
    for values in (implementation['binaries'], implementation['controller_files']):
        c1.require(all(isinstance(h, str) and len(h) == 64 and all(c in '0123456789abcdef' for c in h)
                       for h in values.values()), 'invalid implementation hash')
    c1.require(identity(implementation) == runtime['implementation_identity'], 'implementation ID mismatch')
    payload = context_payload(problem, occ, cost, runtime, policy(problem), query_policy(controlled))
    c1.require(manifest['identity_payload'] == payload and
               manifest['reference_context_id'] == identity(payload), 'CONTEXT_IDENTITY_INVALID')
    c1.require(baseline['planner_state'] == 3 and baseline['costmap_state'] == 3 and
               baseline['map_roundtrip_verified'] is True, 'L1 runtime prerequisites missing')
    c1.require(baseline['compute_path_submissions'] == baseline['navigate_submissions'] ==
               baseline['clear_service_calls'] == 0, 'C2-1 prohibited operation')
    c1.require(baseline['runtime_parameters_before'] == baseline['runtime_parameters_after'] == runtime['parameters'],
               'runtime configuration changed')
    for graph in (baseline['graph_before'], baseline['graph_after']): validate_ownership(graph)
    samples = baseline['stable_samples']
    c1.require(len(samples) >= 2, 'missing stable reads')
    period = 1/runtime['parameters']['global_costmap']['update_frequency']['value']
    c1.require(all(s['content_id'] == cost['content_id'] for s in samples) and
               (int(samples[-1]['steady_ns'])-int(samples[-2]['steady_ns']))/1e9 >= period,
               'BASELINE_UNSTABLE')
    c1.require(c1.strict_json(root/'map_comparison.json') == compare_maps(problem, cost['metadata'], raw),
               'map comparison mismatch')
    report = dict(status='PASS', validity_level=L1, problem_id=problem.problem_id,
                  reference_context_id=manifest['reference_context_id'], evidence_type='RECORDED_RUNTIME_AUDIT',
                  source_map_association='NOT_VERIFIED')
    if require_report: c1.require(c1.strict_json(root/'validation_report.json') == report, 'invalid validation report')
    problem.assert_source_unchanged()
    return report


def publish_context(output, problem, metadata, raw, runtime, baseline, controlled=False):
    output = Path(output); output.mkdir(parents=True, exist_ok=True)
    problem.assert_source_unchanged()
    stage = Path(tempfile.mkdtemp(prefix='.staging_', dir=output))
    def write(name, data): (stage/name).write_bytes(c1.encoded(data)+b'\n')
    try:
        occ_payload = content_payload(problem.loaded['maps']['occupancy'], problem.occupancy, 'occupancy')
        cost_payload = content_payload(metadata, raw)
        occ = dict(content_payload=occ_payload, content_id=identity(occ_payload),
                   source_metadata=plain(problem.loaded['maps']['occupancy']))
        cost = dict(content_payload=cost_payload, content_id=identity(cost_payload), metadata=metadata)
        write('controlled_occupancy_identity.json', occ)
        write('controlled_costmap_identity.json', cost)
        (stage/'controlled_costmap.bin').write_bytes(raw)
        write('planner_runtime_configuration.json', runtime)
        write('map_comparison.json', compare_maps(problem, metadata, raw))
        write('baseline_validation.json', baseline)
        payload = context_payload(problem, occ, cost, runtime, policy(problem), query_policy(controlled))
        context_id = identity(payload)
        write('context_manifest.json', dict(schema_version=1, validity_level=L1, identity_payload=payload,
              reference_context_id=context_id, problem_id=problem.problem_id,
              source_identity=plain(problem.manifest['source_identity']),
              c1_file_sha256=plain(problem.manifest['file_sha256']),
              c1_manifest_sha256=c1.sha((problem.directory/'problem_manifest.json').read_bytes()),
              file_sha256={name:c1.sha((stage/name).read_bytes()) for name in DATA_FILES}))
        report = validate_context(stage, problem.directory, require_report=False, controlled=controlled)
        write('validation_report.json', report)
        validate_context(stage, problem.directory, controlled=controlled)
        for file in stage.iterdir():
            with file.open('rb') as stream: os.fsync(stream.fileno())
            file.chmod(0o444)
        fd = os.open(stage, os.O_RDONLY|os.O_DIRECTORY); os.fsync(fd); os.close(fd)
        target = output/('reference_context_'+context_id)
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renameat2(-100, os.fsencode(stage), -100, os.fsencode(target), 1) != 0:
            error = ctypes.get_errno()
            if error != 17: raise OSError(error, os.strerror(error))
            validate_context(target, problem.directory, controlled=controlled)
            # Equal content ID with different runtime/provenance is not an overwrite license.
            c1.require(all((target/n).read_bytes() == (stage/n).read_bytes()
                           for n in (*DATA_FILES, 'context_manifest.json', 'validation_report.json')),
                       'existing context has different audit/provenance; choose a new output parent')
            shutil.rmtree(stage)
        else: target.chmod(0o555)
        fd = os.open(output, os.O_RDONLY|os.O_DIRECTORY); os.fsync(fd); os.close(fd)
        return target, report
    finally:
        if stage.exists(): shutil.rmtree(stage)
