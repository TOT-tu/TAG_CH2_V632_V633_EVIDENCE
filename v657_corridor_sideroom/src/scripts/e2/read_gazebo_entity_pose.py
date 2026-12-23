#!/usr/bin/env python3
"""Read actual Gazebo Harmonic Pose_V via transport before Explorer Start."""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path
import subprocess
import time
if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2.multistart_contract import start_contract, FROZEN, canonical_sha256, sha256_file


def parse_json_stream(raw):
    """Parse gz JSON output that may contain more than one JSON document."""
    decoder = json.JSONDecoder()
    offset = 0
    documents = []
    while offset < len(raw):
        while offset < len(raw) and raw[offset].isspace():
            offset += 1
        if offset >= len(raw):
            break
        document, end = decoder.raw_decode(raw, offset)
        documents.append(document)
        offset = end
    if not documents:
        raise json.JSONDecodeError('no JSON document', raw, 0)
    pose_documents = [item for item in documents if isinstance(item, dict) and 'pose' in item]
    return pose_documents[-1] if pose_documents else documents[-1]


def pose_stamp(doc):
    """ProtoJSON omits scalar zeros. Reject coercion, invalid ranges and zero time."""
    header = doc.get('header')
    stamp = header.get('stamp') if isinstance(header, dict) else None
    if not isinstance(stamp, dict) or not {'sec', 'nsec'}.intersection(stamp):
        raise ValueError('GAZEBO_POSE_STAMP_INVALID')
    parts = []
    for key, upper in (('sec', 2**63), ('nsec', 10**9)):
        value = stamp.get(key, 0)
        if isinstance(value, str) and re.fullmatch(r'0|[1-9][0-9]{0,18}', value):
            value = int(value)
        if type(value) is not int or not 0 <= value < upper:
            raise ValueError('GAZEBO_POSE_STAMP_INVALID')
        parts.append(value)
    sec, nsec = parts
    if sec == nsec == 0:
        raise ValueError('GAZEBO_POSE_STAMP_INVALID')
    return sec, nsec


def stamped_documents(raw):
    """Return every Pose_V document, retaining its simulation time and order."""
    decoder = json.JSONDecoder()
    offset = 0
    rows = []
    while offset < len(raw):
        while offset < len(raw) and raw[offset].isspace():
            offset += 1
        if offset == len(raw):
            break
        doc, offset = decoder.raw_decode(raw, offset)
        if not isinstance(doc, dict) or not isinstance(doc.get('pose'), (list, dict)):
            raise ValueError('GAZEBO_POSE_V_FORMAT_INVALID')
        sec, nsec = pose_stamp(doc)
        ns = sec * 10**9 + nsec
        if rows and ns <= rows[-1][0]:
            raise ValueError('GAZEBO_POSE_TIMESTAMP_AMBIGUOUS' if ns == rows[-1][0]
                             else 'GAZEBO_POSE_STALE_OR_CLOCK_NOT_ADVANCING')
        rows.append((sec * 1_000_000_000 + nsec, doc))
    if not rows:
        raise ValueError('GAZEBO_POSE_V_EMPTY')
    return rows


def latest_entity_document(raw, name, after_stamp_ns=None):
    rows = stamped_documents(raw)
    max_stamp = max(stamp for stamp, _ in rows)
    if after_stamp_ns is not None and max_stamp <= after_stamp_ns:
        raise ValueError('GAZEBO_POSE_STALE_OR_CLOCK_NOT_ADVANCING')
    latest = [doc for stamp, doc in rows if stamp == max_stamp]
    if len(latest) != 1:
        raise ValueError('GAZEBO_POSE_TIMESTAMP_AMBIGUOUS')
    extract_pose(latest[0], name)
    return max_stamp, latest[0], len(rows)


def extract_pose(payload,name):
    poses=payload.get('pose',[])
    if isinstance(poses,dict):poses=[poses]
    matches=[p for p in poses if p.get('name')==name]
    if len(matches)!=1:raise ValueError('GAZEBO_ENTITY_IDENTITY_NOT_UNIQUE_OR_MISSING')
    pose=matches[0];p=pose.get('position',{});q=pose.get('orientation',{})
    try:
        xyz=[float(p[k]) for k in ('x','y','z')]
        quat=[float(q[k]) for k in ('x','y','z','w')]
    except (KeyError,TypeError,ValueError):
        raise ValueError('GAZEBO_POSE_INVALID') from None
    if not all(map(math.isfinite,xyz+quat)) or abs(sum(v*v for v in quat)-1)>.02:
        raise ValueError('GAZEBO_POSE_INVALID')
    yaw=math.atan2(2*(quat[3]*quat[2]+quat[0]*quat[1]),1-2*(quat[1]**2+quat[2]**2))
    sec, nsec = pose_stamp(payload)
    stamp = dict(payload['header']['stamp'])
    stamp.setdefault('sec', sec)
    stamp.setdefault('nsec', nsec)
    return {'entity_name':name,'frame':'world','position_xyz':xyz,'orientation_xyzw':quat,
            'yaw_rad':yaw,'gazebo_stamp':stamp}


