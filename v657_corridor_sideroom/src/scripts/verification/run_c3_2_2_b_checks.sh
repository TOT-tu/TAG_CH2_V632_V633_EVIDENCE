#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: bash scripts/verification/run_c3_2_2_b_checks.sh C1_PROBLEM C2_CONTEXT" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
python3 -m py_compile \
  "$ROOT/scripts/c3/batch_attempt_contract.py" \
  "$ROOT/scripts/c3/c3_controlled_request_adapter.py" \
  "$ROOT/scripts/c3/c3_batch_coordinator.py" \
  "$ROOT/scripts/c3/tests/test_batch_attempt_contract.py" \
  "$ROOT/scripts/c3/tests/test_c3_controlled_request_adapter.py" \
  "$ROOT/scripts/c3/tests/test_c3_batch_coordinator.py"
python3 "$ROOT/scripts/c3/tests/test_c3_batch_coordinator.py" \
  --problem "$1" --context "$2"
bash "$ROOT/scripts/verification/run_c3_2_1_checks.sh" "$1" "$2"
bash "$ROOT/scripts/verification/run_c3_2_2_a_checks.sh" "$1" "$2"
