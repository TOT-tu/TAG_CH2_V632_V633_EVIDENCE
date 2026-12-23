#!/usr/bin/env python3
"""Bounded, lossless map/TF artifacts for the existing E2 Collector."""
from array import array
import gzip
import hashlib
import json
import math
from pathlib import Path
import resource
import time
import os

MAP_LIMIT_CELLS = 4_000_000
MAX_MAP_SNAPSHOTS = 6


def stamp_ns(stamp):
    return int(stamp.sec)*1_000_000_000+int(stamp.nanosec)


def map_record(msg, run_id, reason):
    width=int(msg.info.width); height=int(msg.info.height)
    if width <= 0 or height <= 0 or width*height > MAP_LIMIT_CELLS:
        raise ValueError('MAP_DIMENSIONS_INVALID')
    if msg.header.frame_id.lstrip('/') != 'map' or stamp_ns(msg.header.stamp) <= 0:
        raise ValueError('MAP_FRAME_OR_STAMP_INVALID')
    raw=array('b',msg.data).tobytes()
    if len(raw) != width*height:
        raise ValueError('MAP_DATA_LENGTH_INVALID')
    pose=msg.info.origin
    xyz=[float(getattr(pose.position,k)) for k in ('x','y','z')]
    quat=[float(getattr(pose.orientation,k)) for k in ('x','y','z','w')]
    resolution=float(msg.info.resolution)
    if not all(math.isfinite(x) for x in xyz+quat+[resolution]) or resolution <= 0 or abs(sum(x*x for x in quat)-1) > .01:
        raise ValueError('MAP_GEOMETRY_INVALID')
    metadata={'schema':'tag_ch2_full_occupancy_grid_v1','run_id':run_id,'topic':'/map',
              'reason':reason,'frame_id':msg.header.frame_id,'stamp_ns':stamp_ns(msg.header.stamp),
              'capture_monotonic_ns':time.monotonic_ns(),'origin_position_xyz':xyz,
              'origin_orientation_xyzw':quat,'resolution_m':resolution,'width':width,'height':height,
              'data_encoding':'signed_int8_row_major','data_length':len(raw),
              'data_sha256':hashlib.sha256(raw).hexdigest(),'status':'VALID'}
    return metadata,raw


def restore_map(metadata, raw):
    if (metadata.get('schema')!='tag_ch2_full_occupancy_grid_v1' or
        metadata.get('frame_id','').lstrip('/')!='map' or
        len(raw)!=metadata.get('data_length') or
        len(raw)!=metadata.get('width',0)*metadata.get('height',0) or
        hashlib.sha256(raw).hexdigest()!=metadata.get('data_sha256')):
        raise ValueError('MAP_ARTIFACT_INVALID')
    values=array('b');values.frombytes(raw)
    return values


def tf_record(transform):
    parent=transform.header.frame_id.lstrip('/');child=transform.child_frame_id.lstrip('/')
    if (parent,child) not in {('map','odom'),('odom','base_footprint'),('odom','base_link')}:
        return None
    tr=transform.transform
    trans=[float(getattr(tr.translation,k)) for k in ('x','y','z')]
    rot=[float(getattr(tr.rotation,k)) for k in ('x','y','z','w')]
    ts=stamp_ns(transform.header.stamp)
    if ts<=0 or not all(math.isfinite(x) for x in trans+rot):
        return None
    return {'parent':parent,'child':child,'stamp_ns':ts,'translation_xyz':trans,
            'rotation_xyzw':rot,'source_topic':'/tf','receive_monotonic_ns':time.monotonic_ns()}


def tf_pair_status(pair,map_stamp_ns,max_delta_ns=2_000_000_000):
    a=pair.get('map_to_odom');b=pair.get('odom_to_base')
    if not a or not b:return 'TF_CHAIN_MISSING'
    if a['parent']!='map' or a['child']!='odom' or b['parent']!='odom' or b['child'] not in {'base_footprint','base_link'}:
        return 'TF_FRAME_MISMATCH'
    if max(abs(a['stamp_ns']-map_stamp_ns),abs(b['stamp_ns']-map_stamp_ns),abs(a['stamp_ns']-b['stamp_ns']))>max_delta_ns:
        return 'TF_TIME_MISMATCH'
    return 'PASS'


