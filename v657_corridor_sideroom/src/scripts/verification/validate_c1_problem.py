#!/usr/bin/env python3
"""C1 schema-1 strict loader, content identity and atomic publisher (stdlib)."""
import argparse
import csv
import ctypes
import datetime
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct

FILES = ('map_identity.json', 'occupancy_grid.bin', 'raw_costmap.bin',
         'candidate_pool.json', 'directed_relations.csv',
         'query_configuration.json', 'planner_configuration.json')
IDS = ('run_id','decision_id','freeze_id','joint_snapshot_id',
       'candidate_pool_snapshot_id','map_snapshot_id','map_epoch',
       'occupancy_content_version','cost_content_version','candidate_batch_id',
       'explorer_parameter_fingerprint','local_parameter_version')

def require(value, message):
    if not value:
        raise ValueError(message)

def strict_json(path):
    def pairs(items):
        result = {}
        for key,value in items:
            require(key not in result, 'duplicate JSON key: '+key)
            result[key]=value
        return result
    def reject(value):
        raise ValueError('nonstandard JSON number: '+value)
    data=json.loads(Path(path).read_text(encoding='utf-8'),
                    parse_constant=reject, object_pairs_hook=pairs)
    def finite(value):
        if isinstance(value,float): require(math.isfinite(value),'nonfinite JSON number')
        elif isinstance(value,dict):
            for v in value.values(): finite(v)
        elif isinstance(value,list):
            for v in value: finite(v)
    finite(data)
    return data

def canonical(value):
    # IEEE binary64 bits, not implementation-dependent float text, enter ID.
    if isinstance(value,float):
        require(math.isfinite(value),'nonfinite content')
        return {'__c1_f64__':struct.pack('>d',0.0 if value==0 else value).hex()}
    if isinstance(value,list): return [canonical(v) for v in value]
    if isinstance(value,dict): return {k:canonical(v) for k,v in value.items()}
    return value

def sha(data): return hashlib.sha256(data).hexdigest()
def encoded(data):
    return json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
def u64(value):
    require(isinstance(value,str) and re.fullmatch(r'0|[1-9][0-9]*',value)
            and int(value)<2**64,'u64 must be lossless decimal string')
    return int(value)
def number(value):
    require(type(value) in (int,float) and math.isfinite(value),'finite number required')
    return value
def close(a,b):
    return math.isclose(number(a),number(b),rel_tol=1e-12,abs_tol=1e-10)
def source_check(identity):
    for field in IDS: u64(identity[field])
    require(identity['run_id']!='0' and identity['freeze_id']!='0','empty lifecycle identity')
    require(bool(identity['source_revision'].strip()) and bool(identity['candidate_session_id'].strip()),'missing source')
    u64(identity['planner']['configuration_version'])

def config_canonical(values):
    fields=('distance_weight','sensor_range_m','gain_exponent','endpoint_policy',
            'start_tolerance_m','goal_tolerance_m','cost_epsilon','corridor_half_width_m',
            'occupied_threshold','risk_weight_occupied','risk_weight_unknown',
            'risk_weight_navigation_cost','max_candidates','max_candidate_map_time_delta_ns')
    return 'tag_ch2_local_config_v1|'+'|'.join(
        format(values[k],'.17g') if type(values[k]) is float else str(values[k]) for k in fields)

def fnv64(text):
    value=14695981039346656037
    for b in text.encode('utf-8'):value=((value^b)*1099511628211)%(2**64)
    return str(value)

