#!/usr/bin/env python3
"""Evaluate a frozen world mask against a captured map, with explicit admission."""
import argparse
import gzip
import json
import math
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from scripts.e2.bookstore_coverage_reference import coverage
from scripts.e2.formal_episode_artifacts import restore_map


def yaw(q):
    x,y,z,w=map(float,q)
    return math.atan2(2*(w*z+x*y),1-2*(y*y+z*z))


def rot(angle):
    c,s=math.cos(angle),math.sin(angle)
    return np.array([[c,-s],[s,c]])


def start_transform(gazebo, tf_samples):
    sample=tf_samples['samples'].get('exploration_start')
    if gazebo.get('status')!='PASS' or not sample or sample.get('status')!='PASS':
        raise ValueError('START_POSE_OR_TF_NOT_VERIFIED')
    a,b=sample['map_to_odom'],sample['odom_to_base']
    if not a or not b or a['child']!='odom' or b['parent']!='odom':
        raise ValueError('START_TF_CHAIN_INVALID')
    if abs(a['stamp_ns']-b['stamp_ns'])>2_000_000_000:
        raise ValueError('START_TF_TIME_MISMATCH')
    gaz_stamp=gazebo['gazebo_stamp']
    gaz_ns=int(gaz_stamp.get('sec',0))*1_000_000_000+int(gaz_stamp.get('nsec',0))
    if abs(gaz_ns-sample['event_stamp_ns'])>30_000_000_000:
        raise ValueError('GAZEBO_START_TF_TIME_MISMATCH')
    map_yaw=yaw(a['rotation_xyzw'])+yaw(b['rotation_xyzw'])
    map_xy=np.asarray(a['translation_xyz'][:2])+rot(yaw(a['rotation_xyzw']))@np.asarray(b['translation_xyz'][:2])
    world_yaw=float(gazebo['yaw_rad']);world_xy=np.asarray(gazebo['position_xyz'][:2])
    r=rot(map_yaw-world_yaw);t=map_xy-r@world_xy
    return r,t,{'world_start_xy':world_xy.tolist(),'map_start_xy':map_xy.tolist(),
                'world_to_map_yaw_rad':map_yaw-world_yaw,'world_to_map_translation_xy_m':t.tolist(),
                'gazebo_to_exploration_start_delta_s':(sample['event_stamp_ns']-gaz_ns)/1e9,
                'map_to_odom_stamp_ns':a['stamp_ns'],'odom_to_base_stamp_ns':b['stamp_ns']}