class BoundedArtifactRecorder:
    def __init__(self,run_id,identity=None):
        self.run_id=run_id;self.started_ns=None;self.latest_map=None;self.snapshots={}
        self.latest_tf={};self.tf_samples={};self.errors=[];self.map_receive_monotonic_ns=None
        self.latest_map_valid=False
        self.rolling_latest_interval_ns=10_000_000_000
        self.last_rolling_persist_ns=None
        self.rolling_latest_path=None
        self.rolling_latest_status='NOT_CREATED'
        self.rolling_latest_write_elapsed_ns=0
        self.rolling_latest_write_count=0
        self.process_cpu_start_s=time.process_time();self.flush_start_ns=None
        self.identity=identity or {}

    def on_tf(self,message):
        for item in message.transforms:
            record=tf_record(item)
            if record is None:continue
            with open('/episode/diag_tf.jsonl','a') as diag:
                print(json.dumps(record),file=diag)
            if (record['parent'],record['child'])==('map','odom'):
                self.latest_tf['map_to_odom']=record
            else:self.latest_tf['odom_to_base']=record

    def tf_ready(self):
        if self.latest_map is None or not self.latest_map_valid:return False
        return tf_pair_status(self.latest_tf,stamp_ns(self.latest_map.header.stamp))=='PASS'

    def _capture(self,name,msg,event_stamp_ns=None):
        if name in self.snapshots:return
        if len(self.snapshots)>=MAX_MAP_SNAPSHOTS:
            self.errors.append('MAP_SNAPSHOT_BUDGET_EXCEEDED');return
        try:
            metadata,raw=map_record(msg,self.run_id,name)
        except (ValueError,OverflowError) as error:
            self.errors.append(str(error));return
        metadata['source_identity']=self.identity
        pair=dict(self.latest_tf)
        metadata['tf_pair_status']=tf_pair_status(pair,metadata['stamp_ns'])
        if event_stamp_ns is not None:
            metadata['boundary_event_stamp_ns']=event_stamp_ns
            metadata['map_minus_boundary_ns']=metadata['stamp_ns']-event_stamp_ns
            if abs(metadata['map_minus_boundary_ns'])>5_000_000_000:
                self.errors.append('MAP_EVENT_TIME_MISMATCH:'+name)
        self.snapshots[name]=(metadata,raw)
        self.tf_samples[name]={'map_stamp_ns':metadata['stamp_ns'],
                               'status':metadata['tf_pair_status'],
                               'map_to_odom':pair.get('map_to_odom'),
                               'odom_to_base':pair.get('odom_to_base'),
                               'world_to_map':'NOT_PUBLISHED_OR_NOT_VERIFIED'}

    def on_map(self,msg):
        self.latest_map=msg;self.map_receive_monotonic_ns=time.monotonic_ns()
        try:
            width=int(msg.info.width);height=int(msg.info.height)
            self.latest_map_valid=(msg.header.frame_id.lstrip('/')=='map' and stamp_ns(msg.header.stamp)>0
                and width>0 and height>0 and width*height<=MAP_LIMIT_CELLS
                and len(msg.data)==width*height and math.isfinite(float(msg.info.resolution))
                and float(msg.info.resolution)>0)
        except (AttributeError,TypeError,ValueError):self.latest_map_valid=False
        if not self.latest_map_valid:return
        if self.started_ns is None:return
        ts=stamp_ns(msg.header.stamp)
        if ts<self.started_ns:return
        if 'first_after_start' not in self.snapshots:
            self._capture('first_after_start',msg,self.started_ns)
        if ts>=self.started_ns+30_000_000_000:self._capture('intermediate_30s',msg)
        if ts>=self.started_ns+60_000_000_000:self._capture('intermediate_60s',msg)

    def _write_rolling_latest(self, output, metadata, raw):
        """Persist one bounded, replaceable last-valid map copy."""
        output=Path(output); output.mkdir(parents=True,exist_ok=True)
        started=time.monotonic_ns()
        data_tmp=output/'rolling_latest.int8.gz.tmp'
        meta_tmp=output/'rolling_latest.json.tmp'
        data_path=output/'rolling_latest.int8.gz'; meta_path=output/'rolling_latest.json'
        with data_tmp.open('wb') as handle:
            with gzip.GzipFile(fileobj=handle,mode='wb',mtime=0) as gz:gz.write(raw)
        os.replace(data_tmp,data_path)
        rolling=dict(metadata); rolling['reason']='rolling_latest'; rolling['rolling_latest']=True
        rolling['compressed_sha256']=hashlib.sha256(data_path.read_bytes()).hexdigest()
        meta_tmp.write_text(json.dumps(rolling,indent=2,sort_keys=True)+'\n')
        os.replace(meta_tmp,meta_path)
        self.rolling_latest_path=str(data_path)
        self.rolling_latest_status='PASS'
        self.rolling_latest_write_count += 1
        self.rolling_latest_write_elapsed_ns += time.monotonic_ns()-started

    def maybe_persist_rolling_latest(self, output, now_ns=None):
        if self.latest_map is None or not self.latest_map_valid:return
        now_ns=now_ns or time.monotonic_ns()
        if self.last_rolling_persist_ns is not None and now_ns-self.last_rolling_persist_ns < self.rolling_latest_interval_ns:return
        try:
            metadata,raw=map_record(self.latest_map,self.run_id,'rolling_latest')
            metadata['source_identity']=self.identity
            metadata['tf_pair_status']=tf_pair_status(dict(self.latest_tf),metadata['stamp_ns'])
            self._write_rolling_latest(output,metadata,raw)
            self.last_rolling_persist_ns=now_ns
        except (OSError,ValueError,OverflowError) as error:
            self.rolling_latest_status='FAIL:'+str(error)

    def on_boundary(self,event):
        name=event.get('event');ts=int(event.get('sim_time_ns',0))
        if name=='EXPLORATION_STARTED':
            self.started_ns=ts
            self.tf_samples['exploration_start']={'event_stamp_ns':ts,
                'map_stamp_ns':stamp_ns(self.latest_map.header.stamp) if self.latest_map is not None else None,
                'status':tf_pair_status(self.latest_tf,ts),
                'map_to_odom':self.latest_tf.get('map_to_odom'),
                'odom_to_base':self.latest_tf.get('odom_to_base'),
                'world_to_map':'NOT_PUBLISHED_OR_NOT_VERIFIED'}
        elif name in {'FRONTIER_EXHAUSTED','OURS_SATISFICING_STOP','ALL_BLACKLISTED'}:
            if self.latest_map is not None:self._capture('exploration_end',self.latest_map,ts)
            else:self.errors.append('EXPLORATION_END_MAP_MISSING')
        elif name=='RETURN_SUCCEEDED':
            if self.latest_map is not None:self._capture('return_succeeded',self.latest_map,ts)
            else:self.errors.append('RETURN_MAP_MISSING')

    def flush(self,output):
        self.flush_start_ns=time.monotonic_ns()
        output=Path(output);output.mkdir(parents=True,exist_ok=True)
        if self.latest_map is not None:
            self._capture('cleanup_final',self.latest_map)
            if 'exploration_end' not in self.snapshots and 'return_succeeded' not in self.snapshots:
                self._capture('terminal_failure_last_valid',self.latest_map)
        else:self.errors.append('FINAL_MAP_MISSING')
        files=[]
        for name,(metadata,raw) in self.snapshots.items():
            data_path=output/(name+'.int8.gz');meta_path=output/(name+'.json')
            with data_path.open('wb') as handle:
                with gzip.GzipFile(fileobj=handle,mode='wb',mtime=0) as gz:gz.write(raw)
            metadata['compressed_sha256']=hashlib.sha256(data_path.read_bytes()).hexdigest()
            meta_path.write_text(json.dumps(metadata,indent=2,sort_keys=True)+'\n')
            if list(restore_map(metadata,gzip.decompress(data_path.read_bytes())))!=list(array('b',raw)):
                self.errors.append('MAP_ROUNDTRIP_MISMATCH:'+name)
            files.append({'name':name,'metadata':meta_path.name,'data':data_path.name,
                          'stamp_ns':metadata['stamp_ns'],'status':metadata['status'],
                          'tf_pair_status':metadata['tf_pair_status']})
        tf_path=output/'numeric_tf_samples.json'
        tf_path.write_text(json.dumps({'schema':'tag_ch2_numeric_tf_samples_v1','run_id':self.run_id,
            'samples':self.tf_samples},indent=2,sort_keys=True)+'\n')
        needed={'first_after_start','intermediate_30s','exploration_end','return_succeeded','cleanup_final'}
        status='PASS' if needed<=set(self.snapshots) and not self.errors and all(
            self.tf_samples[n]['status']=='PASS' for n in needed) else 'NOT_VERIFIED'
        result={'schema':'tag_ch2_formal_collector_artifacts_v1','run_id':self.run_id,
                'source_identity':self.identity,
                'status':status,'files':files,'missing_snapshots':sorted(needed-set(self.snapshots)),
                'errors':self.errors,'tf_file':tf_path.name,'snapshot_count':len(files),
                'flush_completed_monotonic_ns':time.monotonic_ns(),
                'flush_duration_s':(time.monotonic_ns()-self.flush_start_ns)/1e9,
                'collector_process_cpu_s':time.process_time()-self.process_cpu_start_s,
                'collector_peak_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                'artifact_bytes':sum(p.stat().st_size for p in output.iterdir() if p.is_file()),
                'rolling_latest':{'status':self.rolling_latest_status,'path':self.rolling_latest_path,
                    'write_count':self.rolling_latest_write_count,
                    'write_elapsed_ns':self.rolling_latest_write_elapsed_ns},
                'terminal_failure_last_valid': 'terminal_failure_last_valid' in self.snapshots}
        (output/'artifact_manifest.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
        return result
