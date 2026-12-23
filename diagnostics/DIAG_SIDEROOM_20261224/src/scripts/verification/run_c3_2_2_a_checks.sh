#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: bash scripts/verification/run_c3_2_2_a_checks.sh C1_PROBLEM C2_CONTEXT" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
python3 -m py_compile \
  "$ROOT/scripts/c3/batch_attempt_contract.py" \
  "$ROOT/scripts/c3/c3_controlled_request_adapter.py" \
  "$ROOT/scripts/c3/tests/test_batch_attempt_contract.py" \
  "$ROOT/scripts/c3/tests/test_c3_controlled_request_adapter.py"
python3 "$ROOT/scripts/c3/tests/test_batch_attempt_contract.py" --problem "$1" --context "$2"
python3 "$ROOT/scripts/c3/tests/test_c3_controlled_request_adapter.py" \
  --problem "$1" --context "$2"
