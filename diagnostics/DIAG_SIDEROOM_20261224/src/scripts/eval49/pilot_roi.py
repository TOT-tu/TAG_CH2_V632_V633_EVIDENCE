"""Fixed ROI diagnostics for eval49 identities. Never issue a formal receipt."""
import json
import sys
from pathlib import Path
from contracts import read, require, validate_request, D
sys.path.insert(0,str(D.parents[1]))
from scripts.e2.multistart_contract import resolve_scene_start
from scripts.e2.scene_start_audit import ROOT, calibrate
from scripts.e2.formal_landmarks import assess
from scripts.e2.tag_ch2_simple_map_coverage_evaluator import start_transform, load_snapshot, evaluate_snapshot


def coverage(e, validator=validate_request):
    r = read(e/'request.json')
    validator(r)
    scene = r['scene']
    b = resolve_scene_start(ROOT,scene,r['start'])
    root = e/'metrics/full_map_artifacts'
    m = read(root/'artifact_manifest.json')
    tf = read(root/'numeric_tf_samples.json')
    g = read(e/'gazebo_initial_entity_pose.json')
    require(g['status']=='PASS' and g['episode_id']==r['episode_id']==tf['run_id']==m['run_id']
            and all(g[k]==b[k] for k in ('scene_id','start_name','start_alias','world_sha256',
                                        'start_pose_sha256','start_config_sha256')),'BINDING')
    _,t,d = start_transform(g,tf)
    transform = (float(d['world_to_map_yaw_rad']),*t.tolist())
    report,points = calibrate(scene)
    roi = dict(reference_raster_resolution_m=report['resolution'])
    out = dict(request=r,roi_cells=len(points),mask=report['mask_sha256'],frames={})
    for entry in m['files']:
        name = entry['name']
        if name not in ('exploration_end','return_succeeded','cleanup_final','terminal_failure_last_valid'):
            continue
        meta,grid,raw,compressed = load_snapshot(root,entry)
        require(meta['data_sha256']==raw and meta['compressed_sha256']==compressed and
                meta['source_identity']==m['source_identity'] and meta['run_id']==r['episode_id'] and meta['reason']==name and
                meta['frame_id']=='map' and meta['status']==entry['status']=='VALID','FRAME')
        metrics = evaluate_snapshot(meta,grid,roi,points,transform)
        out['frames'][name] = dict(percent=metrics['indoor_map_coverage_percent'],
            unknown=metrics['roi_unknown_cells'],registration=assess(scene,report,grid,meta,transform))
    require(out['frames'],'NO_MAP')
    return out


if __name__=='__main__':
    print(json.dumps([coverage(Path(p)/'episode') for p in sys.argv[1:]],indent=2))
