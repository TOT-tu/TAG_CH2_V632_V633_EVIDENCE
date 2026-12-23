#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -n "${PYTHONOPTIMIZE:-}" ]]; then
  echo "PYTHONOPTIMIZE must be unset so Python assertions remain enabled" >&2
  exit 2
fi

exec python3 "${SCRIPT_DIR}/verify_stage.py" "$@"