def load_problem(directory, check_hashes=True, require_report=True):
    root=Path(directory)
    require(root.is_dir() and not root.is_symlink(),'problem must be directory')
    for name in FILES+('problem_manifest.json',):
        require((root/name).is_file() and not (root/name).is_symlink(),'missing/unsafe file '+name)
    manifest=strict_json(root/'problem_manifest.json')
    require(manifest['schema_version']==1,'unsupported schema')
    identity=manifest['source_identity'];source_check(identity)
    require(manifest['source_map_association_status']=='NOT_VERIFIED','unsupported source-map trust claim')
    require(manifest['export_status']=='C1_FIXED_PROBLEM_CAPTURED','not a captured problem')
    if check_hashes:
        require(set(manifest['file_sha256'])==set(FILES),'incorrect file list')
        for name in FILES: require(sha((root/name).read_bytes())==manifest['file_sha256'][name],'file hash mismatch: '+name)
    maps=strict_json(root/'map_identity.json');pool=strict_json(root/'candidate_pool.json')
    config=strict_json(root/'query_configuration.json');planner=strict_json(root/'planner_configuration.json')
    for obj in (maps,pool,config,planner):
        require(obj['source_identity']==identity,'source identity mismatch')
    require(maps['map_snapshot_id']==identity['map_snapshot_id'] and maps['map_epoch']==identity['map_epoch'],'map identity mismatch')
    for stream,binary in [('occupancy','occupancy_grid.bin'),('cost','raw_costmap.bin')]:
        meta=maps[stream];g=meta['geometry'];raw=(root/binary).read_bytes()
        require(type(g['width']) is int and type(g['height']) is int and g['width']>0 and g['height']>0,'invalid map size')
        require(len(raw)==g['width']*g['height'],'binary size mismatch')
        require(number(g['resolution'])>0 and all(math.isfinite(number(g[k])) for k in ['origin_x','origin_y','origin_yaw','origin_z']),'invalid map geometry')
        require(isinstance(meta['frame_id'],str) and meta['frame_id'],'missing frame')
        require(len(meta['quaternion_xyzw'])==4 and close(sum(number(x)**2 for x in meta['quaternion_xyzw']),1),'invalid quaternion')
        for key in ['receive_version','content_version','epoch','header_stamp_ns','map_load_time_ns','update_time_ns','received_sim_time_ns','received_steady_time_ns']:
            # Times are signed decimal nanoseconds, identities are unsigned.
            if key.endswith('_ns'): require(isinstance(meta[key],str) and re.fullmatch(r'-?[0-9]+',meta[key]),'invalid timestamp')
            else:u64(meta[key])
        require(meta['content_version']==identity['occupancy_content_version' if stream=='occupancy' else 'cost_content_version'] and meta['epoch']==identity['map_epoch'],'stream identity mismatch')
        if stream=='occupancy': require(all(b==255 or b<=100 for b in raw),'invalid signed occupancy encoding')
        require(meta['encoding']==('int8-row-major' if stream=='occupancy' else 'uint8-row-major'),'wrong grid encoding')
    require(maps['occupancy']['frame_id']==maps['cost']['frame_id'],'map frame mismatch')
    m=manifest['candidate_count'];candidates=pool['candidates'];robot=pool['robot_pose']
    require(type(m) is int and m>0 and len(candidates)==m,'candidate count mismatch')
    require(pool['candidate_pool_snapshot_id']==identity['candidate_pool_snapshot_id'],'pool identity mismatch')
    require(pool['candidate_session_id']==identity['candidate_session_id'] and pool['candidate_batch_id']==identity['candidate_batch_id'] and pool['candidate_source_revision']==identity['source_revision'],'batch identity mismatch')
    require(pool['candidate_source_kind']=='MAIN_FRONTIER_EXPLORER_POST_SUPPRESSION' and pool['suppression_status']=='CONFIRMED_FILTERED' and pool['processing_mode']=='NORMAL','invalid formal candidate source')
    require(pool['parameter_fingerprint']==identity['explorer_parameter_fingerprint'],'parameter identity mismatch')
    for metadata in [pool['source_version_metadata']]+[c['source_version_metadata'] for c in candidates]:
        for key,value in metadata.items():
            if value is not None:
                if key=='source_timestamp_ns': require(isinstance(value,str) and re.fullmatch(r'-?[0-9]+',value),'invalid source timestamp')
                else:u64(value)
    require(robot['frame_id']==maps['occupancy']['frame_id'],'robot frame mismatch')
    for k in ['robot_x','robot_y','robot_yaw']:number(robot[k])
    require(robot['pose_source'] and isinstance(robot['pose_timestamp_ns'],str),'missing frozen robot evidence')
    if robot['pose_version'] is not None:u64(robot['pose_version'])
    positions={0:(robot['robot_x'],robot['robot_y'])};gains={}
    for i,c in enumerate(candidates,1):
        require(c['candidate_id']==i and c['sorted_position']==i-1,'candidate order mismatch')
        require(c['source_frame_id']==robot['frame_id'],'candidate frame mismatch')
        require(type(c['frontier_size']) is int and c['frontier_size']>=0,'invalid gain')
        require(c['navigation_status']=='POSITION_VALID_PATH_NOT_VERIFIED','invalid candidate navigation status')
        require(c['position_source'] in ['GOAL_POINT','CENTER_FALLBACK'],'invalid representative source')
        for k in ['representative_position_x','representative_position_y','centroid_x','centroid_y','center_x','center_y']:number(c[k])
        selected='goal' if c['position_source']=='GOAL_POINT' else 'center'
        require(c[selected+'_validation']=='VALID','representative not validated')
        require(c['representative_position_x']==c[selected+'_x'] and c['representative_position_y']==c[selected+'_y'],'representative mismatch')
        positions[i]=(c['representative_position_x'],c['representative_position_y']);gains[i]=c['frontier_size']
    values=config['values'];require(config['local_parameter_version']==identity['local_parameter_version'],'config version mismatch')
    require(config['canonical']==config_canonical(values) and fnv64(config['canonical'])==config['local_parameter_version'],'configuration canonical/fingerprint mismatch')
    require(config['effective_horizon']==manifest['effective_horizon']==min(config['configured_horizon'],m) and 0<manifest['effective_horizon']<=m,'invalid horizon')
    require(values['endpoint_policy']=='REQUEST_ENDPOINT_ADJUSTED','unsupported endpoint policy')
    for key in ['distance_weight','sensor_range_m','gain_exponent','start_tolerance_m','goal_tolerance_m','cost_epsilon','corridor_half_width_m','risk_weight_occupied','risk_weight_unknown','risk_weight_navigation_cost']:
        require(number(values[key])>=0,'invalid configuration '+key)
    require(planner['planner_runtime_configuration_status']=='NOT_VERIFIED' and planner['planner_id'] and planner['planner_action_name'] and type(planner['planner_use_start']) is bool,'invalid planner evidence')
    u64(planner['planner_configuration_version'])
    require(identity['planner']==dict(action_name=planner['planner_action_name'],planner_id=planner['planner_id'],use_start=planner['planner_use_start'],configuration_identity=planner['relevant_configuration_identity'],configuration_source=planner['planner_configuration_source'],configuration_version=planner['planner_configuration_version']),'planner source identity mismatch')
    require(planner['relevant_configuration_identity']==config['canonical'],'planner/config identity mismatch')
    with (root/'directed_relations.csv').open(newline='',encoding='utf-8') as stream:
        reader=csv.DictReader(stream);relations=list(reader)
    require(len(relations)==m*m,'relation count mismatch')
    expected={(i,j) for i in range(m+1) for j in range(1,m+1) if i!=j};seen=set()
    normalized=[]
    for row in relations:
        require(None not in row and all(v is not None for v in row.values()),'malformed CSV row')
        i,j=int(row['source_node_id']),int(row['target_node_id']);require((i,j) in expected and (i,j) not in seen,'invalid or duplicate edge');seen.add((i,j))
        require(row['candidate_pool_snapshot_id']==identity['candidate_pool_snapshot_id'] and row['parameter_version']==identity['local_parameter_version'],'edge identity mismatch')
        for label,node in [('source',i),('target',j)]:
            require(close(float(row[label+'_x']),positions[node][0]) and close(float(row[label+'_y']),positions[node][1]),'relation endpoint mismatch')
        for label,node in [('start',i),('goal',j)]:
            require(close(float(row['requested_'+label+'_x']),positions[node][0]) and close(float(row['requested_'+label+'_y']),positions[node][1]),'query endpoint mismatch')
        dx,dy=positions[j][0]-positions[i][0],positions[j][1]-positions[i][1]
        heading=math.atan2(dy,dx) if dx or dy else 0.
        start_yaw=robot['robot_yaw'] if i==0 else heading
        goal_yaw=(robot['robot_yaw'] if i==0 else 0.) if not(dx or dy) else heading
        require(close(float(row['requested_start_yaw']),start_yaw) and close(float(row['requested_goal_yaw']),goal_yaw),'query heading mismatch')
        require(close(float(row['target_information_gain']),gains[j]),'edge gain mismatch')
        cost=values['distance_weight']*max(0.,math.hypot(dx,dy)-values['sensor_range_m'])/max(1,gains[j])**values['gain_exponent']
        require(close(float(row['heuristic_cost']),cost),'heuristic mismatch')
        require(row['frame_id']==robot['frame_id'] and row['planner_id']==planner['planner_id'] and row['planner_use_start']==str(planner['planner_use_start']).lower(),'edge planner mismatch')
        normalized.append({k:(int(v) if k in ['source_node_id','target_node_id'] else float(v) if k not in ['frame_id','planner_id','planner_use_start','candidate_pool_snapshot_id','parameter_version'] else v) for k,v in row.items()})
    require(seen==expected,'missing directed edge')
    # Semantic problem identity excludes source runtime IDs, timestamps and
    # output paths, while retaining ordered nodes and complete geometry/data.
    content={'schema':1,'maps':{s:{'geometry':maps[s]['geometry'],'frame_id':maps[s]['frame_id'],'quaternion_xyzw':maps[s]['quaternion_xyzw'],'sha256':sha((root/b).read_bytes())} for s,b in [('occupancy','occupancy_grid.bin'),('cost','raw_costmap.bin')]},
             'candidates':[{k:v for k,v in c.items() if k!='source_version_metadata'} for c in candidates],'robot_pose':{k:robot[k] for k in ['robot_x','robot_y','robot_yaw','frame_id']},
             'relations':[{k:v for k,v in row.items() if k not in ['candidate_pool_snapshot_id','parameter_version']} for row in normalized],
             'configuration':{k:v for k,v in config.items() if k!='source_identity'},
             'planner':{k:v for k,v in planner.items() if k!='source_identity'}}
    problem_id=sha(encoded(canonical(content)))
    if check_hashes:require(problem_id==manifest['problem_id'],'problem content identity mismatch')
    if require_report:
        report=strict_json(root/'validation_report.json')
        require(report==dict(problem_id=problem_id,candidate_count=m,relation_count=len(relations),status='PASS'),'invalid validation report')
    return dict(problem_id=problem_id,candidate_count=m,relation_count=len(relations),status='PASS',maps=maps,candidates=pool,configuration=config,relations=normalized)

