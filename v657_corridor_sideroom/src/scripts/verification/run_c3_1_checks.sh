#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 4 ]]; then
  echo "Usage: bash scripts/verification/run_c3_1_checks.sh PROBLEM CONTEXT EVIDENCE GOLDEN_BINARY" >&2
  exit 2
fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
python3 -m py_compile \
  "$ROOT/scripts/c3/reference_data.py" \
  "$ROOT/scripts/c3/build_reference_dataset.py" \
  "$ROOT/scripts/verification/validate_c3_reference.py" \
  "$ROOT/scripts/c3/tests/test_reference_data.py"
python3 "$ROOT/scripts/verification/validate_c3_reference.py" evidence \
  --problem "$1" --context "$2" --evidence "$3"
python3 "$ROOT/scripts/c3/tests/test_reference_data.py" \
  --problem "$1" --context "$2" --evidence "$3" --golden "$4"
echo '{"T7":"PASS","gate":"run_c3_1_checks.sh","status":"PASS"}'
