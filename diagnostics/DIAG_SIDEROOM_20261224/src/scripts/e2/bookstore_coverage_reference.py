#!/usr/bin/env python3
"""Generate the fixed S1 world mask and evaluate registered occupancy maps."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import cv2
import numpy as np
from scipy import ndimage

from scripts.e2.verify_bookstore_spawn_clearance import collision_boxes

RESOLUTION = 0.05
RADIUS = math.hypot(.22, .19) + .01 + .04
WORLD_SHA = 'ff40af6491f64be438fbf6d40298d981ef7a5f5ffb7f4489aeee00d885121498'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def collision_resource_hashes(world):
    root = Path(world).parent
    models = ET.parse(world).getroot().find('world').findall('model')
    resources = set()
    for model in models:
        uri = model.findtext('include/uri')
        if not uri or not uri.startswith('model://'):
            raise ValueError('COLLISION_MODEL_URI_INVALID')
        sdf = root/'models'/uri[8:]/'model.sdf'
        resources.add(sdf)
        for mesh_uri in ET.parse(sdf).getroot().iterfind('.//collision/geometry/mesh/uri'):
            text = mesh_uri.text or ''
            if not text.startswith('model://'):
                raise ValueError('COLLISION_MESH_URI_INVALID')
            resources.add(root/'models'/text[8:])
    result = {}
    for path in sorted(resources):
        relative = path.resolve().relative_to(root.resolve())
        result[str(relative)] = sha(path)
    return result


def generate(world, starts, navigation, start_name='S1', roi_definition=None):
    if sha(world) != WORLD_SHA:
        raise ValueError('WORLD_SHA_MISMATCH')
    nav = Path(navigation).read_text()
    footprint = 'footprint: "[[0.22, 0.19], [0.22, -0.19], [-0.22, -0.19], [-0.22, 0.19]]"'
    if nav.count(footprint) != 2 or nav.count('footprint_padding: 0.01') != 2:
        raise ValueError('FOOTPRINT_SOURCE_MISMATCH')
    if start_name not in {'S0', 'S1', 'S2'}:
        raise ValueError('START_NAME_INVALID')
    roi_identity = None
    if roi_definition is not None:
        roi_identity = json.loads(Path(roi_definition).read_text())
        if (roi_identity.get('scene_id') != 'bookstore' or
                roi_identity.get('world_sha256') != WORLD_SHA):
            raise ValueError('ROI_SCENE_OR_WORLD_MISMATCH')
    start = json.loads(Path(starts).read_text())['starts'][start_name]
    sx, sy = start['world_x_m'], start['world_y_m']
    boxes = collision_boxes(Path(world))
    walls = [row for row in boxes if row[3] is not None]
    if len(walls) != 1:
        raise ValueError('WALL_MODEL_COUNT_INVALID')
    triangles = [t for t in walls[0][3] if max(v[2] for v in t) >= .08 and min(v[2] for v in t) <= .55]
    xmin = math.floor((min(v[0] for t in triangles for v in t)-1)/RESOLUTION)*RESOLUTION
    xmax = math.ceil((max(v[0] for t in triangles for v in t)+1)/RESOLUTION)*RESOLUTION
    ymin = math.floor((min(v[1] for t in triangles for v in t)-1)/RESOLUTION)*RESOLUTION
    ymax = math.ceil((max(v[1] for t in triangles for v in t)+1)/RESOLUTION)*RESOLUTION
    origin = (xmin, ymin)
    shape = (int(round((ymax-ymin)/RESOLUTION)), int(round((xmax-xmin)/RESOLUTION)))
    wall = np.zeros(shape, np.uint8)

    def raster(vertices, out):
        coords = np.rint([[(x-xmin)/RESOLUTION, (y-ymin)/RESOLUTION] for x,y in vertices]).astype(np.int32)
        cv2.fillConvexPoly(out, cv2.convexHull(coords), 1)

    for t in triangles:
        raster([(v[0],v[1]) for v in t], wall)
    # The SDF exterior is split among the wall, long ShopWindow and DoorB
    # collision models. The wall mesh by itself has deliberate gaps.
    boundary_models = {'ShopWindow_01_001', 'DoorB_01_001'}
    for name, pose, bounds, tri in boxes:
        if name not in boundary_models:
            continue
        if tri is not None or pose[2]+bounds[2][1] < .08 or pose[2]+bounds[2][0] > .55:
            raise ValueError('BOUNDARY_GEOMETRY_INVALID')
        c,s = math.cos(pose[5]), math.sin(pose[5])
        raster([(pose[0]+c*x-s*y,pose[1]+s*x+c*y) for x in bounds[0] for y in bounds[1]], wall)
    if sum(name in boundary_models for name,*_ in boxes) != len(boundary_models):
        raise ValueError('BOUNDARY_MODEL_MISSING')
    labels = ndimage.label(wall == 0, structure=ndimage.generate_binary_structure(2,1))[0]
    iy, ix = int((sy-ymin)/RESOLUTION), int((sx-xmin)/RESOLUTION)
    if not (0 <= iy < shape[0] and 0 <= ix < shape[1]) or labels[iy,ix] in (0, labels[0,0]):
        raise ValueError('WALL_INTERIOR_NOT_SEPARATED_FROM_EXTERIOR')
    interior = labels == labels[iy,ix]
    occupied = wall.copy()
    n_obstacles = 0
    for name, pose, bounds, tri in boxes:
        if tri is not None or pose[2]+bounds[2][1] < .08 or pose[2]+bounds[2][0] > .55:
            continue
        c,s = math.cos(pose[5]), math.sin(pose[5])
        raster([(pose[0]+c*x-s*y,pose[1]+s*x+c*y) for x in bounds[0] for y in bounds[1]], occupied)
        n_obstacles += 1
    yy,xx = np.ogrid[-7:8,-7:8]
    kernel = ((xx*RESOLUTION)**2+(yy*RESOLUTION)**2 <= RADIUS**2).astype(np.uint8)
    traversable = interior & (cv2.dilate(occupied,kernel)==0)
    if not traversable[iy,ix]:
        raise ValueError(f'{start_name}_BLOCKED_BY_FOOTPRINT')
    reachable, component_count = ndimage.label(traversable, structure=ndimage.generate_binary_structure(2,1))
    mask = reachable == reachable[iy,ix]
    count = int(mask.sum())
    if count < 1000:
        raise ValueError('REFERENCE_AREA_IMPLAUSIBLE')
    detail = dict(schema=f'tag_ch2_bookstore_{start_name.lower()}_reference_region_v1',
                  generator_version='bookstore_coverage_reference_v1', status='PASS_STATIC_GEOMETRY',
                  world_sha256=WORLD_SHA, navigation_sha256=sha(navigation), starts_sha256=sha(starts),
                  origin_world_xy_m=[xmin,ymin], resolution_m=RESOLUTION, width=shape[1], height=shape[0],
                  start_name=start_name, start_world_xy_m=[sx,sy],
                  start_world_pose=[sx,sy,start['world_z_m'],start['world_yaw_rad']],
                  footprint_m=[[.22,.19],[.22,-.19],[-.22,-.19],[-.22,.19]],
                  footprint_padding_m=.01, extra_safety_margin_m=.04, conservative_radius_m=RADIUS,
                  collision_object_count=len(boxes), wall_triangle_count=len(triangles),
                  nonwall_rasterized_count=n_obstacles, interior_cells=int(interior.sum()),
                  traversable_cells=int(traversable.sum()), traversable_component_count=int(component_count),
                  unreachable_traversable_cells=int(traversable.sum())-count,
                  reference_cells=count, reference_area_m2=count*RESOLUTION**2,
                  collision_resource_sha256=collision_resource_hashes(world),
                  live_deployed_collision_identity='NOT_VERIFIED',
                  reference_admission='REFERENCE_REGION_NOT_VERIFIED',
                  admission_reason='Conservative 2D collision envelopes may exclude passable space')
    if roi_identity is not None:
        detail['roi_definition_sha256'] = sha(roi_definition)
        detail['roi_resolution_m'] = roi_identity.get('resolution_m')
        detail['roi_reference_admission'] = roi_identity.get('reference_admission')
        detail['roi_qualification_limit'] = roi_identity.get('qualification_limit')
    return mask, occupied, interior, detail


def registration_gate(world_points, map_points, rotation, translation, regions):
    try:
        a,b = np.asarray(world_points,float), np.asarray(map_points,float)
        r,t = np.asarray(rotation,float), np.asarray(translation,float)
    except (TypeError, ValueError):
        return 'NOT_VERIFIED'
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        return 'NOT_VERIFIED'
    if a.shape != b.shape or a.ndim != 2 or a.shape[1] != 2 or len(a) < 4:
        return 'NOT_VERIFIED'
    if regions is None or len(regions) != len(a) or len(set(regions)) < 4 or np.linalg.matrix_rank(a-a.mean(axis=0)) < 2:
        return 'NOT_VERIFIED'
    if r.shape != (2,2) or t.shape != (2,) or not np.all(np.isfinite(r)) or not np.all(np.isfinite(t)):
        return 'NOT_VERIFIED'
    if abs(np.linalg.det(r)-1) > 1e-6 or np.max(np.abs(r.T@r-np.eye(2))) > 1e-6:
        return 'NOT_VERIFIED'
    residual = np.linalg.norm(a@r.T+t-b,axis=1)
    reverse = np.linalg.norm((b-t)@r-a,axis=1)
    return 'PASS' if np.percentile(residual,95) <= .10 and np.percentile(reverse,95) <= .10 and all(np.max(residual[np.asarray(regions)==k]) <= .10 for k in set(regions)) else 'NOT_VERIFIED'


def coverage(mask, origin, transform, grid, grid_origin, grid_resolution, registration_status,
             grid_yaw=0.0, reference_status='REFERENCE_REGION_NOT_VERIFIED'):
    if registration_status != 'PASS' or reference_status != 'PASS' or transform is None or grid is None:
        return {'status':'NOT_VERIFIED','coverage':None}
    if (not isinstance(mask,np.ndarray) or mask.ndim != 2 or not np.any(mask) or
        not isinstance(grid,np.ndarray) or grid.ndim != 2 or grid.size == 0 or
        not math.isfinite(grid_resolution) or grid_resolution <= 0 or not math.isfinite(grid_yaw)):
        return {'status':'NOT_VERIFIED','coverage':None}
    yy,xx = np.nonzero(mask)
    world = np.column_stack((origin[0]+(xx+.5)*RESOLUTION,origin[1]+(yy+.5)*RESOLUTION))
    r,t = transform
    mapped = world@np.asarray(r).T+np.asarray(t)
    c,s = math.cos(grid_yaw),math.sin(grid_yaw)
    dx,dy = mapped[:,0]-grid_origin[0],mapped[:,1]-grid_origin[1]
    gx = np.floor((c*dx+s*dy)/grid_resolution).astype(int)
    gy = np.floor((-s*dx+c*dy)/grid_resolution).astype(int)
    inside = (gx>=0)&(gy>=0)&(gx<grid.shape[1])&(gy<grid.shape[0])
    values = np.full(len(xx),-2,int)
    values[inside] = grid[gy[inside],gx[inside]]
    counts = {'known_free':int(((values>=0)&(values<50)).sum()),
              'known_occupied':int((values>=50).sum()),
              'unknown':int((values==-1).sum()),'outside_map':int((values==-2).sum())}
    total = sum(counts.values())
    if total != len(values):
        raise ValueError('OCCUPANCY_STATUS_PARTITION_INVALID')
    known = counts['known_free']+counts['known_occupied']
    return {'status':'PASS','coverage':known/len(values),'unknown_area_m2':(len(values)-known)*RESOLUTION**2,
            'counts':counts,'reference_cells':len(values),
            'reference_free_marked_occupied':counts['known_occupied'],
            'known_free_coverage':counts['known_free']/len(values),
            'status_partition_total':total}


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--world',type=Path,required=True); p.add_argument('--starts',type=Path,required=True)
    p.add_argument('--navigation',type=Path,required=True); p.add_argument('--output-prefix',type=Path,required=True)
    p.add_argument('--deployed-audit',type=Path)
    a=p.parse_args(); mask,occupied,interior,detail=generate(a.world,a.starts,a.navigation)
    if a.deployed_audit is not None:
        audited=json.loads(a.deployed_audit.read_text())
        if audited.get('world_sha256') != detail['world_sha256'] or audited.get('collision_resource_sha256') != detail['collision_resource_sha256']:
            raise ValueError('DEPLOYED_COLLISION_RESOURCE_MISMATCH')
        detail['live_deployed_collision_identity']='PASS_IMAGE_RESOURCE_SHA_MATCH'
        detail['deployed_audit_sha256']=sha(a.deployed_audit)
    prefix=str(a.output_prefix)
    np.savez_compressed(prefix+'.npz',mask=mask,occupied=occupied,interior=interior)
    image=np.zeros((*mask.shape,3),np.uint8); image[interior]=(80,80,80)
    image[occupied!=0]=(20,20,20); image[mask]=(90,200,80)
    cv2.imwrite(prefix+'.png',cv2.flip(image,0))
    detail['mask_npz_sha256']=sha(prefix+'.npz'); detail['mask_png_sha256']=sha(prefix+'.png')
    region_path = prefix.replace('_MASK_V1','_REGION_V1')+'.json'
    Path(region_path).write_text(json.dumps(detail,indent=2,sort_keys=True)+'\n')
    print(json.dumps(detail,sort_keys=True))


if __name__ == '__main__': main()
