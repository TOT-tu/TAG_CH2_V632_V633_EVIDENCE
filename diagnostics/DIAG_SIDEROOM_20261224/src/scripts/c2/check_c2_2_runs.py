#!/usr/bin/env python3
"""Validate C2-2 real-query audit files without replacing the ROS evidence."""
import argparse, json
from pathlib import Path

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('directory', type=Path); args = ap.parse_args()
    root = args.directory / 'run'; summary = json.loads((root/'run_result.json').read_text())
    assert summary['status'] == 'PASS' and summary['compute_path_submissions'] == 0
    expected = {(0, 1), (1, 2)}; seen = set(); successes = 0
    for item in summary['controlled_queries']:
        audit = json.loads((root / Path(item['audit']).relative_to('/evidence/run')).read_text())
        pair = (audit['source_node_id'], audit['target_node_id']); seen.add(pair)
        assert audit['status'] == 'PASS' and audit['submission_count'] == 1
        assert audit['baseline_before_submit']['equal'] is True
        assert audit['post_query_costmap']['changed_cell_count'] in (0, 1)
        assert len(audit['post_query_costmap']['changed_indices']) == audit['post_query_costmap']['changed_cell_count']
        assert audit['post_query_costmap']['mutation_classification'] in (
            'NO_CHANGE', 'EXPECTED_NAVFN_START_CLEAR')
        assert audit['restore']['first_equal_h0'] is True and audit['restore']['second_equal_h0'] is True
        assert audit['action']['source'] == 'CONTROLLED_REFERENCE'
        if audit['action']['status'] == 'SUCCESS':
            assert audit['action']['action_terminal_confirmed'] is True
            assert audit['action']['query_validity'] == 'L2_QUERY_VALID'
            assert audit['action']['path_frame_id'] == 'map'
            assert audit['action']['path_point_count'] >= 2
            assert len(audit['action']['raw_path']) == audit['action']['path_point_count']
            assert audit['action']['refined_length_m'] is not None
            successes += 1
    assert seen == expected and successes >= 1
    result = {'status': 'PASS', 'pairs': sorted([list(x) for x in seen]), 'successful_queries': successes,
             'evidence_type': 'REAL_ROS_VERIFIED'}
    (args.directory/'c2_2_validation.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result, sort_keys=True))
if __name__ == '__main__': main()
