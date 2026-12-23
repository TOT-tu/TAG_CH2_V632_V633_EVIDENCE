#!/usr/bin/env python3
"""Deterministic closeout checks for the offline evaluator's actual CLI."""
from __future__ import annotations
import argparse, json, shutil, subprocess, tempfile
from pathlib import Path

def run(binary: Path, inp: Path, strategy: str, bq: int, bdp: int = 32):
    p = subprocess.run([str(binary), '--input', str(inp), '--strategy', strategy,
                        '--query-budget', str(bq), '--dp-budget', str(bdp),
                        '--phase1-alpha', '0.4', '--seed', '7'],
                       text=True, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip())
    return json.loads(p.stdout)

def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument('--evaluator', type=Path, required=True)
    ap.add_argument('--prepared-input', type=Path, required=True); ap.add_argument('--output', type=Path, required=True)
    a = ap.parse_args(); a.output.parent.mkdir(parents=True, exist_ok=True)
    inp = next(a.prepared_input.glob('*_A.input'))
    base = run(a.evaluator, inp, 'RANDOM', 2)
    zero = run(a.evaluator, inp, 'RANDOM', 0)
    low = run(a.evaluator, inp, 'RANDOM', 2, 0)
    if zero['queries_used'] != 0 or zero['query_trace']:
        raise RuntimeError('ZERO_QUERY_BUDGET_LEAK')
    if low['queries_used'] != 0 or low['query_trace']:
        raise RuntimeError('ZERO_DP_BUDGET_LEAK')
    if base['queries_used'] > 2 or base['queries_used'] != base['unique_queried_relations']:
        raise RuntimeError('QUERY_BUDGET_PARITY')
    for key in ('strategy_total_wall_time_ms','dp_compute_time_ms','oracle_replay_time_ms'):
        if float(base[key]) < 0: raise RuntimeError('NEGATIVE_TIMING:'+key)
    # Change an unqueried reference relation while preserving the legal input.
    # The non-zero-budget comparison is the important isolation check: the
    # altered value must not be visible until that edge is actually queried.
    queried = {(int(q['source_node_id']), int(q['target_node_id'])) for q in base['query_trace']}
    with tempfile.TemporaryDirectory() as td:
        altered = Path(td)/inp.name; text=inp.read_text(); lines=[]; changed=False
        for line in text.splitlines():
            if line.startswith('reference\t'):
                f=line.split('\t'); f[-1]=format(float(f[-1])+0.25,'.17g'); line='\t'.join(f); changed=True
                edge=(int(f[1]), int(f[2]))
                if edge in queried:
                    changed=False
                else:
                    break
            lines.append(line)
        if not changed:
            raise RuntimeError('NO_UNQUERIED_REFERENCE_RELATION')
        # Rebuild the complete file, altering only the selected unqueried row.
        lines=[]; altered_once=False
        for line in text.splitlines():
            if line.startswith('reference\t') and not altered_once:
                f=line.split('\t'); edge=(int(f[1]), int(f[2]))
                if edge not in queried:
                    f[-1]=format(float(f[-1])+0.25,'.17g'); line='\t'.join(f); altered_once=True
            lines.append(line)
        altered.write_text('\n'.join(lines)+'\n')
        changed_result=run(a.evaluator, altered, 'RANDOM', 2)
    if changed_result['query_trace'] != base['query_trace'] or changed_result['selected_sequence'] != base['selected_sequence']:
        raise RuntimeError('HIDDEN_REFERENCE_LEAK')
    result={'status':'PASS','checks':{'nonzero_budget_hidden_reference_isolated':True,
      'zero_query_budget':True,'zero_dp_budget':True,'query_budget_parity':True,
      'timing_fields_nonnegative':True,'changed_input_replayed':True},
      'representative':{'queries_used':base['queries_used'],'selected_first_target':base['selected_first_target'],
      'selected_sequence':base['selected_sequence'],'additional_dp_budget_units':base['additional_dp_budget_units'],
      'strategy_total_wall_time_ms':base['strategy_total_wall_time_ms'],'dp_compute_time_ms':base['dp_compute_time_ms'],
      'oracle_replay_time_ms':base['oracle_replay_time_ms']}}
    a.output.write_text(json.dumps(result, indent=2, sort_keys=True)+'\n'); print(json.dumps(result,sort_keys=True)); return 0
if __name__ == '__main__': raise SystemExit(main())