def structural_residuals(reference, map_grid, map_meta, r, t):
    # Fixed obstacle boundary sample. No transform fitting and no score driven selection.
    obstacle=reference['obstacle'].astype(bool)
    env=reference['environment_free'].astype(bool)
    boundary=ndimage.binary_dilation(env)&obstacle
    yy,xx=np.nonzero(boundary)
    coords=np.column_stack((xx,yy))
    coords=coords[::max(1,len(coords)//4000)]
    if len(coords)<80:raise ValueError('REFERENCE_STRUCTURE_INSUFFICIENT')
    ref_origin=np.asarray(reference['origin_world_xy_m'])
    world=ref_origin+(coords+.5)*reference['resolution_m']
    mapped=world@r.T+t
    occ_y,occ_x=np.nonzero(map_grid>=50)
    if len(occ_x)<80:raise ValueError('MAP_OCCUPIED_STRUCTURE_INSUFFICIENT')
    map_origin=np.asarray(map_meta['origin_position_xyz'][:2]);mr=rot(yaw(map_meta['origin_orientation_xyzw']))
    occupied=map_origin+np.column_stack((occ_x+.5,occ_y+.5))@mr.T*map_meta['resolution_m']
    tree=cKDTree(occupied)
    d,_=tree.query(mapped,k=1)
    start=np.asarray(reference['start_world_pose'][:2])
    dx=world-start
    regions=(dx[:,0]>=0).astype(int)+2*(dx[:,1]>=0).astype(int)
    summary={}
    for k in range(4):
        values=d[regions==k]
        summary[str(k)]={'count':len(values),'p95_m':float(np.percentile(values,95)) if len(values) else None,
                         'max_m':float(np.max(values)) if len(values) else None}
    passed=all(v['count']>=20 and v['p95_m']<=.10 for v in summary.values()) and np.percentile(d,95)<=.10
    return {'status':'PASS' if passed else 'NOT_VERIFIED','method':'FROZEN_REFERENCE_OBSTACLE_BOUNDARY_NEAREST_OCCUPIED',
            'global_p95_m':float(np.percentile(d,95)),'global_max_m':float(np.max(d)),
            'sample_count':len(d),'region_residuals':summary,'threshold_p95_m':.10}


def evaluate(artifacts, gazebo_path, reference_json, reference_npz):
    manifest=json.loads((artifacts/'artifact_manifest.json').read_text())
    result={'schema':'tag_ch2_calibration_map_evaluation_v1','run_id':manifest.get('run_id'),
            'status':'COVERAGE_NOT_VERIFIED','certified_coverage':None}
    if manifest.get('status')!='PASS':
        result['reason']='COLLECTOR_ARTIFACTS_NOT_VERIFIED';return result
    reference=json.loads(reference_json.read_text())
    if reference.get('reference_admission')!='BOOKSTORE_REFERENCE_REGION_ACCEPTED':
        result['reference_admission']=reference.get('reference_admission')
    with np.load(reference_npz) as masks:
        ref=dict(environment_free=masks['environment_free'],obstacle=masks['obstacle'],
                 origin_world_xy_m=reference['origin_world_xy_m'],resolution_m=reference['resolution_m'],
                 start_world_pose=reference['start_world_pose'])
    final=next((f for f in manifest['files'] if f['name']=='cleanup_final'),None)
    if final is None:
        result['reason']='FINAL_MAP_MISSING';return result
    meta=json.loads((artifacts/final['metadata']).read_text())
    raw=gzip.decompress((artifacts/final['data']).read_bytes())
    grid=np.asarray(restore_map(meta,raw),dtype=np.int8).reshape(meta['height'],meta['width'])
    result['map_data_sha256']=meta['data_sha256'];result['map_stamp_ns']=meta['stamp_ns']
    try:
        gazebo=json.loads(gazebo_path.read_text())
        samples=json.loads((artifacts/manifest['tf_file']).read_text())
        if gazebo.get('entity_name')!='mogi_bot' or samples.get('run_id')!=manifest.get('run_id'):
            raise ValueError('RUN_OR_ENTITY_IDENTITY_MISMATCH')
        r,t,pose_detail=start_transform(gazebo,samples)
        result['pose_transform']=pose_detail
        structural=structural_residuals(ref,grid,meta,r,t)
        result['registration']=structural
        if structural['status']!='PASS':
            result['status']='CH2_REAL_MAP_REGISTRATION_FAILED';return result
        # A LIMITED reference can produce a diagnostic value, never a certified one.
        count=coverage(ref['environment_free'],ref['origin_world_xy_m'],(r,t),grid,
                       meta['origin_position_xyz'][:2],meta['resolution_m'],'PASS',
                       grid_yaw=yaw(meta['origin_orientation_xyzw']),reference_status='PASS')
        result['diagnostic_coverage']=count
        if reference.get('reference_admission')=='BOOKSTORE_REFERENCE_REGION_ACCEPTED':
            result['status']='PASS';result['certified_coverage']=count['coverage']
        else:result['status']='CH2_CALIBRATION_DATA_CAPTURED_REFERENCE_PENDING'
    except (OSError,KeyError,TypeError,ValueError) as error:
        result['reason']=str(error)
    return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--artifacts',type=Path,required=True)
    p.add_argument('--gazebo-pose',type=Path,required=True);p.add_argument('--reference-json',type=Path,required=True)
    p.add_argument('--reference-npz',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();result=evaluate(a.artifacts,a.gazebo_pose,a.reference_json,a.reference_npz)
    a.output.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n');print(result['status'])


if __name__=='__main__':main()
