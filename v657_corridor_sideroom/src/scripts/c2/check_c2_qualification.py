#!/usr/bin/env python3
"""Offline R1-R6 validator for the C2-3 qualification sample."""
import argparse, csv, json, math
from pathlib import Path

EXPECTED = {(0, 1), (0, 2), (1, 2), (2, 1)}

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('directory', type=Path); ap.add_argument('problem', type=Path)
    args = ap.parse_args(); root = args.directory / 'run'
    summary = json.loads((root/'run_result.json').read_text())
    manifest = json.loads((args.problem/'problem_manifest.json').read_text())
    assert manifest['problem_id'] == summary['problem_id']
    rows = list(csv.DictReader((args.problem/'directed_relations.csv').open()))
    relation_rows = {(int(r['source_node_id']), int(r['target_node_id'])): r for r in rows}
    assert set(relation_rows) == EXPECTED
    assert summary['status'] == 'PASS' and len(summary['controlled_queries']) == 4
    seen = set(); valid_costs = 0; no_path = 0; contexts = set()
    for item in summary['controlled_queries']:
        audit = json.loads((root / Path(item['audit']).relative_to('/evidence/run')).read_text())
        pair = (audit['source_node_id'], audit['target_node_id']); seen.add(pair)
        assert pair in EXPECTED and audit['status'] == 'PASS' and audit['submission_count'] == 1
        contexts.add(audit['reference_context_id'])
        assert audit['baseline_before_submit']['equal'] is True
        assert audit['restore']['first_equal_h0'] is True and audit['restore']['second_equal_h0'] is True
        assert audit['post_query_costmap']['mutation_classification'] in ('NO_CHANGE', 'EXPECTED_NAVFN_START_CLEAR')
        action = audit['action']
        if action['status'] == 'SUCCESS':
            assert action['query_validity'] == 'L2_QUERY_VALID'
            points = action['raw_path']
            length = sum(math.hypot(points[i]['x']-points[i-1]['x'], points[i]['y']-points[i-1]['y']) for i in range(1, len(points)))
            assert abs(length-action['path_polyline_length_m']) < 1e-6
            assert action['reference_cost'] is not None and action['refined_length_m'] is not None
            valid_costs += 1
        else:
            assert action['query_validity'] == 'L2_BASELINE_VERIFIED'; no_path += 1
    assert seen == EXPECTED and len(contexts) == 1
    result = {'status':'PASS','qualification':'C2_QUALIFICATION_SAMPLE','expected_relations':4,
              'attempted_relations':len(summary['controlled_queries']),'recorded_relations':len(seen),
              'l2_baseline_verified_relations':len(seen),'valid_reference_cost_relations':valid_costs,
              'no_valid_path_relations':no_path,'invalid_relations':0,'not_queried_relations':0,
              'r1_to_r6':'PASS','reference_context_ids':sorted(contexts)}
    (args.directory/'qualification_validation.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result, sort_keys=True))

if __name__ == '__main__': main()