def publish(staging):
    stage=Path(staging).resolve();require(stage.name.startswith('.staging_'),'unsafe staging name')
    manifest=strict_json(stage/'problem_manifest.json')
    manifest['export_status']='C1_FIXED_PROBLEM_CAPTURED'
    (stage/'problem_manifest.json').write_bytes(encoded(manifest)+b'\n')
    loaded=load_problem(stage,False,False)
    manifest.update(problem_id=loaded['problem_id'],file_sha256={name:sha((stage/name).read_bytes()) for name in FILES},created_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    (stage/'problem_manifest.json').write_bytes(encoded(manifest)+b'\n')
    load_problem(stage,True,False)
    report={k:loaded[k] for k in ['problem_id','candidate_count','relation_count','status']}
    (stage/'validation_report.json').write_bytes(encoded(report)+b'\n')
    target=stage.parent/('problem_'+loaded['problem_id'])
    # Linux renameat2 NOREPLACE prevents overwriting even with concurrent writers.
    libc=ctypes.CDLL(None,use_errno=True)
    for f in stage.iterdir():
        with f.open('rb') as stream:os.fsync(stream.fileno())
        f.chmod(0o444)
    fd=os.open(stage,os.O_RDONLY|os.O_DIRECTORY);os.fsync(fd);os.close(fd)
    if libc.renameat2(-100,os.fsencode(stage),-100,os.fsencode(target),1)!=0:
        error=ctypes.get_errno()
        if error!=17:raise OSError(error,os.strerror(error))
        existing=load_problem(target)
        old=strict_json(target/'problem_manifest.json')
        require(existing['problem_id']==loaded['problem_id'] and old['file_sha256']==manifest['file_sha256'] and old['source_identity']==manifest['source_identity'],'published ID collision/different provenance; refusing overwrite')
        shutil.rmtree(stage)
        return dict(directory=str(target),problem_id=loaded['problem_id'],newly_published=False)
    target.chmod(0o555)
    fd=os.open(target.parent,os.O_RDONLY|os.O_DIRECTORY);os.fsync(fd);os.close(fd)
    return dict(directory=str(target),problem_id=loaded['problem_id'],newly_published=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--publish',action='store_true')
    args=parser.parse_args()
    result=publish(args.directory) if args.publish else load_problem(args.directory)
    print(json.dumps({k:v for k,v in result.items() if k not in ['maps','candidates','configuration','relations']},allow_nan=False))

if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps({'status':'FAIL','reason':str(error)}))
        raise SystemExit(1)
