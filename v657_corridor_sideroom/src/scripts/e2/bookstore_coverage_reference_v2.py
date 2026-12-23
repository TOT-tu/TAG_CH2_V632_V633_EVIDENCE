#!/usr/bin/env python3
"""Freeze separate environment and robot-center Bookstore S1 reference masks."""
import argparse
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
from scipy import ndimage

from scripts.e2.bookstore_coverage_reference import RESOLUTION, RADIUS, generate


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def center_mask(interior, occupied, start_xy, origin, radius):
    pixels=int(np.ceil(radius/RESOLUTION))
    yy,xx=np.ogrid[-pixels:pixels+1,-pixels:pixels+1]
    kernel=((xx*RESOLUTION)**2+(yy*RESOLUTION)**2<=radius**2).astype(np.uint8)
    free=interior & (cv2.dilate(occupied.astype(np.uint8),kernel)==0)
    ix=int((start_xy[0]-origin[0])/RESOLUTION); iy=int((start_xy[1]-origin[1])/RESOLUTION)
    labels=ndimage.label(free,structure=ndimage.generate_binary_structure(2,1))[0]
    if labels[iy,ix]==0: raise ValueError('S1_NOT_CENTER_TRAVERSABLE')
    return labels==labels[iy,ix]


def create(world, starts, navigation, old_mask, start_name='S1'):
    center,occupied,interior,base=generate(world,starts,navigation,start_name)
    old=np.load(old_mask)['mask']
    if old.shape!=center.shape: raise ValueError('V1_MASK_SHAPE_MISMATCH')
    environment=interior & (occupied==0)
    if not np.all(center<=environment): raise ValueError('CENTER_OUTSIDE_ENVIRONMENT')
    # Predeclared +/-3 cm sensitivity; it is independent of any SLAM result.
    sensitive={str(round(delta,2)):int(center_mask(interior,occupied,base['start_world_xy_m'],
        base['origin_world_xy_m'],RADIUS+delta).sum()) for delta in (-.03,0,.03)}
    added=environment & ~old; removed=old & ~environment
    result={'schema':f'tag_ch2_bookstore_{start_name.lower()}_reference_v2','reference_admission':'BOOKSTORE_REFERENCE_REGION_LIMITED',
            'primary_definition':'STATIC_INTERIOR_FREE_AREA','secondary_definition':f'ROBOT_CENTER_TRAVERSABLE_{start_name}',
            'world_sha256':base['world_sha256'],'collision_resource_sha256':base['collision_resource_sha256'],
            'navigation_sha256':base['navigation_sha256'],'old_v1_mask_sha256':sha(old_mask),
            'start_name':start_name,'resolution_m':RESOLUTION,'origin_world_xy_m':base['origin_world_xy_m'],
            'width':base['width'],'height':base['height'],'start_world_pose':base['start_world_pose'],
            'environment_free_cells':int(environment.sum()),'environment_free_area_m2':int(environment.sum())*RESOLUTION**2,
            'center_traversable_cells':int(center.sum()),'center_traversable_area_m2':int(center.sum())*RESOLUTION**2,
            'added_vs_v1_cells':int(added.sum()),'removed_vs_v1_cells':int(removed.sum()),
            'added_vs_v1_area_m2':int(added.sum())*RESOLUTION**2,'removed_vs_v1_area_m2':int(removed.sum())*RESOLUTION**2,
            'center_safety_margin_sensitivity_cells':sensitive,
            'limitation':'Non-wall collision meshes use conservative 2D bounding envelopes; passable space under/inside complex objects may be excluded',
            'qualification_scope':'CALIBRATION_ONLY'}
    return environment,center,occupied,added,removed,result


def main():
    p=argparse.ArgumentParser()
    for key in ('world','starts','navigation','old-mask','output-prefix'):p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--start', choices=('S0','S1'), default='S1')
    a=p.parse_args(); env,center,occupied,added,removed,result=create(a.world,a.starts,a.navigation,a.old_mask,a.start)
    prefix=str(a.output_prefix)
    np.savez_compressed(prefix+'.npz',environment_free=env,center_traversable=center,
                        obstacle=occupied,added_vs_v1=added,removed_vs_v1=removed)
    image=np.zeros((*env.shape,3),np.uint8);image[env]=(110,190,110);image[center]=(90,230,90)
    image[occupied!=0]=(30,30,30);image[added]=(220,180,80);image[removed]=(80,80,220)
    cv2.imwrite(prefix+'.png',cv2.flip(image,0))
    result['mask_npz_sha256']=sha(prefix+'.npz');result['mask_png_sha256']=sha(prefix+'.png')
    Path(prefix+'.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='collision_resource_sha256'},sort_keys=True))


if __name__=='__main__':main()
