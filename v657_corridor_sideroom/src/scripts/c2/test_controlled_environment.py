#!/usr/bin/env python3
"""E1--E5 deterministic tests using the production C1 writer fixture and C2 paths."""
from dataclasses import replace
import copy
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest import mock

from c1_problem_reader import c1, read_c1_problem, freeze, plain
from fixed_map_source import restore_occupancy, frozen_transform, check_geometry
import reference_context as ref


def require(ok, message):
    if not ok: raise AssertionError(message)


def rejects(call, text=None):
    try: call()
    except (ValueError, KeyError, TypeError, OSError) as error:
        if text: require(text in str(error), 'unexpected rejection: '+str(error))
        return str(error)
    raise AssertionError('invalid input was accepted')


def typed(v):
    if type(v) is bool: t='BOOL'
    elif type(v) is float: t='DOUBLE'
    elif type(v) is int: t='INTEGER'; v=str(v)
    elif isinstance(v,str): t='STRING'
    elif isinstance(v,list): t='STRING_ARRAY'
    else: raise AssertionError('unknown fixture type')
    return dict(type=t,value=v)


def parameters(frame):
    p = {role:{k:typed(v) for k,v in values.items()} for role,values in ref.expected_parameters(frame).items()}
    p['global_costmap'].update(footprint=typed('[[0.22,0.19],[0.22,-0.19],[-0.22,-0.19],[-0.22,0.19]]'),
                               robot_radius=typed(.1))
    p['planner']['large_integer'] = typed(9007199254741011)
    return p


def graph():
    return dict(nodes=[('fixed_map_source','/reference'),('planner_server','/reference'),
                       ('global_costmap','/reference/global_costmap'),('c2_environment','/reference'),
                       ('transform_listener_impl_fixture','/')],
                map_publishers=[dict(node_name='fixed_map_source',node_namespace='/reference',
                     topic_type='nav_msgs/msg/OccupancyGrid',reliability='RELIABLE',durability='TRANSIENT_LOCAL')],
                tf_publishers=[dict(node_name='fixed_map_source')],
                services={k:dict(server_count=1,owned_by_expected_node=True) for k in
                          ('get_costmap','planner_get_state','costmap_get_state','send_goal')},
                owned_processes_alive=True,isolated_domain=True)


