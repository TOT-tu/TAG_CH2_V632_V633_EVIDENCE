#!/usr/bin/env python3
"""Cross-check real zero-Action normal/exception runs and the produced L1 context."""
import argparse
import json
from pathlib import Path

from c1_problem_reader import read_c1_problem, c1
from reference_context import validate_context


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--normal',type=Path,required=True)
    parser.add_argument('--exception',type=Path,required=True)
    parser.add_argument('--problem',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    problem=read_c1_problem(args.problem)
    normal=c1.strict_json(args.normal/'run/run_result.json')
    exceptional=c1.strict_json(args.exception/'run/run_result.json')
    for run in (normal,exceptional):
        c1.require(run['status']=='PASS' and run['evidence_type']=='REAL_ROS_VERIFIED','real run failed')
        c1.require(run['problem_id']==problem.problem_id,'wrong problem')
        c1.require(run['compute_path_submissions']==run['navigate_submissions']==run['clear_service_calls']==0,'unexpected operation')
        cleanup=run['cleanup']
        c1.require(cleanup['status']=='PASS' and not cleanup['lifecycle_errors'] and
                   cleanup['map_publishers']==cleanup['tf_publishers']==0 and
                   all(not d['remaining'] and d['returncode'] is not None for d in cleanup['processes']) and
                   not any(cleanup['service_server_counts'].values()),'cleanup incomplete')
    c1.require(exceptional['duplicate_source_rejected'] and
               exceptional['expected_exception']=='DUPLICATE_MAP_SOURCE','expected exception missing')
    duplicate=c1.strict_json(args.exception/'run/duplicate_source_graph.json')
    c1.require(len(duplicate['map_publishers'])==2,'duplicate publisher not actually created')
    c1.require(not (args.exception/'run/contexts').exists(),'exception published L1')
    context=args.normal/'run/contexts'/('reference_context_'+normal['reference_context_id'])
    validated=validate_context(context,problem.directory)
    c1.require(validated['reference_context_id']==normal['reference_context_id'],'context mismatch')
    # Bind runtime source fingerprints to the actual current implementation.
    runtime=c1.strict_json(context/'planner_runtime_configuration.json')
    root=Path(__file__).resolve().parents[2]
    for name,digest in runtime['implementation']['controller_files'].items():
        c1.require(c1.sha((root/name).read_bytes())==digest,'runtime source changed: '+name)
    problem.assert_source_unchanged()
    result=dict(status='PASS',cases={'E4_REAL_DUPLICATE':'PASS','E6':'PASS','E7':'PASS'},
                evidence_type='REAL_ROS_VERIFIED',problem_id=problem.problem_id,
                context_id=normal['reference_context_id'],h0=c1.strict_json(context/'controlled_costmap_identity.json')['content_id'],
                compute_path_submissions=0,navigate_submissions=0,clear_service_calls=0,
                highest_level='CONTROLLED_PLANNER_INITIALIZED')
    args.output.write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))


if __name__=='__main__': main()
