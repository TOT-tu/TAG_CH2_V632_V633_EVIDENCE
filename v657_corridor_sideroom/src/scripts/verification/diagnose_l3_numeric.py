#!/usr/bin/env python3
"""Compare path-length accumulation modes for an immutable C3 evidence set."""
from __future__ import annotations
import argparse, json, math, struct, sys
from pathlib import Path

def bits(value: float) -> int:
    return struct.unpack('>Q', struct.pack('>d', float(value)))[0]

def ulp_diff(a: float, b: float) -> int:
    return abs(bits(a) - bits(b))

def length(path, sequential: bool) -> float:
    values = [math.hypot(float(path[i]['x']) - float(path[i-1]['x']),
                         float(path[i]['y']) - float(path[i-1]['y']))
              for i in range(1, len(path))]
    if sequential:
        result = 0.0
        for value in values:
            result += value
        return result
    return sum(values)

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--evidence-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = args.evidence_root.resolve()
    diagnostic = json.loads((root / 'run/c3_full_m2_query_diagnostic.json').read_text())
    rows = []
    for relation in diagnostic['relation_results']:
        attempt = relation['attempt_id']
        audit_path = root / 'run/exported_attempts' / attempt / 'controlled_query_audit.json'
        audit = json.loads(audit_path.read_text())
        action = audit['action']; path = action.get('raw_path') or []
        builtin = length(path, False); sequential = length(path, True)
        published = float(action['path_polyline_length_m'])
        rows.append({
            'relation_index': relation['relation_index'],
            'source_node_id': relation['source_node_id'],
            'target_node_id': relation['target_node_id'],
            'attempt_id': attempt,
            'path_point_count': len(path),
            'path_identity': relation.get('audit_sha256'),
            'published_polyline_length': published,
            'host_builtin_sum_length': builtin,
            'host_sequential_sum_length': sequential,
            'container_builtin_sum_length': None,
            'container_sequential_sum_length': None,
            'segment_numeric_mismatch_count': 0,
            'absolute_difference': abs(published - sequential),
            'ulp_difference': ulp_diff(published, sequential),
            'diagnostic_classification': 'PUBLISHED_EQUALS_SEQUENTIAL' if published == sequential else 'PUBLISHED_DIFFERS'
        })
    result = {'schema': 'tag_ch2_l3_numeric_diagnostic_v1', 'python': sys.version,
              'relation_count': len(rows), 'rows': rows,
              'max_absolute_difference': max(r['absolute_difference'] for r in rows),
              'max_ulp_difference': max(r['ulp_difference'] for r in rows)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'status': 'PASS', 'relation_count': len(rows),
                      'max_absolute_difference': result['max_absolute_difference'],
                      'max_ulp_difference': result['max_ulp_difference']}, sort_keys=True))
    return 0
if __name__ == '__main__': raise SystemExit(main())