def evaluate(payload,name,start):
    actual=extract_pose(payload,name)
    expected=[start[k] for k in ('world_x_m','world_y_m','world_z_m','world_yaw_rad')]
    actual['expected_world_pose']=expected
    actual['position_error_m']=math.dist(actual['position_xyz'],expected[:3])
    actual['yaw_error_rad']=abs(math.atan2(math.sin(actual['yaw_rad']-expected[3]),math.cos(actual['yaw_rad']-expected[3])))
    actual['status']='PASS' if actual['position_error_m']<=.15 and actual['yaw_error_rad']<=.20 else 'GAZEBO_START_POSE_MISMATCH'
    return actual


def read(world,name,start,output,metadata=None):
    topic=f'/world/{world}/pose/info'
    try:
        listing=subprocess.run(['gz','topic','-l'],capture_output=True,text=True,timeout=8,check=True)
        if topic not in listing.stdout.splitlines():raise ValueError('GAZEBO_POSE_TOPIC_MISSING')
        first=subprocess.run(['gz','topic','-e','-t',topic,'-n','1','--json-output'],
            capture_output=True,text=True,timeout=12,check=True)
        Path(str(output)+'.raw_first.jsonstream').write_text(first.stdout)
        first_stamp, _, first_count = latest_entity_document(first.stdout, name)
        response=subprocess.run(['gz','topic','-e','-t',topic,'-n','1','--json-output'],
            capture_output=True,text=True,timeout=12,check=True)
        Path(str(output)+'.raw_second.jsonstream').write_text(response.stdout)
        latest_stamp, payload, document_count = latest_entity_document(response.stdout, name, first_stamp)
        result=evaluate(payload,name,start)
        result.update(schema='tag_ch2_gazebo_entity_pose_readback_v1',source_topic=topic,
                      source_type='gz.msgs.Pose_V',read_monotonic_ns=time.monotonic_ns(),
                      first_stamp_ns=first_stamp,selected_stamp_ns=latest_stamp,
                      first_document_count=first_count,document_count=document_count,
                      raw_first_sha256=hashlib.sha256(first.stdout.encode()).hexdigest(),
                      raw_second_sha256=hashlib.sha256(response.stdout.encode()).hexdigest())
    except (OSError,ValueError,subprocess.SubprocessError,json.JSONDecodeError) as error:
        result={'schema':'tag_ch2_gazebo_entity_pose_readback_v1','status':'GAZEBO_ENTITY_POSE_NOT_VERIFIED',
                'source_topic':topic,'entity_name':name,'error_type':type(error).__name__,'error':str(error),
                'read_monotonic_ns':time.monotonic_ns()}
    if metadata:
        result.update(metadata)
    Path(output).write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--starts',type=Path,required=True)
    p.add_argument('--scene',choices=('bookstore','corridor'),default='bookstore')
    p.add_argument('--start',default='S1');p.add_argument('--start-alias')
    p.add_argument('--world',default='default')
    p.add_argument('--entity',default='mogi_bot');p.add_argument('--output',type=Path,required=True)
    p.add_argument('--episode-id',default='NOT_VERIFIED');p.add_argument('--algorithm-sha',default='NOT_VERIFIED')
    p.add_argument('--scene-sha',default='NOT_VERIFIED')
    a=p.parse_args()
    if a.world != {"bookstore": "default", "corridor": "corridor"}[a.scene]:
        raise SystemExit("GAZEBO_WORLD_NAME_MISMATCH")
    if sha256_file(a.starts) != start_contract(a.scene,a.start)['starts']:
        raise SystemExit('GAZEBO_START_CONFIG_SHA_MISMATCH')
    if a.scene_sha != start_contract(a.scene,a.start)['world']:
        raise SystemExit('GAZEBO_SCENE_SHA_MISMATCH')
    starts=json.loads(a.starts.read_text())['starts']
    if a.scene == 'bookstore':
        aliases={f'B{i}':f'S{i}' for i in range(3)}
        aliases.update({f'S{i}':f'S{i}' for i in range(3)})
    else:
        aliases=start_contract(a.scene,a.start)['aliases']
    if a.start not in aliases:
        raise SystemExit('GAZEBO_START_NAME_NOT_FOUND')
    start_name=aliases[a.start]
    alias=a.start_alias or (f'B{start_name[1:]}' if a.scene=='bookstore' else start_name)
    if alias != (f'B{start_name[1:]}' if a.scene=='bookstore' else start_name):
        raise SystemExit('GAZEBO_START_ALIAS_MISMATCH')
    if start_name not in starts: raise SystemExit('GAZEBO_START_NAME_NOT_FOUND')
    start=starts[start_name]
    pose=[start[k] for k in ('world_x_m','world_y_m','world_z_m','world_yaw_rad')]
    result=read(a.world,a.entity,start,a.output,{'scene_id':a.scene,'start_name':start_name,
        'start_alias':alias,'start_pose_sha256':canonical_sha256(pose),
        'start_config_sha256':sha256_file(a.starts),'world_sha256':a.scene_sha,
        'episode_id':a.episode_id,'algorithm_runtime_sha':a.algorithm_sha,'scene_sha256':a.scene_sha})
    print(json.dumps(result,sort_keys=True))
    if result['status']!='PASS':raise SystemExit(78)


if __name__=='__main__':main()
