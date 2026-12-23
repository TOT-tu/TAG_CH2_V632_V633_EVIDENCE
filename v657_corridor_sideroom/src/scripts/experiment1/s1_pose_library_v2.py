"""Derive runtime qualifications and conservative four-neighbour connectivity."""
from collections import deque
import argparse
import copy
import json
import math
from pathlib import Path
from multi_start_library import collision_boxes, clearance, ROBOT_RADIUS_M
from s1_data_admission_v2 import write


def build(source, output):
    library=json.loads(source.read_text()); library['schema']='tag_ch2_experiment_start_poses_v2'
    for scene,start in [('bookstore','BOOKSTORE_S1'),('corridor','CORRIDOR_S1')]:
        row=next(r for r in library['scenes'][scene]['candidates'] if r['start_id']==start)
        row['runtime_readiness_status']='PASS'
        row['explorer_dispatch_status']='PASS' if scene=='corridor' else 'NOT_RUN'
        row['full_exploration_status']='INCOMPLETE' if scene=='corridor' else 'NOT_RUN'
        row['validation_evidence']={'historical_run_id':93007 if scene=='corridor' else 93006,
            'root':'/home/robot/TAG_CH2_MULTI_START_AND_FULL_CAPTURE_RECOVERY_20261213'}
        if scene=='corridor':
            row.update(frontier_exhaustion='OBSERVED',return_to_start='NOT_COMPLETED')
        row['historical_validation_v1']=copy.deepcopy(row['validation_evidence'])
    scene=library['scenes']['bookstore']; boxes=collision_boxes(Path(scene['world']))
    step=.2; lower=-9.; upper=9.; n=round((upper-lower)/step)+1
    free=set()
    # A cell is free only if its entire square clears inflated collision geometry.
    for i in range(n):
        for j in range(n):
            x,y=lower+i*step,lower+j*step
            if clearance(x,y,boxes)[0][0] >= ROBOT_RADIUS_M+step/math.sqrt(2): free.add((i,j))
    components={}; count=0
    for cell in sorted(free):
        if cell in components: continue
        count+=1; q=deque([cell]);components[cell]=count
        while q:
            i,j=q.popleft()
            for neighbour in ((i-1,j),(i+1,j),(i,j-1),(i,j+1)):
                if neighbour in free and neighbour not in components:
                    components[neighbour]=count;q.append(neighbour)
    primary_pose = next((p for p in scene['candidates'] if p.get('start_id') == 'BOOKSTORE_S0'), scene['candidates'][0])
    primary_cell = (round((primary_pose['x']-lower)/step), round((primary_pose['y']-lower)/step))
    primary_component = components.get(primary_cell)
    rows=[]
    for p in scene['candidates']:
        cell=(round((p['x']-lower)/step),round((p['y']-lower)/step))
        component=components.get(cell)
        p['free_space_component_id']=component
        # Verify the continuous short connector from actual pose to grid centre.
        connected=component is not None and all(clearance(p['x']+(lower+cell[0]*step-p['x'])*k/10,
                           p['y']+(lower+cell[1]*step-p['y'])*k/10,boxes)[0][0]>=ROBOT_RADIUS_M for k in range(11))
        p['local_free_space_status']='PASS' if connected else 'LOCAL_FREE_SPACE_NOT_VERIFIED'
        p['local_component_id']=component
        p['primary_component_id']=primary_component
        p['same_primary_component']=(component is not None and primary_component is not None and component == primary_component)
        p['primary_component_status']=(
            'CONSERVATIVE_GRID_SAME_PRIMARY_COMPONENT' if p['same_primary_component'] else
            'CONSERVATIVE_GRID_DIFFERENT_COMPONENT_UNRESOLVED' if component is not None and primary_component is not None else
            'NOT_VERIFIED')
        p['connectivity_evidence']={
            'local_free_space_valid': connected,
            'primary_component_id': primary_component,
            'same_primary_component': p['same_primary_component'],
            'false_negative_caveat': 'CONSERVATIVE_GRID_FALSE_NEGATIVE_POSSIBLE',
        }
        rows.append(dict(start_id=p['start_id'], local_component_id=component,
                         primary_component_id=primary_component,
                         same_primary_component=p['same_primary_component'],
                         local_free_space_status=p['local_free_space_status'],
                         primary_component_status=p['primary_component_status']))
    write(output/'TAG_CH2_EXPERIMENT_START_POSES_V2.json',library)
    write(output/'TAG_CH2_BOOKSTORE_CONNECTIVITY_V2.json',dict(method='conservative_cell_inflation_four_neighbour_BFS',
        grid_step_m=step,world_sha256=scene['world_sha256'],safe_radius_m=ROBOT_RADIUS_M,
        cell_half_diagonal_inflation=step/math.sqrt(2),bounds=[lower,upper],component_count=count,
        free_cell_count=len(free),checks=rows,unproven_not_equivalent_to_unreachable=True))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();build(a.source,a.output)