def main():
    require(sys.flags.optimize == 0, 'Python assertions optimized')
    producer = c1.strict_json('tag_ch2_c1_producer.json')
    source = Path(producer['normal_directory'])
    problem = read_c1_problem(source)
    cases = {}; details = {}
    with tempfile.TemporaryDirectory(prefix='c2_contract_') as tmp:
        root = Path(tmp)
        def editable(name):
            p=root/name; shutil.copytree(source,p); p.chmod(0o755)
            for file in p.iterdir(): file.chmod(0o644)
            return p
        def edit_json(p,name,fn):
            obj=c1.strict_json(p/name); fn(obj); (p/name).write_bytes(c1.encoded(obj))

        errors=[]
        p=editable('damaged'); (p/'occupancy_grid.bin').write_bytes(b'bad')
        errors.append(rejects(lambda:read_c1_problem(p)))
        p=editable('schema'); edit_json(p,'problem_manifest.json',lambda d:d.update(schema_version=99))
        errors.append(rejects(lambda:read_c1_problem(p)))
        p=editable('source'); edit_json(p,'problem_manifest.json',lambda d:d['source_identity'].update(source_revision=''))
        errors.append(rejects(lambda:read_c1_problem(p)))
        p=editable('cross_source'); edit_json(p,'map_identity.json',lambda d:d['source_identity'].update(run_id='999'))
        manifest=c1.strict_json(p/'problem_manifest.json');manifest['file_sha256']['map_identity.json']=c1.sha((p/'map_identity.json').read_bytes())
        (p/'problem_manifest.json').write_bytes(c1.encoded(manifest))
        errors.append(rejects(lambda:read_c1_problem(p)))
        p=editable('racing'); real=c1.load_problem
        def racing(*args,**kwargs):
            value=real(*args,**kwargs)
            file=p/'occupancy_grid.bin'; data=file.read_bytes();file.write_bytes(data)
            return value
        with mock.patch.object(c1,'load_problem',side_effect=racing):
            errors.append(rejects(lambda:read_c1_problem(p),'CHANGED_DURING_LOAD'))
        rejects(lambda:problem.loaded.__setitem__('maps',{})) if hasattr(problem.loaded,'__setitem__') else None
        require(isinstance(problem.occupancy,bytes) and isinstance(problem.loaded['relations'],tuple), 'immutable data')
        cases['E1']='PASS'; details['E1']=errors

        msg=restore_occupancy(problem);meta=problem.loaded['maps']['occupancy']
        require(bytes(msg.data)==problem.occupancy and msg.data[0]==-1,'signed byte restoration')
        require(msg.info.width==30 and msg.info.height==30 and msg.header.frame_id==meta['frame_id'],'ROS metadata')
        require(msg.header.stamp.sec*10**9+msg.header.stamp.nanosec==int(meta['header_stamp_ns']),'time preserved')
        require(problem.loaded['maps']['cost']['geometry']['width']==60,'separate raw geometry')
        cases['E2']='PASS'

        tf=frozen_transform(problem);robot=problem.loaded['candidates']['robot_pose']
        require(tf.transform.translation.x==robot['robot_x'] and tf.transform.translation.y==robot['robot_y'] and
                tf.transform.translation.z==0 and tf.child_frame_id=='c2_reference_base','frozen TF')
        import math
        require(tf.transform.rotation.z==math.sin(robot['robot_yaw']/2) and
                tf.transform.rotation.w==math.cos(robot['robot_yaw']/2),'frozen TF yaw')
        for field in ('origin_z','origin_yaw'):
            bad=plain(meta);bad['geometry'][field]=.01
            rejects(lambda:check_geometry(bad),'UNSUPPORTED_MAP_GEOMETRY')
        bad=plain(meta);bad['quaternion_xyzw']=[0.,0.,math.sin(.1),math.cos(.1)]
        rejects(lambda:check_geometry(bad),'UNSUPPORTED_MAP_GEOMETRY')
        cases['E3']='PASS'

        params=parameters(meta['frame_id']);ref.validate_parameters(params,meta['frame_id'])
        for role,key,value in [('planner','GridBased.plugin','bad_plugin'),
                               ('planner','GridBased.use_astar',True),
                               ('global_costmap','static_layer.footprint_clearing_enabled',True)]:
            bad=copy.deepcopy(params);bad[role][key]=typed(value)
            rejects(lambda:ref.validate_parameters(bad,meta['frame_id']),'PLANNER_CONFIGURATION_MISMATCH')
        ref.validate_ownership(graph());bad=graph();bad['map_publishers']*=2
        rejects(lambda:ref.validate_ownership(bad),'DUPLICATE_MAP_SOURCE')
        bad=graph();bad['services']['get_costmap']['owned_by_expected_node']=False
        rejects(lambda:ref.validate_ownership(bad),'PLANNER_INSTANCE_OWNERSHIP')
        cases['E4']='PASS'

        cost_meta=plain(problem.loaded['maps']['cost']); raw=problem.raw_costmap
        h=ref.identity(ref.content_payload(cost_meta,raw)); altered=copy.deepcopy(cost_meta)
        altered['header_stamp_ns']='999999999'
        require(h==ref.identity(ref.content_payload(altered,raw)),'timestamps entered H0')
        require(h!=ref.identity(ref.content_payload(cost_meta,bytes([0])+raw[1:])),'raw change did not alter H0')
        altered['geometry']['origin_x']+=.1
        require(h!=ref.identity(ref.content_payload(altered,raw)),'geometry change did not alter H0')
        implementation=dict(schema='planner_implementation_v1',image_id='sha256:'+'1'*64,
                            packages={'fixture':'SYNTHETIC_TEST'},binaries={'planner':'2'*64},controller_files={'reader':'3'*64})
        runtime=dict(parameters=params,configuration_identity=ref.identity(params),implementation=implementation,
                     implementation_identity=ref.identity(implementation))
        baseline=dict(stable_samples=[dict(content_id=h,steady_ns='1000000000'),dict(content_id=h,steady_ns='1500000000')],
                      planner_state=3,costmap_state=3,map_roundtrip_verified=True,
                      runtime_parameters_before=params,runtime_parameters_after=params,
                      graph_before=graph(),graph_after=graph(),compute_path_submissions=0,navigate_submissions=0,clear_service_calls=0)
        target,report=ref.publish_context(root/'published',problem,cost_meta,raw,runtime,baseline)
        require(ref.validate_context(target,source)==report,'production offline roundtrip')
        again,_=ref.publish_context(root/'second',problem,cost_meta,raw,runtime,baseline)
        require(again.name==target.name,'context ID nondeterministic')
        occ=dict(content_id=ref.identity(ref.content_payload(meta,problem.occupancy,'occupancy')))
        cost=dict(content_id=h)
        base=ref.context_payload(problem,occ,cost,runtime,ref.policy(problem),ref.query_policy())
        for field in ('costmap_baseline_hash','planner_runtime_configuration_identity','planner_implementation_identity'):
            variant=copy.deepcopy(base);variant[field]='4'*64
            require(ref.identity(variant)!=ref.identity(base),'ID ignored '+field)
        variant=copy.deepcopy(base);variant['map_construction_policy']['use_sim_time']=True
        require(ref.identity(variant)!=ref.identity(base),'ID ignored map policy')
        require(params['planner']['large_integer']['value']=='9007199254741011','int64 loss')
        # Actual produced context, corrupted independently and rehashed to exercise deep validation.
        for label,filename,mutation in [
            ('h0','controlled_costmap_identity.json',lambda d:d.update(content_id='f'*64)),
            ('parameters','planner_runtime_configuration.json',lambda d:d.update(configuration_identity='f'*64)),
            ('level','baseline_validation.json',lambda d:d.update(planner_state=2)),
        ]:
            p=root/label;shutil.copytree(target,p);p.chmod(0o755)
            for file in p.iterdir():file.chmod(0o644)
            edit_json(p,filename,mutation)
            edit_json(p,'context_manifest.json',lambda d:d['file_sha256'].update({filename:c1.sha((p/filename).read_bytes())}))
            rejects(lambda:ref.validate_context(p,source))
        p=root/'duplicate';shutil.copytree(target,p);p.chmod(0o755)
        file=p/'context_manifest.json';file.chmod(0o644);file.write_text('{"schema_version":1,"schema_version":1}')
        rejects(lambda:ref.validate_context(p,source),'duplicate JSON key')
        p=root/'wrong_problem';shutil.copytree(target,p);p.chmod(0o755)
        file=p/'context_manifest.json';file.chmod(0o644)
        edit_json(p,'context_manifest.json',lambda d:d.update(problem_id='0'*64))
        rejects(lambda:ref.validate_context(p,source),'problem identity mismatch')
        cases['E5']='PASS'
        problem.assert_source_unchanged()
    Path('tag_ch2_c2_1_cases.json').write_text(json.dumps(dict(cases=cases,evidence_type='SYNTHETIC_TEST',details=details),indent=2)+'\n')
    print('E1 E2 E3 E4 E5 PASS: actual production loader/message/hash/publisher/validator paths')


if __name__=='__main__': main()
