"""Read archived end frames only. Never fit the transform to the observed map."""
import json
from pathlib import Path
from scripts.e2.formal_landmarks import assess
from scripts.e2.scene_start_audit import calibrate
from scripts.e2.tag_ch2_simple_map_coverage_evaluator import load_snapshot, start_transform


def read(path):
    return json.loads(path.read_bytes())


def sample(e):
    root = e/'metrics/full_map_artifacts'
    manifest = read(root/'artifact_manifest.json')
    scene = read(e/'episode_request.json')['scene_id']
    _, xy, detail = start_transform(read(e/'gazebo_initial_entity_pose.json'), read(root/manifest['tf_file']))
    entry, = [x for x in manifest['files'] if x['name']=='exploration_end']
    meta, grid, raw, compressed = load_snapshot(root, entry)
    if raw != meta['data_sha256'] or compressed != meta['compressed_sha256']:
        raise ValueError('digest')
    return assess(scene, calibrate(scene)[0], grid, meta, (detail['world_to_map_yaw_rad'], *xy))


if __name__ == '__main__':
    for f in sorted(Path.home().glob('TAG_CH2_V633*/runs/*/episode/metrics/full_map_artifacts/exploration_end.json')):
        e = f.parents[2]
        try:
            result = sample(e)
        except (KeyError, ValueError, OSError) as exc:
            result = dict(excluded=str(exc))
        print(json.dumps(dict(run=e.parent.name, **result)))


def grade(result, limit=.20):
    """Supplementary analysis only. Keep the original windows and qualification."""
    from itertools import combinations
    import math
    rows = result['windows']
    if len(rows) != 12 or {w['index'] for w in rows} != set(range(12)):
        raise ValueError('incomplete windows')
    points = []
    for w in rows:
        if min(w['observed'], w['reference']) < 5:
            continue
        if all(0 <= w[k] <= limit for k in ('world_to_map_p95_m','map_to_world_p95_m')):
            points.append(w['center_m'])
    area = max((abs((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]))/2
                for a,b,c in combinations(points,3)), default=0.)
    median = result['median_occupied_to_wall_m']
    if not math.isfinite(median) or median < 0:
        raise ValueError('no usable map residual')
    ok = len(points)>=4 and area>=4 and median<=.15
    return dict(limit=limit, accepted=len(points), area=area, median=median,
                status='PASS' if ok else 'NOT_VERIFIED')
