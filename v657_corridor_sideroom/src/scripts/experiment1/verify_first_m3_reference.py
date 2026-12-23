#!/usr/bin/env python3
"""Read-only independent verification of one saved M^2 C3 batch."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'scripts/c2'), str(ROOT / 'scripts/c3')]
from c1_problem_reader import read_c1_problem, plain  # noqa: E402
from reference_data import (expected_edges, independent_path_cost, relation_identity,
                            validate_action_contract)  # noqa: E402


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(problem_dir: Path, run_dir: Path, expected_candidate_count: int | None = None) -> dict:
    problem = read_c1_problem(problem_dir)
    run = json.loads((run_dir / 'run_result.json').read_text())
    diagnostic = json.loads((run_dir / 'c3_full_m2_query_diagnostic.json').read_text())
    manifest = json.loads((run_dir / 'exported_attempts/batch_manifest.json').read_text())
    config = plain(problem.loaded['configuration']['values'])
    candidate_count = len(problem.loaded['candidates']['candidates'])
    if expected_candidate_count is not None and candidate_count != expected_candidate_count:
        raise ValueError('C1_CANDIDATE_COUNT_INVALID')
    expected = expected_edges(candidate_count)
    legal_relation_count = candidate_count * candidate_count
    if len(expected) != legal_relation_count or len(problem.loaded['relations']) != legal_relation_count:
        raise ValueError('C1_RELATIONS_INVALID')
    if run['status'] != 'PASS' or run['action_submission_count'] != legal_relation_count or run['cleanup']['status'] != 'PASS':
        raise ValueError('RUN_NOT_COMPLETE_OR_CLEAN')
    if (diagnostic['action_submission_count'] != legal_relation_count or
            diagnostic['legal_relation_count'] != legal_relation_count or
            diagnostic['not_queried_count'] != 0):
        raise ValueError('ACTION_COVERAGE_INVALID')
    if manifest['problem_id'] != problem.problem_id:
        raise ValueError('BATCH_PROBLEM_MISMATCH')
    context_id = run['reference_context_id']
    relations = plain(problem.loaded['relations'])
    if len(relations) != legal_relation_count or manifest['reference_context_id'] != context_id:
        raise ValueError('RELATION_OR_CONTEXT_COUNT_INVALID')
    cost = [[None] * (candidate_count + 1) for _ in range(candidate_count + 1)]
    state = [[None] * (candidate_count + 1) for _ in range(candidate_count + 1)]
    rows = []
    seen = set()
    for folder in sorted((run_dir / 'exported_attempts').iterdir()):
        if not folder.is_dir():
            continue
        request_file = folder / 'controlled_request.json'
        audit_file = folder / 'controlled_query_audit.json'
        proof_file = folder / 'execution_proof.json'
        request = json.loads(request_file.read_text())
        audit = json.loads(audit_file.read_text())
        proof = json.loads(proof_file.read_text())
        edge = request['source_node_id'], request['target_node_id']
        if edge not in expected or edge in seen:
            raise ValueError('DUPLICATE_OR_ILLEGAL_EDGE')
        seen.add(edge)
        index = request['relation_index']
        relation = relations[index]
        if ((relation['source_node_id'], relation['target_node_id']) != edge or
                request['relation_identity'] != relation_identity(relation) or
                request['query_id'] != index + 1 or
                request['start']['x'] != relation['requested_start_x'] or
                request['start']['y'] != relation['requested_start_y'] or
                request['goal']['x'] != relation['requested_goal_x'] or
                request['goal']['y'] != relation['requested_goal_y'] or
                request['planner_id'] != relation['planner_id'] or
                request['target_information_gain'] != relation['target_information_gain']):
            raise ValueError('C1_REQUEST_RELATION_MISMATCH')
        planned = manifest['ordered_relations'][index]
        if planned['relation_identity'] != request['relation_identity'] or planned['planned_sequence'] != index:
            raise ValueError('BATCH_PLAN_MISMATCH')
        for obj in (request, audit):
            if obj['problem_id'] != problem.problem_id or obj['reference_context_id'] != context_id:
                raise ValueError('C1_C2_BINDING_MISMATCH')
            if (obj['source_node_id'], obj['target_node_id']) != edge or obj['relation_identity'] != request['relation_identity']:
                raise ValueError('RELATION_BINDING_MISMATCH')
        if proof.get('request_sha256') != digest(request_file):
            raise ValueError('PROOF_REQUEST_HASH_MISMATCH')
        if proof.get('audit_sha256') != digest(audit_file) or proof.get('reference_context_id') != context_id:
            raise ValueError('PROOF_AUDIT_OR_CONTEXT_MISMATCH')
        action = audit['action']
        if audit['submission_count'] != 1 or action['submission'] != 'SUBMITTED' or action['action_terminal_confirmed'] is not True:
            raise ValueError('ACTION_TERMINAL_INVALID')
        status = action['effective_query_status']
        validate_action_contract(action, status)
        metrics = None
        if status == 'SUCCESS':
            if action['goal_accepted'] is not True or action['raw_action_terminal'] != 'SUCCEEDED':
                raise ValueError('SUCCESS_TERMINAL_INVALID')
            metrics = independent_path_cost(request, action, config)
            if not math.isclose(metrics['reference_cost'], action['reference_cost'], rel_tol=1e-8, abs_tol=1e-8):
                raise ValueError('COST_RECOMPUTATION_MISMATCH')
            if metrics['lower_cost'] > metrics['reference_cost'] + float(config['cost_epsilon']):
                raise ValueError('COST_LOWER_BOUND_INVALID')
            cost[edge[0]][edge[1]] = metrics['reference_cost']
        elif status == 'NO_VALID_PATH':
            if action['reference_cost'] is not None or action['path_point_count'] != 0:
                raise ValueError('NO_PATH_HAS_FINITE_COST')
        else:
            raise ValueError('UNQUALIFIED_ACTION_STATUS:' + status)
        state[edge[0]][edge[1]] = status
        rows.append({'relation_index': request['relation_index'], 'query_id': request['query_id'],
                     'edge': list(edge), 'status': status, 'action_terminal': action['raw_action_terminal'],
                     'relation_identity': request['relation_identity'],
                     'planner_error_code': action['planner_error_code'],
                     'query_duration_s': None,
                     'request_sha256': digest(request_file), 'audit_sha256': digest(audit_file),
                     'proof_sha256': digest(proof_file), 'path_point_count': action['path_point_count'],
                     'path_polyline_length_m': metrics['path_polyline_length_m'] if metrics else None,
                     'start_endpoint_deviation_m': metrics['start_endpoint_deviation_m'] if metrics else None,
                     'goal_endpoint_deviation_m': metrics['goal_endpoint_deviation_m'] if metrics else None,
                     'refined_length_m': metrics['refined_length_m'] if metrics else None,
                     'lower_length_m': metrics['lower_length_m'] if metrics else None,
                     'lower_bound_verified': metrics['lower_cost'] <= metrics['reference_cost'] + float(config['cost_epsilon']) if metrics else None,
                     'lower_cost': metrics['lower_cost'] if metrics else None,
                     'independent_reference_cost': metrics['reference_cost'] if metrics else None,
                     'reported_reference_cost': action['reference_cost']})
    if seen != expected or sorted(row['query_id'] for row in rows) != list(range(1, legal_relation_count + 1)):
        raise ValueError('RELATION_OR_QUERY_COVERAGE_INVALID')
    rows.sort(key=lambda item: item['relation_index'])
    payload = {'problem_id': problem.problem_id, 'context_id': context_id,
               'batch_id': manifest['batch_id'], 'cost_matrix': cost, 'status_matrix': state}
    matrix_id = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    problem.assert_source_unchanged()
    return {'schema': 'tag_ch2_experiment1_m2_reference_independent_v2', 'status': 'PASS',
            'problem_id': problem.problem_id, 'context_id': context_id, 'batch_id': manifest['batch_id'],
            'source_map_association': 'NOT_VERIFIED', 'relation_count': len(rows),
            'finite_cost_count': sum(row['status'] == 'SUCCESS' for row in rows),
            'no_valid_path_count': sum(row['status'] == 'NO_VALID_PATH' for row in rows),
            'candidate_count': candidate_count, 'legal_relation_count': legal_relation_count,
            'action_submission_count': legal_relation_count, 'reference_matrix_id': matrix_id,
            'cost_matrix': cost, 'status_matrix': state, 'relations': rows}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--problem', type=Path, required=True)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--candidate-count', type=int, default=None)
    args = parser.parse_args()
    result = verify(args.problem, args.run, args.candidate_count)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(result['status'], result['reference_matrix_id'])
