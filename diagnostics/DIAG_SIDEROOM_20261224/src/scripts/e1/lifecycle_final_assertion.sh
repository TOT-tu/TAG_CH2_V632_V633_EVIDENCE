#!/usr/bin/env bash
# Shared production final lifecycle assertion.  The runner and its offline
# integration test both source this file; persistent mode never uses the CLI
# text matcher.

run_final_lifecycle_assertion() {
  local mode="${1:-}"; shift || true
  case "$mode" in
    cli)
      local value
      for value in "$@"; do
        grep -Eq '^active([[:space:]]|\[)' <<<"$value" || return 1
      done
      return 0
      ;;
    persistent)
      local validation_output="${1:-}"
      [[ -s "$validation_output" ]] || return 1
      # The Python validator is the source of the semantic decision.  This
      # small adapter only exposes the already validated, real GetState fields
      # to the runner and never fabricates an active string.
      local rows
      rows=$(python3 - "$validation_output" <<'PY'
import json, sys
from pathlib import Path
try:
    data = json.loads(Path(sys.argv[1]).read_text())
    final = data["final_round"]
    if data.get("status") != "PASS" or data.get("state_source") != "PERSISTENT_GET_STATE":
        raise ValueError("validation result is not a persistent PASS")
    if final.get("phase") != "FINAL_CONFIRMATION" or final.get("passed") is not True:
        raise ValueError("final round is not confirmed")
    values = []
    for node in ("/planner_server", "/controller_server", "/bt_navigator"):
        response = final["responses"][node]
        values.append("GetState node=%s state_id=%s state_label=%s request_id=%s verification_round_id=%s" %
                      (node, response["state_id"], response.get("state_label", ""),
                       response["request_id"], final["verification_round_id"]))
    print("\t".join(values))
except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
    raise SystemExit(1)
PY
      ) || return 1
      IFS=$'\t' read -r planner_state controller_state navigator_state <<<"$rows" || return 1
      [[ -n "$planner_state" && -n "$controller_state" && -n "$navigator_state" ]] || return 1
      PLANNER_STATE_RAW="$planner_state"
      CONTROLLER_STATE_RAW="$controller_state"
      NAVIGATOR_STATE_RAW="$navigator_state"
      return 0
      ;;
    *)
      return 2
      ;;
  esac
}
