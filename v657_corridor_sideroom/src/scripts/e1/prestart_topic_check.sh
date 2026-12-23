#!/usr/bin/env bash

# Bounded, structured checks for the two TAG_CH2 ROS topics used as a
# pre-parameter-gate sanity check. Any non-zero result is returned to the
# production runner after the command outcome has been saved.
run_prestart_topic_check() {
  local topic_name="$1"
  local check_label="$2"
  local timeout_s="${3:-10}"
  local start_ns end_ns rc=0 timed_out=false check_status
  local stdout_path="$OUTPUT_DIRECTORY/prestart_topic_${check_label}_stdout.txt"
  local stderr_path="$OUTPUT_DIRECTORY/prestart_topic_${check_label}_stderr.txt"
  local command_text="timeout ${timeout_s} ros2 topic info ${topic_name}"

  start_ns=$(monotonic_ns)
  timeout "$timeout_s" ros2 topic info "$topic_name" >"$stdout_path" 2>"$stderr_path" || rc=$?
  end_ns=$(monotonic_ns)
  if [[ "$rc" -eq 0 ]]; then
    timed_out=false
    check_status="PASS"
  elif [[ "$rc" -eq 124 ]]; then
    timed_out=true
    check_status="TIMEOUT"
  else
    timed_out=false
    check_status="COMMAND_FAILED"
  fi

  if ! python3 - "$OUTPUT_DIRECTORY/prestart_topic_checks.jsonl" \
      "$topic_name" "$command_text" "$start_ns" "$end_ns" "$rc" \
      "$timed_out" "$stdout_path" "$stderr_path" "$check_status" <<'PY'
import json
import os
import sys

(path, topic, command, start_ns, end_ns, rc, timed_out,
 stdout_path, stderr_path, status) = sys.argv[1:]
def size(value):
    try:
        return os.path.getsize(value)
    except OSError:
        return None
record = {
    "schema": "tag_ch2_prestart_topic_check_v1",
    "topic_name": topic,
    "command": command,
    "start_monotonic_ns": int(start_ns),
    "end_monotonic_ns": int(end_ns),
    "elapsed_ms": max(0.0, (int(end_ns) - int(start_ns)) / 1e6),
    "exit_code": int(rc),
    "timed_out": timed_out == "true",
    "stdout_path": stdout_path,
    "stderr_path": stderr_path,
    "stdout_bytes": size(stdout_path),
    "stderr_bytes": size(stderr_path),
    "check_status": status,
}
os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
with open(path, "a", encoding="utf-8") as stream:
    stream.write(json.dumps(record, sort_keys=True) + "\n")
PY
  then
    echo "PRESTART_TOPIC_AUDIT_WRITE_FAILED topic=$topic_name" >&2
    return 1
  fi

  if [[ "$rc" -ne 0 ]]; then
    echo "PRESTART_TOPIC_CHECK_FAILED topic=$topic_name status=$check_status exit_code=$rc timed_out=$timed_out" >&2
    return "$rc"
  fi
}

run_prestart_topic_checks() {
  local timeout_s="${TAG_CH2_TOPIC_CHECK_TIMEOUT_S:-10}"
  run_prestart_topic_check \
    /explore/tag_ch2/decision_request decision_request "$timeout_s" || return $?
  run_prestart_topic_check \
    /explore/tag_ch2/decision_result decision_result "$timeout_s" || return $?
}
