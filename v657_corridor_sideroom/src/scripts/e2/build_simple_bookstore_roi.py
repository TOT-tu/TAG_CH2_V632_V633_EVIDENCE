#!/usr/bin/env python3
"""Build the fixed, static Bookstore indoor ROI from the outer wall projection."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).parents[2]))
from scripts.e2.bookstore_coverage_reference import generate, sha


def build(world, starts, navigation, start_name='S0'):
    _, _, interior, detail = generate(world, starts, navigation, start_name)
    contours, _ = cv2.findContours(interior.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours) != 1:
        raise ValueError('STATIC_INDOOR_OUTER_CONTOUR_NOT_UNIQUE')
    contour = max(contours, key=cv2.contourArea)
    polygon_px = cv2.approxPolyDP(contour, 1.0, True).reshape(-1, 2)
    if len(polygon_px) < 4:
        raise ValueError('STATIC_INDOOR_POLYGON_TOO_SIMPLE')
    origin = np.asarray(detail['origin_world_xy_m'], dtype=float)
    resolution = float(detail['resolution_m'])
    polygon_world = (origin + polygon_px * resolution).tolist()
    roi = np.zeros(interior.shape, dtype=np.uint8)
    cv2.fillPoly(roi, [polygon_px.astype(np.int32)], 1)
    if not np.any(roi) or int(roi.sum()) < 1000:
        raise ValueError('STATIC_INDOOR_ROI_IMPLAUSIBLE')
    boundary = roi.astype(bool) & ~ndimage.binary_erosion(roi.astype(bool), border_value=0)
    result = {
        'schema': 'tag_ch2_bookstore_simple_indoor_roi_v1',
        'scene': 'bookstore',
        'world_sha256': detail['world_sha256'],
        'starts_sha256': detail['starts_sha256'],
        'navigation_sha256': detail['navigation_sha256'],
        'start_name_used_for_static_generation': start_name,
        'reference_frame': 'bookstore_world_xy',
        'polygon_vertices_world_xy_m': polygon_world,
        'polygon_vertex_count': len(polygon_world),
        'reference_raster_origin_world_xy_m': detail['origin_world_xy_m'],
        'reference_raster_resolution_m': resolution,
        'reference_raster_width': detail['width'],
        'reference_raster_height': detail['height'],
        'reference_cells': int(roi.sum()),
        'reference_area_m2': float(roi.sum() * resolution ** 2),
        'boundary_uncertainty_cells': int(boundary.sum()),
        'boundary_uncertainty_area_m2': float(boundary.sum() * resolution ** 2),
        'generation_basis': 'Frozen SDF outer wall and fixed ShopWindow/DoorB boundary projection; no algorithm output used',
        'includes_internal_obstacles': True,
        'outside_world_excluded': True,
        'boundary_uncertainty_rule': 'One raster cell along the fixed polygon boundary is reported separately; it is not removed from the denominator',
        'qualification_status': 'SIMPLE_ROI_STATIC_SOURCE_READY',
        'historical_regions_preserved': {'v2_static_interior_area_m2': 148.05250000000004,
                                         'v2_robot_center_area_m2': 98.80500000000002},
    }
    return roi.astype(bool), result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--world', type=Path, required=True)
    parser.add_argument('--starts', type=Path, required=True)
    parser.add_argument('--navigation', type=Path, required=True)
    parser.add_argument('--output-json', type=Path, required=True)
    parser.add_argument('--output-png', type=Path, required=True)
    args = parser.parse_args()
    roi, result = build(args.world, args.starts, args.navigation)
    image = np.zeros((*roi.shape, 3), dtype=np.uint8)
    image[roi] = (90, 210, 90)
    cv2.imwrite(str(args.output_png), cv2.flip(image, 0))
    result['generator_script_sha256'] = sha(Path(__file__))
    result['roi_png_sha256'] = sha(args.output_png)
    result['roi_definition_sha256'] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
