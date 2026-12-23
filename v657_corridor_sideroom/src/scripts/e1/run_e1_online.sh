#!/usr/bin/env bash
set -eo pipefail

# E1 launcher. Benchmark/Gazebo/Nav2 are intentionally external: this script
# owns only the TAG_CH2 online node and the single Explorer instance.
SOURCE_REVISION=""
OUTPUT_DIRECTORY=""
DURATION_S=600
PARAMS_FILE=""
START_BENCHMARK=false
SCENE=bookstore
READINESS_ONLY=false
EXECUTION_MODE_COUNT=0
REAL_EXECUTION_AUTHORIZED=false
PREFLIGHT_ONLY=false
CALIBRATION_ONLY=false
START_NAME="S0"
START_ALIAS=""
REPETITION=1
SEED=""
PLAN_KEY=""
IDENTITY_MANIFEST=""
SCENE_SHA="NOT_VERIFIED"
FORMAL_SLOT=
ENGINEERING_PILOT=false
REQUIRE_FULL_MAP_TF_COLLECTOR=false
ENABLE_LIFECYCLE_PROBE=false
ENABLE_NAV_STALL_OBSERVER=false
NAV_STALL_OBSERVER_CONFIG=""
ENABLE_RAW_COSTMAP_PAIR_OBSERVABILITY=false
LIGHTWEIGHT_RAW_COST_CURRENCY_ENABLED=false
OURS_ENDGAME_POLICY_MODE=off
LIFECYCLE_GATE_MODE="persistent"
SKIP_TAG_CH2=false
MAX_DECISIONS=15
MAX_PLANNER_SUBMISSIONS=""
MAX_NAVIGATE_SUBMISSIONS=10
RUN_MODE="E1_VALIDATION_MODE"
ALGORITHM_ID=""
QUERY_BUDGET_OVERRIDE=""
PLANNING_HORIZON_OVERRIDE=""
MAX_CANDIDATES_OVERRIDE=""
EPISODE_QUERY_BUDGET_OVERRIDE=""
DP_BUDGET_OVERRIDE=""
PHASE1_ALPHA_OVERRIDE=""
CANDIDATE_GAIN_EXPONENT="0.0"
DEPLOYMENT_MANIFEST=""
START_REQUEST_STATE="NOT_SENT"
CONTROL_SESSION_PID=""
CONTROL_SOCKET=""
CONTROL_STOP_RESULT="NOT_RUN"
READINESS_CLEANUP_STATUS="NOT_RUN"
METRICS_PID=""
OBSERVER_PID=""
OBSERVER_IDENTITY=""
PERSISTENT_PROBE_PID=""
PERSISTENT_PROBE_IDENTITY=""
RUN_ID=""
RUNNER_STAGE="INITIALIZING"
RUNNER_CLEANUP_ENTERED=false
RUNNER_CLEANUP_TRIGGER="NONE"
MONITOR_TERMINATION_REASON="NOT_RUN"
RUNNER_DIAGNOSTICS="${OUTPUT_DIRECTORY:-.}/runner_exit_diagnostics.jsonl"
LIFECYCLE_QUERIES="${OUTPUT_DIRECTORY:-.}/nav2_lifecycle_queries.jsonl"
BENCHMARK_STARTED_MONOTONIC=""
BENCHMARK_STARTED_WALL=""
FIRST_ALL_ACTIVE_MONOTONIC=""
FIRST_ALL_ACTIVE_WALL=""
LIFECYCLE_DEADLINE_EPOCH=""
PLANNER_STATE_RAW=""
CONTROLLER_STATE_RAW=""
NAVIGATOR_STATE_RAW=""
LIFECYCLE_GATE_RESULT="NOT_RUN"
LIFECYCLE_STATE_SOURCE="NOT_RUN"
PRESTART_PARAMETER_GATE_STATUS="NOT_RUN"
monotonic_ns() { python3 -c 'import time; print(time.monotonic_ns())'; }
source "$(dirname "$0")/lifecycle_final_assertion.sh"
source "$(dirname "$0")/prestart_topic_check.sh"
record_runner_event() {
  local category="$1" rc="${2:-0}" benchmark_pid="${BENCHMARK_PID:-}" benchmark_pgid="${BENCHMARK_PGID:-}"
  local benchmark_pid_alive=false benchmark_pgid_alive=false
  [[ -n "$benchmark_pid" ]] && kill -0 "$benchmark_pid" 2>/dev/null && benchmark_pid_alive=true
  if [[ -n "$benchmark_pgid" && -f "${OUTPUT_DIRECTORY:-.}/benchmark_process_identity.json" ]]; then
    pgrep -g "$benchmark_pgid" >/dev/null 2>&1 && benchmark_pgid_alive=true
  fi
  python3 - "$RUNNER_DIAGNOSTICS" "$RUN_ID" "$RUNNER_STAGE" "$category" "$rc" \
    "$benchmark_pid" "$benchmark_pgid" "$benchmark_pid_alive" "$benchmark_pgid_alive" \
    "${PLANNER_STATE_RAW:-}" "${CONTROLLER_STATE_RAW:-}" "${NAVIGATOR_STATE_RAW:-}" \
    "${LIFECYCLE_GATE_MODE:-cli}" "${LIFECYCLE_STATE_SOURCE:-CLI}" "${LIFECYCLE_GATE_RESULT:-NOT_RUN}" \
    "$RUNNER_CLEANUP_ENTERED" "$RUNNER_CLEANUP_TRIGGER" <<'PY' 2>/dev/null || true
import json, os, sys, time
p, run_id, stage, category, rc, pid, pgid, pid_alive, pgid_alive, planner, controller, navigator, gate_mode, state_source, gate_result, entered, trigger = sys.argv[1:]
record = dict(run_id=run_id, stage=stage, monotonic_timestamp=time.monotonic(), wall_timestamp_utc=time.time(), command_category=category,
              exit_code=int(rc), benchmark_pid=int(pid) if pid.isdigit() else None,
              benchmark_pgid=int(pgid) if pgid.isdigit() else None, benchmark_alive=(pid_alive == 'true' or pgid_alive == 'true'),
              benchmark_pid_alive=(pid_alive == 'true'), benchmark_pgid_alive=(pgid_alive == 'true'),
              planner_lifecycle_raw=planner, controller_lifecycle_raw=controller,
              navigator_lifecycle_raw=navigator, lifecycle_gate_mode=gate_mode,
              lifecycle_state_source=state_source, lifecycle_gate_result=gate_result,
              cleanup_entered=(entered == 'true'), cleanup_trigger=trigger)
fd=os.open(p, os.O_WRONLY|os.O_CREAT|os.O_APPEND, 0o600)
with os.fdopen(fd,'a') as f: f.write(json.dumps(record, sort_keys=True)+'\n')
PY
}

# Run one of the pre-existing lifecycle queries and retain bounded, structured
# evidence.  This helper deliberately does not change the readiness regex or
# deadline policy; diagnostic failures are non-fatal to the runner.
record_lifecycle_query() {
  local phase="$1" iteration="$2" node="$3" timeout_s="$4" start_ns="$5" end_ns="$6" start_wall="$7" end_wall="$8"
  local rc="$9" timed_out="${10}" active="${11}" classification="${12}" stdout_file="${13}" stderr_file="${14}"
  python3 - "$LIFECYCLE_QUERIES" "$RUN_ID" "$phase" "$iteration" "$node" "$timeout_s" \
    "$start_ns" "$end_ns" "$start_wall" "$end_wall" "$rc" "$timed_out" "$active" "$classification" "$stdout_file" "$stderr_file" \
    "${BENCHMARK_STARTED_MONOTONIC:-}" "${LIFECYCLE_DEADLINE_EPOCH:-}" <<'PY' 2>/dev/null || true
import json, os, sys, time
(path, run_id, phase, iteration, node, timeout_s, start_ns, end_ns, start_wall, end_wall, rc,
 timed_out, active, classification, stdout_path, stderr_path, benchmark_start, deadline_epoch) = sys.argv[1:]
def bounded(path):
    try:
        with open(path, errors="replace") as f:
            return f.read(4096)
    except OSError:
        return ""
def elapsed(ns):
    try: return max(0.0, (int(ns) - int(benchmark_start)) / 1e9)
    except (TypeError, ValueError): return None
record = {
    "run_id": run_id, "phase": phase, "iteration": int(iteration), "node": node,
    "wall_timestamp_utc": time.time(), "monotonic_timestamp": time.monotonic(),
    "query_start_monotonic_ns": int(start_ns), "query_end_monotonic_ns": int(end_ns),
    "query_start_wall_epoch_s": float(start_wall), "query_end_wall_epoch_s": float(end_wall),
    "elapsed_since_benchmark_start_s": elapsed(end_ns),
    "remaining_deadline_s": (max(0.0, float(deadline_epoch) - time.time()) if deadline_epoch else None),
    "timeout_s": float(timeout_s), "exit_code": int(rc),
    "duration_ms": max(0.0, (int(end_ns)-int(start_ns))/1e6),
    "timed_out": timed_out == "true", "active": active == "true",
    "classification": classification, "raw_stdout": bounded(stdout_path),
    "raw_stderr": bounded(stderr_path),
}
os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
with open(path, "a", encoding="utf-8") as f:
    f.write(json.dumps(record, sort_keys=True) + "\n")
PY
}

run_lifecycle_query() {
  local node="$1" timeout_s="$2" phase="$3" iteration="$4" label="$5"
  local start_ns end_ns rc=0 timed_out=false active=false classification raw_stdout raw_stderr
  local stdout_file stderr_file
  stdout_file=$(mktemp "${OUTPUT_DIRECTORY:-.}/.lifecycle_${label}_XXXXXX")
  stderr_file=$(mktemp "${OUTPUT_DIRECTORY:-.}/.lifecycle_${label}_XXXXXX")
  start_wall=$(date +%s.%N)
  start_ns=$(monotonic_ns)
  timeout "$timeout_s" ros2 lifecycle get "$node" >"$stdout_file" 2>"$stderr_file" || rc=$?
  end_ns=$(monotonic_ns)
  end_wall=$(date +%s.%N)
  raw_stdout=$(head -c 4096 "$stdout_file" 2>/dev/null || true)
  raw_stderr=$(head -c 4096 "$stderr_file" 2>/dev/null || true)
  if [[ "$rc" -eq 124 ]]; then
    timed_out=true; classification="QUERY_TIMEOUT"
  elif [[ "$rc" -ne 0 ]]; then
    classification="QUERY_NONZERO_EXIT"
  elif [[ -z "$raw_stdout" ]]; then
    classification="EMPTY_RESPONSE"
  elif grep -Eq '^active([[:space:]]|\[)' <<<"$raw_stdout"; then
    active=true; classification="ACTIVE_CONFIRMED"
  elif grep -Eq '^(inactive|unconfigured|configuring|activating|deactivating|shuttingdown|finalized)([[:space:]]|\[|$)' <<<"$raw_stdout"; then
    classification="STATE_NOT_ACTIVE"
  else
    classification="MALFORMED_RESPONSE"
  fi
  record_lifecycle_query "$phase" "$iteration" "$node" "$timeout_s" "$start_ns" "$end_ns" "$start_wall" "$end_wall" \
    "$rc" "$timed_out" "$active" "$classification" "$stdout_file" "$stderr_file"
  printf -v "${label}_state" '%s' "$raw_stdout"
  printf -v "${label}_class" '%s' "$classification"
  rm -f "$stdout_file" "$stderr_file"
}
while [[ $# -gt 0 ]]; do
  case "$1" in
    --source-revision) SOURCE_REVISION="$2"; shift 2 ;;
    --output) OUTPUT_DIRECTORY="$2"; shift 2 ;;
    --duration-s) DURATION_S="$2"; shift 2 ;;
    --params-file) PARAMS_FILE="$2"; shift 2 ;;
    --bookstore) START_BENCHMARK=true; SCENE=bookstore; shift ;;
    --scene) SCENE="$2"; START_BENCHMARK=true; shift 2 ;;
    --real-execution-authorized) EXECUTION_MODE_COUNT=$((EXECUTION_MODE_COUNT + 1)); REAL_EXECUTION_AUTHORIZED=true; shift ;;
    --preflight) EXECUTION_MODE_COUNT=$((EXECUTION_MODE_COUNT + 1)); PREFLIGHT_ONLY=true; shift ;;
    --readiness-only) EXECUTION_MODE_COUNT=$((EXECUTION_MODE_COUNT + 1)); READINESS_ONLY=true; shift ;;
    --calibration-only) CALIBRATION_ONLY=true; shift ;;
    --start-name) START_NAME="$2"; shift 2 ;;
    --start-alias) START_ALIAS="$2"; shift 2 ;;
    --repetition) REPETITION="$2"; shift 2 ;;
    --seed) SEED="$2"; shift 2 ;;
    --plan-key) PLAN_KEY="$2"; shift 2 ;;
    --identity-manifest) IDENTITY_MANIFEST="$2"; shift 2 ;;
    --scene-sha) SCENE_SHA="$2"; shift 2 ;;
    --formal-slot) FORMAL_SLOT="$2"; shift 2 ;;
    --engineering-pilot) ENGINEERING_PILOT=true; shift ;;
    --require-full-map-tf-collector) REQUIRE_FULL_MAP_TF_COLLECTOR=true; shift ;;
    --enable-lifecycle-probe) ENABLE_LIFECYCLE_PROBE=true; shift ;;
    --enable-nav-stall-observer) ENABLE_NAV_STALL_OBSERVER=true; shift ;;
    --nav-stall-observer-config) NAV_STALL_OBSERVER_CONFIG="$2"; shift 2 ;;
    --enable-raw-costmap-pair-observability) ENABLE_RAW_COSTMAP_PAIR_OBSERVABILITY=true; shift ;;
    --ours-endgame-policy-mode) OURS_ENDGAME_POLICY_MODE=$2; shift 2 ;;
    --enable-lightweight-raw-cost-currency) LIGHTWEIGHT_RAW_COST_CURRENCY_ENABLED=true; shift ;;
    --lifecycle-gate-mode) LIFECYCLE_GATE_MODE="$2"; shift 2 ;;
    --skip-tag-ch2) SKIP_TAG_CH2=true; shift ;;
    --max-decisions) MAX_DECISIONS="$2"; shift 2 ;;
    --max-planner-submissions) MAX_PLANNER_SUBMISSIONS="$2"; shift 2 ;;
    --max-navigate-submissions) MAX_NAVIGATE_SUBMISSIONS="$2"; shift 2 ;;
    --mode) RUN_MODE="$2"; shift 2 ;;
    --algorithm-id) ALGORITHM_ID="$2"; shift 2 ;;
    --query-budget) QUERY_BUDGET_OVERRIDE="$2"; shift 2 ;;
    --planning-horizon) PLANNING_HORIZON_OVERRIDE="$2"; shift 2 ;;
    --max-candidates) MAX_CANDIDATES_OVERRIDE="$2"; shift 2 ;;
    --episode-query-budget) EPISODE_QUERY_BUDGET_OVERRIDE="$2"; shift 2 ;;
    --dp-budget) DP_BUDGET_OVERRIDE="$2"; shift 2 ;;
    --phase1-alpha) PHASE1_ALPHA_OVERRIDE="$2"; shift 2 ;;
    --candidate-gain-exponent) CANDIDATE_GAIN_EXPONENT="$2"; shift 2 ;;
    --deployment-manifest) DEPLOYMENT_MANIFEST="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if (( EXECUTION_MODE_COUNT > 1 )); then
  echo E1_EXECUTION_MODE_CONFLICT >&2
  exit 2
fi
if "$READINESS_ONLY" && { "$PREFLIGHT_ONLY" || "$REAL_EXECUTION_AUTHORIZED" || "$CALIBRATION_ONLY" || "$ENGINEERING_PILOT"; }; then
  echo E1_READINESS_MODE_CONFLICT >&2
  exit 2
fi
if "$READINESS_ONLY" && [[ "$START_BENCHMARK" != true ]]; then
  echo E1_READINESS_SCENE_REQUIRED >&2
  exit 2
fi
if "$CALIBRATION_ONLY"; then
  [[ ( "$REAL_EXECUTION_AUTHORIZED" == true || "$PREFLIGHT_ONLY" == true ) && "$ALGORITHM_ID" == TWO_STAGE_OURS_ONLINE && "$OURS_ENDGAME_POLICY_MODE" == off && "$LIGHTWEIGHT_RAW_COST_CURRENCY_ENABLED" == true ]] || {
    echo E1_CALIBRATION_CONFIGURATION_INVALID >&2; exit 2;
  }
  RUN_MODE=CALIBRATION_MODE
fi
if [[ -n "$FORMAL_SLOT" ]]; then
  [[ ( "$PREFLIGHT_ONLY" == true || "$REAL_EXECUTION_AUTHORIZED" == true ) &&
     "$ENGINEERING_PILOT" == false && "$CALIBRATION_ONLY" == false &&
     "$REQUIRE_FULL_MAP_TF_COLLECTOR" == true && "$ENABLE_NAV_STALL_OBSERVER" == true &&
     "$START_BENCHMARK" == true && -n "$IDENTITY_MANIFEST" && -n "$SEED" &&
     -n "$PLAN_KEY" && -n "${E2_EPISODE_ID:-}" ]] || { echo E1_FORMAL_SLOT_CONFLICT >&2; exit 78; }
fi
if "$ENGINEERING_PILOT"; then
  [[ "$CALIBRATION_ONLY" == false ]] || { echo E1_ENGINEERING_PILOT_CALIBRATION_CONFLICT >&2; exit 2; }
  REQUIRE_FULL_MAP_TF_COLLECTOR=true
fi
[[ "$LIFECYCLE_GATE_MODE" == cli || "$LIFECYCLE_GATE_MODE" == persistent ]] || { echo "invalid lifecycle gate mode: $LIFECYCLE_GATE_MODE" >&2; exit 2; }
if [[ "$LIFECYCLE_GATE_MODE" == cli ]]; then
  echo "CLI_LIFECYCLE_GATE_FORBIDDEN_IN_PRODUCTION: Use --lifecycle-gate-mode persistent" >&2
  exit 2
fi
if [[ "$ALGORITHM_ID" == FULL_PLANCOST_* ]]; then
  MAX_PLANNER_SUBMISSIONS="${MAX_PLANNER_SUBMISSIONS:-450}"
  EPISODE_QUERY_BUDGET_OVERRIDE="${EPISODE_QUERY_BUDGET_OVERRIDE:-450}"
  if [[ "$MAX_PLANNER_SUBMISSIONS" != 450 || "$EPISODE_QUERY_BUDGET_OVERRIDE" != "$MAX_PLANNER_SUBMISSIONS" ]]; then
    echo FULL_PLANCOST_EPISODE_BUDGET_MISMATCH >&2
    exit 2
  fi
else
  MAX_PLANNER_SUBMISSIONS="${MAX_PLANNER_SUBMISSIONS:-45}"
fi
RUN_ID="${E2_EPISODE_ID:-$(basename "${OUTPUT_DIRECTORY:-run}")}"
if [[ -f "${OUTPUT_DIRECTORY:-.}/episode_request.json" ]]; then
  RUN_ID=$(python3 - "${OUTPUT_DIRECTORY}/episode_request.json" "$RUN_ID" <<'PY'
import json, sys
try:
    value = json.loads(open(sys.argv[1]).read()).get("episode_id")
    print(value or sys.argv[2])
except (OSError, ValueError):
    print(sys.argv[2])
PY
  )
fi
RUNNER_DIAGNOSTICS="${OUTPUT_DIRECTORY:-.}/runner_exit_diagnostics.jsonl"
LIFECYCLE_QUERIES="${OUTPUT_DIRECTORY:-.}/nav2_lifecycle_queries.jsonl"
[[ "$SCENE" == bookstore || "$SCENE" == corridor ]] || { echo "invalid scene: $SCENE" >&2; exit 2; }
if [[ "$SCENE" == bookstore ]]; then
  [[ "$START_NAME" == S0 || "$START_NAME" == S1 || "$START_NAME" == S2 ]] || { echo "invalid start name: $START_NAME" >&2; exit 2; }
  expected_start_alias="B${START_NAME#S}"
else
  [[ "$START_NAME" == C0 || "$START_NAME" == C1 || "$START_NAME" == C2 ]] || { echo "invalid start name: $START_NAME" >&2; exit 2; }
  expected_start_alias="$START_NAME"
fi
[[ -z "$START_ALIAS" ]] && START_ALIAS="$expected_start_alias"
[[ "$START_ALIAS" == "$expected_start_alias" ]] || { echo E1_START_ALIAS_MISMATCH >&2; exit 2; }
[[ "$REPETITION" == 1 || "$REPETITION" == 2 ]] || { echo E1_REPETITION_INVALID >&2; exit 2; }
if [[ -n "$SEED" ]]; then
  [[ "$SEED" =~ ^[0-9]+$ ]] && (( SEED <= 4294967295 )) || { echo E1_SEED_INVALID >&2; exit 2; }
fi
if [[ "$SCENE" != bookstore || "$START_NAME" == S2 || "$START_NAME" == C2 ]]; then
  if [[ "$PREFLIGHT_ONLY" != true && "$READINESS_ONLY" != true ]]; then
    [[ "$REAL_EXECUTION_AUTHORIZED" == true && ( "$ENGINEERING_PILOT" == true || -n "$FORMAL_SLOT" ) &&
       "$START_BENCHMARK" == true && -n "$PLAN_KEY" && -n "$SEED" && -n "${E2_EPISODE_ID:-}" ]] || {
      echo E1_NEW_START_REQUIRES_BOUND_ENGINEERING_PILOT >&2; exit 78;
    }
  fi
  [[ -n "$IDENTITY_MANIFEST" ]] || { echo E1_IDENTITY_MANIFEST_REQUIRED >&2; exit 78; }
fi
IDENTITY_SHA256="NOT_SUPPLIED"
if [[ -n "$IDENTITY_MANIFEST" ]]; then
  [[ -f "$IDENTITY_MANIFEST" ]] || { echo E1_IDENTITY_MANIFEST_MISSING >&2; exit 78; }
  IDENTITY_SHA256=$(python3 - "$(cd "$(dirname "$0")/../.." && pwd)" "$IDENTITY_MANIFEST" "$SCENE" \
    "$START_NAME" "$START_ALIAS" "$ALGORITHM_ID" "$REPETITION" "$SEED" "$PLAN_KEY" \
    "${E2_EPISODE_ID:-}" "$SCENE_SHA" "$FORMAL_SLOT" "$OUTPUT_DIRECTORY" "$PREFLIGHT_ONLY" <<'PYIDENTITY'
import json, os, pathlib, sys
sys.path.insert(0, sys.argv[1])
from scripts.e2.multistart_contract import identity_contract_error, resolve_scene_start, verify_episode_identity
repo_root, path, scene, start, alias, algorithm, repetition, seed, plan_key, episode_id, scene_sha, slot, output, preflight = sys.argv[1:]
try:
    value = json.loads(pathlib.Path(path).read_text())
except (OSError, ValueError) as exc:
    raise SystemExit("E1_IDENTITY_MANIFEST_INVALID: " + str(exc))
if not verify_episode_identity(value):
    raise SystemExit("E1_IDENTITY_DIGEST_INVALID")
error = identity_contract_error(value)
if error:
    raise SystemExit("E1_" + error)
world_root = pathlib.Path(os.environ.get(
    "TAG_CH2_BENCHMARK_WORLDS",
    "/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds"))
try:
    resolved = resolve_scene_start(pathlib.Path(repo_root), scene, alias,
                                   world_root=world_root)
except (OSError, ValueError) as exc:
    raise SystemExit("E1_SCENE_START_RESOLUTION_FAILED: " + str(exc))
identity_fields = ("scene_id", "start_name", "start_alias", "start_pose_world",
                   "start_pose_sha256", "start_config_sha256",
                   "roi_definition_sha256", "world_sha256")
if (value.get("scene_id") != scene or value.get("start_name") != start or
        value.get("start_alias") != alias or value.get("algorithm_id") != algorithm or
        value.get("repetition") != int(repetition) or
        (seed and value.get("seed") != int(seed)) or
        (plan_key and value.get("plan_key") != plan_key) or
        (episode_id and value.get("episode_id") != episode_id) or
        value.get("world_sha256") != scene_sha or
        any(value.get(key) != resolved.get(key) for key in identity_fields)):
    raise SystemExit("E1_IDENTITY_BINDING_MISMATCH")
if slot:
    from scripts.e2.formal_slot import verify_binding
    verify_binding(slot, value, output=None if preflight == "true" else output)
    req = json.loads((pathlib.Path(output) / "episode_request.json").read_text())
    if (req.get("formal_slot") != int(slot) or req.get("identity_sha256") != value["identity_sha256"]
            or req.get("episode_id") != episode_id or req.get("engineering_pilot") is not False
            or req.get("status") != ("PREFLIGHT_ONLY" if preflight == "true" else "AUTHORIZED_FOR_RUN")):
        raise SystemExit("E1_FORMAL_REQUEST_MISMATCH")
print(value["identity_sha256"])
PYIDENTITY
  ) || exit 78
fi
[[ "$ALGORITHM_ID" == ORIGINAL_MRTSP || "$ALGORITHM_ID" == HEURISTIC_DP_ONLINE || "$ALGORITHM_ID" == TWO_STAGE_OURS_ONLINE ]] || {
  [[ "$ALGORITHM_ID" == FULL_PLANCOST_DP_V1 || "$ALGORITHM_ID" == FULL_PLANCOST_DA_V1 || "$ALGORITHM_ID" == FULL_PLANCOST_DIRECTION_V1 || "$ALGORITHM_ID" == FULL_PLANCOST_DA_DIRECTION_V1 ]] || {
  echo "UNKNOWN_ALGORITHM: --algorithm-id is required and must be a supported production mode" >&2
  exit 2
  }
}
if [[ "$ALGORITHM_ID" == ORIGINAL_MRTSP && "$SKIP_TAG_CH2" != true ]]; then
  echo "ALGORITHM_ID_SKIP_TAG_CH2_MISMATCH: Original requires --skip-tag-ch2" >&2
  exit 2
fi
if [[ "$ALGORITHM_ID" != ORIGINAL_MRTSP && "$SKIP_TAG_CH2" == true ]]; then
  echo "ALGORITHM_ID_SKIP_TAG_CH2_MISMATCH: online modes cannot use --skip-tag-ch2" >&2
  exit 2
fi
[[ "$OURS_ENDGAME_POLICY_MODE" == off || "$OURS_ENDGAME_POLICY_MODE" == shadow || "$OURS_ENDGAME_POLICY_MODE" == active ]] || { echo ENDGAME_MODE_INVALID >&2; exit 2; }
if [[ "$OURS_ENDGAME_POLICY_MODE" != off && "$ALGORITHM_ID" != TWO_STAGE_OURS_ONLINE ]]; then
  echo OURS_ENDGAME_OURS_ONLY >&2; exit 2
fi
python3 - "$CANDIDATE_GAIN_EXPONENT" "$ALGORITHM_ID" <<'PYCGE' || exit 2
import math, sys
raw, algo = sys.argv[1], sys.argv[2]
try:
    v = float(raw)
except ValueError:
    print("CANDIDATE_GAIN_EXPONENT_INVALID", file=sys.stderr); raise SystemExit(2)
if not math.isfinite(v) or v < 0.0 or v > 2.0:
    print("CANDIDATE_GAIN_EXPONENT_INVALID", file=sys.stderr); raise SystemExit(2)
if abs(v) > 1e-12 and algo != "FULL_PLANCOST_DA_DIRECTION_V1":
    print("CANDIDATE_GAIN_EXPONENT_FULL_PLANCOST_ONLY", file=sys.stderr); raise SystemExit(2)
PYCGE
[[ -n "$SOURCE_REVISION" && -n "$OUTPUT_DIRECTORY" && -n "$DEPLOYMENT_MANIFEST" ]] || {
  echo "usage: $0 --source-revision <explorer-source-sha> --output <dir> --deployment-manifest <path> [--real-execution-authorized] [--preflight]" >&2
  exit 2
}
[[ "$SOURCE_REVISION" =~ ^[0-9a-fA-F]{40}$ ]] || {
  echo "source revision must be a full 40-hex Git SHA" >&2
  exit 2
}
SOURCE_CHECKOUT="${TAG_CH2_SOURCE_CHECKOUT:-/workspace/frontier_exploration_ros2}"
[[ -d "$SOURCE_CHECKOUT/.git" ]] || { echo "source checkout missing .git: $SOURCE_CHECKOUT" >&2; exit 1; }
actual_source_revision=$(git -c safe.directory="$SOURCE_CHECKOUT" -C "$SOURCE_CHECKOUT" rev-parse HEAD 2>/dev/null || true)
[[ "$actual_source_revision" == "$SOURCE_REVISION" ]] || {
  echo "source revision mismatch: requested=$SOURCE_REVISION actual=$actual_source_revision" >&2
  exit 1
}
git -c safe.directory="$SOURCE_CHECKOUT" -C "$SOURCE_CHECKOUT" diff --quiet HEAD -- src include test CMakeLists.txt package.xml 2>/dev/null || {
  echo "source checkout has tracked production changes" >&2
  exit 1
}
ALGORITHM_CHECKOUT="${TAG_CH2_ALGORITHM_CHECKOUT:-/workspace/tag_ch2_ws}"
[[ -d "$ALGORITHM_CHECKOUT/.git" ]] || { echo "algorithm checkout missing .git: $ALGORITHM_CHECKOUT" >&2; exit 1; }
algorithm_revision=$(git -c safe.directory="$ALGORITHM_CHECKOUT" -C "$ALGORITHM_CHECKOUT" rev-parse HEAD 2>/dev/null || true)
git -c safe.directory="$ALGORITHM_CHECKOUT" -C "$ALGORITHM_CHECKOUT" diff --quiet HEAD -- src scripts CMakeLists.txt package.xml 2>/dev/null || {
  echo "algorithm checkout has tracked production changes" >&2
  exit 1
}
source /opt/ros/jazzy/setup.bash
if [[ -n "${TAG_CH2_OVERLAY:-}" && -f "$TAG_CH2_OVERLAY/install/setup.bash" ]]; then
  source "$TAG_CH2_OVERLAY/install/setup.bash"
fi
set -u
mkdir -p "$OUTPUT_DIRECTORY"
NAV_STALL_OBSERVER_CONFIG="${NAV_STALL_OBSERVER_CONFIG:-$(dirname "$0")/../e2/nav_stall_observer_config_v1.json}"
if [[ "$ENABLE_NAV_STALL_OBSERVER" == true ]]; then
  python3 - "$NAV_STALL_OBSERVER_CONFIG" "$OUTPUT_DIRECTORY/nav_stall_observer_effective_config.json" "$OUTPUT_DIRECTORY/nav_stall_observer_config_identity.json" <<'PY'
import hashlib, json, pathlib, shutil, sys
sys.path.insert(0, str(pathlib.Path(sys.argv[1]).resolve().parents[2]))
from scripts.e2.nav_stall_observer import validate_config
source=pathlib.Path(sys.argv[1]); effective=pathlib.Path(sys.argv[2]); identity=pathlib.Path(sys.argv[3])
try:
    data=json.loads(source.read_text()); validate_config(data)
except (OSError, ValueError, json.JSONDecodeError) as exc:
    raise SystemExit("NAV_STALL_OBSERVER_CONFIG_INVALID: " + str(exc))
raw=source.read_bytes(); effective.write_bytes(raw)
identity.write_text(json.dumps({"schema":"tag_ch2_nav_stall_observer_config_identity_v1","path":str(source),"sha256":hashlib.sha256(raw).hexdigest(),"config_schema":data.get("schema"),"source_revision":"working_tree"},indent=2,sort_keys=True)+"\n")
PY
fi
python3 "$(dirname "$0")/runtime_guards.py" validate-manifest "$DEPLOYMENT_MANIFEST" \
  --algorithm-sha "$algorithm_revision" --explorer-sha "$actual_source_revision"
if "$PREFLIGHT_ONLY"; then
  python3 - "$OUTPUT_DIRECTORY/preflight_result.json" "$REAL_EXECUTION_AUTHORIZED" "$SCENE" \
    "$START_NAME" "$START_ALIAS" "$REPETITION" "$SEED" "$PLAN_KEY" "$IDENTITY_SHA256" <<'PREFLIGHT'
import json, pathlib, sys
path, authorized, scene, start, alias, repetition, seed, plan_key, identity_sha = sys.argv[1:]
payload = {"preflight":"PASS","real_execution_authorized":authorized == "true",
    "scene_id":scene,"start_name":start,"start_alias":alias,"repetition":int(repetition),
    "seed_recorded":int(seed) if seed else None,"seed_applied_to_simulator":"NOT_VERIFIED",
    "plan_key":plan_key or None,"identity_sha256":identity_sha}
pathlib.Path(path).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
PREFLIGHT
  printf '{"schema":"tag_ch2_nav_stall_observer_request_v1","enabled":%s,"mode":"preflight","runtime_started":false}\n' "$ENABLE_NAV_STALL_OBSERVER" >"$OUTPUT_DIRECTORY/nav_stall_observer_request.json"
  exit 0
fi
if ! "$REAL_EXECUTION_AUTHORIZED" && ! "$READINESS_ONLY"; then
  echo "formal execution requires --real-execution-authorized" >&2
  exit 1
fi
PARAMS_FILE="${PARAMS_FILE:-$(ros2 pkg prefix frontier_exploration_ros2)/share/frontier_exploration_ros2/config/tag_ch2_online_explorer.yaml}"

start_control_session() {
  # AF_UNIX paths are limited to roughly 108 bytes.  Evidence roots may be
  # deliberately descriptive and therefore exceed that limit; keep the
  # control transport short while retaining the full timeline in evidence.
  CONTROL_SOCKET="/tmp/tag_ch2_e1_control_${RUN_ID}.sock"
  rm -f "$CONTROL_SOCKET"
  setsid python3 "$(dirname "$0")/e1_control_session.py" --serve --socket "$CONTROL_SOCKET" \
    --timeline "$OUTPUT_DIRECTORY/runtime_stop_timeline.json" \
    >"$OUTPUT_DIRECTORY/control_session.log" 2>&1 &
  CONTROL_SESSION_PID=$!
  python3 "$(dirname "$0")/runtime_guards.py" capture-pid "$CONTROL_SESSION_PID" --process-group \
    --output "$OUTPUT_DIRECTORY/control_session_identity.json"
  for _ in $(seq 1 100); do
    [[ -S "$CONTROL_SOCKET" ]] && return 0
    sleep 0.1
  done
  echo "persistent control session socket did not appear" >&2
  return 1
}

control_request() {
  python3 "$(dirname "$0")/e1_control_session.py" --socket "$CONTROL_SOCKET" "$1"
}

require_control_service() {
  timeout 15 python3 "$(dirname "$0")/runtime_guards.py" check-service \
    --name /control_exploration \
    --type frontier_exploration_ros2/srv/ControlExploration \
    --node /frontier_explorer \
    --timeout 12 \
    --output "$OUTPUT_DIRECTORY/control_service_identity.json"
}

run_prestart_parameter_gate() {
  local audit_mode=()
  if "${READINESS_ONLY:-false}"; then audit_mode=(--readiness-only); fi
  local parameter_mode="$ALGORITHM_ID"
  local gate_output="$OUTPUT_DIRECTORY/prestart_parameter_readback.json"
  local gate_rc=0
  python3 "$(dirname "$0")/prestart_parameter_gate.py" \
    --mode "$parameter_mode" \
    --explorer-yaml "$PARAMS_FILE" \
    --e2-configuration "$(dirname "$0")/../e2/e2_pilot_configuration.json" \
    --source-revision "$SOURCE_REVISION" \
    --run-id "$RUN_ID" \
    --output-directory "$OUTPUT_DIRECTORY" \
    --output "$gate_output" \
    $([[ "${ENABLE_RAW_COSTMAP_PAIR_OBSERVABILITY:-false}" == true ]] && echo --raw-costmap-pair-observability) \
    --ours-endgame-policy-mode "${OURS_ENDGAME_POLICY_MODE:-off}" \
    --candidate-gain-exponent "${CANDIDATE_GAIN_EXPONENT:-0.0}" \
    $([[ "${LIGHTWEIGHT_RAW_COST_CURRENCY_ENABLED:-false}" == true ]] && echo --lightweight-raw-cost-currency) \
    --timeout-s 15 >"$OUTPUT_DIRECTORY/prestart_parameter_gate.log" 2>&1 || gate_rc=$?
  python3 "$(dirname "$0")/prestart_parameter_gate.py" \
    --validate-readback "${audit_mode[@]}" --mode "$parameter_mode" \
    --source-revision "$SOURCE_REVISION" --run-id "$RUN_ID" \
    --readback "$gate_output" --audit "$OUTPUT_DIRECTORY/prestart_start_gate_audit.json" \
    --gate-exit-code "$gate_rc" >>"$OUTPUT_DIRECTORY/prestart_parameter_gate.log" 2>&1 || gate_rc=1
  python3 "$(dirname "$0")/prestart_parameter_gate.py" \
    --validate-audit "${audit_mode[@]}" --mode "$parameter_mode" \
    --source-revision "$SOURCE_REVISION" --run-id "$RUN_ID" \
    --readback "$gate_output" --audit "$OUTPUT_DIRECTORY/prestart_start_gate_audit.json" \
    >>"$OUTPUT_DIRECTORY/prestart_parameter_gate.log" 2>&1 || gate_rc=1
  PRESTART_PARAMETER_GATE_STATUS="$(python3 - "$OUTPUT_DIRECTORY/prestart_start_gate_audit.json" <<'PY'
import json, sys
try: print(json.load(open(sys.argv[1])).get("gate_status", "FAIL"))
except (OSError, ValueError): print("FAIL")
PY
)"
  [[ "$gate_rc" -eq 0 && "$PRESTART_PARAMETER_GATE_STATUS" == PASS ]]
}

count_frontier_nodes() {
  timeout 10 ros2 node list 2>/dev/null | awk '$1 == "/frontier_explorer" {count++} END {print count+0}'
}

count_frontier_processes() {
  local count=0 pid exe base
  for proc in /proc/[0-9]*; do
    pid=${proc##*/}
    exe=$(readlink "$proc/exe" 2>/dev/null || true)
    base=${exe##*/}
    if [[ "$base" == "frontier_explorer" ]]; then count=$((count + 1)); fi
  done
  echo "$count"
}

write_frontier_process_inventory() {
  local path="$OUTPUT_DIRECTORY/frontier_process_inventory.txt"
  : > "$path"
  for proc in /proc/[0-9]*; do
    local pid=${proc##*/} exe base start cmdline
    exe=$(readlink "$proc/exe" 2>/dev/null || true); base=${exe##*/}
    [[ "$base" == "frontier_explorer" ]] || continue
    start=$(awk '{print $22}' "$proc/stat" 2>/dev/null || true)
    cmdline=$(tr '\0' ' ' < "$proc/cmdline" 2>/dev/null || true)
    {
      echo "pid=$pid"
      echo "ppid=$(awk '{print $4}' "$proc/stat" 2>/dev/null || true)"
      echo "exe=$exe"
      echo "start_ticks=$start"
      echo "cmdline=$cmdline"
      echo "cgroup=$(tr '\n' ';' < "$proc/cgroup" 2>/dev/null || true)"
      echo "maps="
      grep -E 'frontier_exploration_ros2|libtag_ch2' "$proc/maps" 2>/dev/null || true
      echo "---"
    } >> "$path"
  done
}

write_online_process_inventory() {
  local path="$OUTPUT_DIRECTORY/tag_ch2_process_inventory.txt"
  : > "$path"
  for proc in /proc/[0-9]*; do
    local pid=${proc##*/} exe base start cmdline
    exe=$(readlink "$proc/exe" 2>/dev/null || true); base=${exe##*/}
    [[ "$base" == "tag_ch2_online_decision_node" ]] || continue
    start=$(awk '{print $22}' "$proc/stat" 2>/dev/null || true)
    cmdline=$(tr '\0' ' ' < "$proc/cmdline" 2>/dev/null || true)
    {
      echo "pid=$pid"
      echo "ppid=$(awk '{print $4}' "$proc/stat" 2>/dev/null || true)"
      echo "exe=$exe"
      echo "start_ticks=$start"
      echo "cmdline=$cmdline"
      echo "cgroup=$(tr '\n' ';' < "$proc/cgroup" 2>/dev/null || true)"
      echo "maps="
      grep -E 'tag_ch2_ros_adapter|libtag_ch2' "$proc/maps" 2>/dev/null || true
      echo "---"
    } >> "$path"
  done
}

count_online_processes() {
  local count=0 pid exe base
  for proc in /proc/[0-9]*; do
    pid=${proc##*/}
    exe=$(readlink "$proc/exe" 2>/dev/null || true)
    base=${exe##*/}
    [[ "$base" == "tag_ch2_online_decision_node" ]] && count=$((count + 1))
  done
  echo "$count"
}

require_unique_frontier() {
  local nodes processes
  nodes=$(count_frontier_nodes)
  processes=$(count_frontier_processes)
  if [[ "$nodes" -ne 1 || "$processes" -ne 1 ]]; then
    echo "expected exactly one frontier_explorer node and process; nodes=$nodes processes=$processes" >&2
    return 1
  fi
}

cleanup() {
  local prior_status=$?
  local final_status=$prior_status
  trap - EXIT
  trap : INT TERM
  set +e
  RUNNER_CLEANUP_ENTERED=true
  [[ "$RUNNER_CLEANUP_TRIGGER" != "NONE" ]] || RUNNER_CLEANUP_TRIGGER="EXIT_STATUS_${prior_status}"
  record_runner_event cleanup_enter "$prior_status"
  # Only a proven failure upstream of the launch sites can waive runtime artifacts.
  local gate_aborted=false
  if [[ "$RUNNER_CLEANUP_TRIGGER" == PERSISTENT_LIFECYCLE_GATE_FAILED &&
        "$LIFECYCLE_GATE_RESULT" == FAIL && "$START_REQUEST_STATE" == NOT_SENT &&
        ! -e "$OUTPUT_DIRECTORY/explorer_start.log" &&
        ! -e "$OUTPUT_DIRECTORY/prestart_start_gate_audit.json" &&
        ! -e "$OUTPUT_DIRECTORY/oracle_cleanup_status.json" &&
        ! -e "$OUTPUT_DIRECTORY/tag_ch2_online.log" &&
        ! -e "$OUTPUT_DIRECTORY/frontier_explorer.log" &&
        ! -e "$OUTPUT_DIRECTORY/metrics_collector_identity.json" &&
        ! -e "$OUTPUT_DIRECTORY/nav_stall_observer_identity.json" &&
        ! -e "$OUTPUT_DIRECTORY/runtime_stop_trigger.json" ]] &&
      ! compgen -G "$OUTPUT_DIRECTORY/tag_ch2_*identity.json" >/dev/null &&
      ! compgen -G "$OUTPUT_DIRECTORY/decision_*.json" >/dev/null &&
      ! compgen -G "$OUTPUT_DIRECTORY/explorer_*identity.json" >/dev/null; then
    gate_aborted=true
  fi
  local stop_rc=0
  : > "${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
  if "$gate_aborted"; then
    echo stage_aborted=PRE_START_LIFECYCLE_FAIL >>"$OUTPUT_DIRECTORY/process_cleanup_summary.txt"
  fi
  if [[ "$START_REQUEST_STATE" != "NOT_SENT" ]]; then
    if [[ "$CONTROL_STOP_RESULT" == "NOT_RUN" ]]; then
      if [[ -n "$CONTROL_SOCKET" ]]; then
        control_request STOP >"${OUTPUT_DIRECTORY:-.}/cleanup_stop.log" 2>&1 || stop_rc=$?
        [[ "$stop_rc" -eq 0 ]] && CONTROL_STOP_RESULT="CONFIRMED" || CONTROL_STOP_RESULT="APPLICATION_STOP_UNCONFIRMED"
      else
        CONTROL_STOP_RESULT="APPLICATION_STOP_UNCONFIRMED"
        printf 'persistent control session unavailable\n' >"${OUTPUT_DIRECTORY:-.}/cleanup_stop.log"
        stop_rc=1
      fi
    fi
  else
    printf 'Stop not sent because Explorer Start was not confirmed\n' >"${OUTPUT_DIRECTORY:-.}/cleanup_stop.log"
  fi
  if [[ "$START_REQUEST_STATE" != NOT_SENT && "$CONTROL_STOP_RESULT" != CONFIRMED ]]; then
    [[ "$final_status" -ne 0 ]] || final_status=1
  fi
  echo "application_stop=$CONTROL_STOP_RESULT" >> "${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
  echo "explorer_stop_exit=$stop_rc" >> "${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
  echo "start_request_state=$START_REQUEST_STATE" >> "${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
  python3 - "$OUTPUT_DIRECTORY" "${MONITOR_TERMINATION_REASON:-NOT_RUN}" \
    >> "${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt" 2>&1 <<'PY'
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
monitor_reason = sys.argv[2]
trigger_path = root / "runtime_stop_trigger.json"
closure_path = root / "decision_navigation_closure_summary.json"

trigger = {}
closure = {}
try:
    trigger = json.loads(trigger_path.read_text())
except (OSError, json.JSONDecodeError):
    pass
try:
    closure = json.loads(closure_path.read_text())
except (OSError, json.JSONDecodeError):
    pass

reason = trigger.get("reason") or monitor_reason or "NOT_VERIFIED"
episode_complete = trigger.get("episode_complete")
confidence = trigger.get("termination_confidence")
episode = closure.get("episode_completion", {})
closure_complete = episode.get("episode_complete") is True
closure_confidence = episode.get("termination_confidence") == "CONFIRMED"

if reason in {"FRONTIER_EXHAUSTED", "OURS_SATISFICING_STOP"}:
    complete = "true" if episode_complete is True and confidence == "CONFIRMED" and closure_complete and closure_confidence else "NOT_VERIFIED"
elif reason in {
    "EXPLORATION_RECOVERY_EXHAUSTED", "REDECISION_EXHAUSTED",
    "TIME_LIMIT_REACHED", "GLOBAL_BUDGET",
}:
    complete = "false"
else:
    complete = "NOT_VERIFIED"

print("exploration_complete=" + complete)
print("exploration_termination=" + reason)
PY
  # Original mode never starts the TAG_CH2 online/oracle process.  It may
  # still emit the common closure summary (with an empty decisions array),
  # which must not be interpreted as an unconfirmed Oracle cleanup.
  if [[ "$SKIP_TAG_CH2" == true || "$gate_aborted" == true ]]; then
    echo "oracle_cleanup=NOT_APPLICABLE" >> "${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
  elif [[ "${ALGORITHM_ID:-}" == FULL_PLANCOST_* ]]; then
    local oracle_tool="$(dirname "$0")/oracle_evidence.py" oracle_before oracle_reason
    oracle_before=$(python3 "$oracle_tool" "$OUTPUT_DIRECTORY") || oracle_before=READ_ERROR
    echo "oracle_before=$oracle_before" >> "$OUTPUT_DIRECTORY/process_cleanup_summary.txt"
  elif [[ -f "${OUTPUT_DIRECTORY:-.}/decision_navigation_closure_summary.json" ]]; then
    python3 - "$OUTPUT_DIRECTORY" <<'PY' >> "${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt" 2>&1
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
status_path = root / "oracle_cleanup_status.json"
if status_path.is_file():
    status = json.loads(status_path.read_text()).get("status")
    print("oracle_cleanup=" + ("CONFIRMED" if status == "ORACLE_IDLE_CONFIRMED" else "UNCONFIRMED"))
else:
    data = json.loads((root / "decision_navigation_closure_summary.json").read_text())
    decisions = data.get("decisions", [])
    ok = bool(decisions) and all(item.get("query_cleanup_confirmed") is True for item in decisions)
    print("oracle_cleanup=" + ("CONFIRMED" if ok else "UNCONFIRMED"))
PY
  else
    echo "oracle_cleanup=NOT_VERIFIED" >> "${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
  fi
  cleanup_identity_role() {
    local role="$1" identity="$2" timeout_s="$3" path="${OUTPUT_DIRECTORY:-.}/$2" rc
    if [[ ! -f "$path" ]]; then
      if "$gate_aborted" && [[ "$role" == explorer_process || "$role" == explorer_launch ||
                              "$role" == metrics_collector ]]; then
        echo "cleanup_${role}=NOT_APPLICABLE" >>"$OUTPUT_DIRECTORY/process_cleanup_summary.txt"
        return 0
      fi
      [[ "$role" == nav_stall_observer_process ]] || echo "cleanup_${role}=CLEANUP_IDENTITY_MISSING" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
      if [[ "$prior_status" -eq 0 && -n "${CONTROL_SESSION_PID:-}" ]]; then
        final_status=1
      fi
      return 1
    fi
    local -a termination_args=(--trace "$OUTPUT_DIRECTORY/process_cleanup_trace.jsonl")
    if [[ "$role" == control_session && -S "${CONTROL_SOCKET:-}" &&
          ( "$START_REQUEST_STATE" == NOT_SENT || "$CONTROL_STOP_RESULT" == CONFIRMED ) ]]; then
      termination_args+=(--quit-socket "$CONTROL_SOCKET")
    fi
    timeout "$timeout_s" python3 "$(dirname "$0")/runtime_guards.py" terminate-identity "$path" \
      --owner-pid "$$" "${termination_args[@]}" --timeout "$((timeout_s > 10 ? 8 : 5))" \
      >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt" 2>&1
    rc=$?
    if [[ "$rc" -eq 0 ]]; then
      [[ "$role" == nav_stall_observer_process ]] || echo "cleanup_${role}=CONFIRMED" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
    else
      [[ "$role" == nav_stall_observer_process ]] || echo "cleanup_${role}=CLEANUP_UNCONFIRMED" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
      [[ "$final_status" -ne 0 ]] || final_status=1
      return "$rc"
    fi
  }
  cleanup_identity_role explorer_process explorer_process_identity.json 25
  cleanup_identity_role explorer_launch explorer_launch_identity.json 25
  cleanup_identity_role metrics_collector metrics_collector_identity.json 15
  if "$gate_aborted"; then
    echo "cleanup_nav_stall_observer=NOT_APPLICABLE" >>"$OUTPUT_DIRECTORY/process_cleanup_summary.txt"
  elif [[ "$ENABLE_NAV_STALL_OBSERVER" == true ]]; then
    observer_cleanup_output="${OUTPUT_DIRECTORY:-.}/nav_diagnostic"
    observer_process_rc=0
    cleanup_identity_role nav_stall_observer_process nav_stall_observer_identity.json 15 >"${OUTPUT_DIRECTORY:-.}/.observer_process_cleanup" 2>&1 || observer_process_rc=$?
    rm -f "${OUTPUT_DIRECTORY:-.}/.observer_process_cleanup"
    if [[ -f "$observer_cleanup_output/observer_ready.json" ]]; then
      observer_status_json=$(python3 "$(dirname "$0")/observer_cleanup_status.py" --process-exit "$observer_process_rc" --shutdown "$observer_cleanup_output/observer_shutdown.json" --ready "$observer_cleanup_output/observer_ready.json" --run-id "$RUN_ID" 2>/dev/null || echo '{"cleanup_nav_stall_observer_process":"CLEANUP_UNCONFIRMED","nav_stall_observer_flush":"CLEANUP_UNCONFIRMED","cleanup_nav_stall_observer":"CLEANUP_UNCONFIRMED"}')
      observer_process_state=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["cleanup_nav_stall_observer_process"])' "$observer_status_json")
      observer_flush_state=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["nav_stall_observer_flush"])' "$observer_status_json")
      observer_final_state=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["cleanup_nav_stall_observer"])' "$observer_status_json")
      echo "cleanup_nav_stall_observer_process=$observer_process_state" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
      echo "nav_stall_observer_flush=$observer_flush_state" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
      echo "cleanup_nav_stall_observer=$observer_final_state" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
    else
      echo "cleanup_nav_stall_observer_process=$( [[ "$observer_process_rc" -eq 0 ]] && echo CONFIRMED || echo CLEANUP_UNCONFIRMED )" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
      echo "nav_stall_observer_flush=CLEANUP_UNCONFIRMED" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
      echo "cleanup_nav_stall_observer=CLEANUP_UNCONFIRMED" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
    fi
  else
    echo "cleanup_nav_stall_observer=NOT_APPLICABLE" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
  fi
  cleanup_identity_role control_session control_session_identity.json 15
  if [[ "$SKIP_TAG_CH2" == true || "$gate_aborted" == true ]]; then
    echo "cleanup_tag_ch2_process=NOT_APPLICABLE" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
    echo "cleanup_tag_ch2_launch=NOT_APPLICABLE" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
  else
    local online_closed=true
    cleanup_identity_role tag_ch2_process tag_ch2_process_identity.json 25 || online_closed=false
    cleanup_identity_role tag_ch2_launch tag_ch2_launch_identity.json 25 || online_closed=false
    if [[ "${ALGORITHM_ID:-}" == FULL_PLANCOST_* ]]; then
      if "$online_closed"; then
        oracle_reason=$(python3 "$oracle_tool" "$OUTPUT_DIRECTORY" "$RUN_ID" "$START_REQUEST_STATE" "$oracle_before") || oracle_reason=READ_ERROR
      else
        oracle_reason=PROCESS_NOT_CLOSED
      fi
      echo "oracle_reason=$oracle_reason" >> "$OUTPUT_DIRECTORY/process_cleanup_summary.txt"
      if [[ "$oracle_reason" == OK ]]; then
        echo oracle_cleanup=CONFIRMED >> "$OUTPUT_DIRECTORY/process_cleanup_summary.txt"
      else
        echo oracle_cleanup=UNCONFIRMED >> "$OUTPUT_DIRECTORY/process_cleanup_summary.txt"
        [[ "$final_status" -ne 0 ]] || final_status=1
      fi
    fi
  fi
  # Flush metrics, maps, observer and decision records before stopping the simulator.
  if [[ -n "${BENCHMARK_PID:-}" || -f "${OUTPUT_DIRECTORY:-.}/benchmark_process_identity.json" ]]; then
    cleanup_identity_role benchmark_process benchmark_process_identity.json 25
  else
    echo "cleanup_benchmark_process=NOT_APPLICABLE" >>"${OUTPUT_DIRECTORY:-.}/process_cleanup_summary.txt"
  fi
  if [[ -n "$PERSISTENT_PROBE_PID" ]]; then
    if cleanup_identity_role persistent_probe persistent_probe_identity.json 15; then
      python3 - "${OUTPUT_DIRECTORY:-.}/persistent_probe_status.json" <<'PY' 2>/dev/null || true
import json, pathlib, sys, time
p = pathlib.Path(sys.argv[1])
if p.is_file():
    try:
        d = json.loads(p.read_text())
        if d.get("status") == "RUNNING":
            d.update(status="TERMINATED_BY_SUPERVISOR", stopped_wall_time=time.time())
            p.write_text(json.dumps(d, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError):
        pass
PY
    else
      [[ "$final_status" -ne 0 ]] || final_status=1
    fi
  fi
  if "$READINESS_ONLY"; then
    readiness_cleanup_result=$(python3 - "$OUTPUT_DIRECTORY" "$final_status" "$SCENE" \
      "$START_REQUEST_STATE" "$ENABLE_NAV_STALL_OBSERVER" "$SKIP_TAG_CH2" <<'PY'
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
runner_exit = int(sys.argv[2])
scene, start_state, observer_enabled, skip_tag_ch2 = sys.argv[3:]
summary = {}
try:
    for line in (root / "process_cleanup_summary.txt").read_text().splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            summary[key] = value
except OSError:
    pass
checks = {
    "runner_exit_zero": runner_exit == 0,
    "start_not_sent": start_state == "NOT_SENT" and summary.get("start_request_state") == "NOT_SENT",
    "stop_not_requested": summary.get("application_stop") == "NOT_RUN" and summary.get("explorer_stop_exit") == "0",
    "explorer_process": summary.get("cleanup_explorer_process") == "CONFIRMED",
    "explorer_launch": summary.get("cleanup_explorer_launch") == "CONFIRMED",
    "benchmark_process": summary.get("cleanup_benchmark_process") == "CONFIRMED",
    "metrics_collector": summary.get("cleanup_metrics_collector") == "CONFIRMED",
    "control_session": summary.get("cleanup_control_session") == "CONFIRMED",
    "tag_ch2_process": summary.get("cleanup_tag_ch2_process") == (
        "NOT_APPLICABLE" if skip_tag_ch2 == "true" else "CONFIRMED"),
    "tag_ch2_launch": summary.get("cleanup_tag_ch2_launch") == (
        "NOT_APPLICABLE" if skip_tag_ch2 == "true" else "CONFIRMED"),
    "nav_stall_observer": summary.get("cleanup_nav_stall_observer") == (
        "CONFIRMED" if observer_enabled == "true" else "NOT_APPLICABLE"),
}
passed = all(checks.values())
result = {
    "schema": "tag_ch2_e2_readiness_only_v1",
    "status": "READY_NO_START" if passed else "FAILED",
    "cleanup_status": "PASS" if passed else "FAIL",
    "scene": scene,
    "start_request_state": start_state,
    "explorer_start_sent": False,
    "checks": checks,
    "process_cleanup_summary": summary,
}
(root / "readiness_only_result.json").write_text(
    json.dumps(result, indent=2, sort_keys=True) + "\n")
print("PASS" if passed else "FAIL")
PY
)
    if [[ "$readiness_cleanup_result" == PASS ]]; then
      READINESS_CLEANUP_STATUS=PASS
    else
      READINESS_CLEANUP_STATUS=FAIL
      [[ "$final_status" -ne 0 ]] || final_status=1
      record_runner_event readiness_cleanup_failed 1
    fi
  fi
  # The final index is created only after Stop, observer flush, and identity
  # cleanup. It records the bytes that remain in the episode directory; it
  # never replaces raw evidence and excludes itself.
  python3 - "$OUTPUT_DIRECTORY" "$RUN_ID" "$gate_aborted" <<'PY' 2>>"${OUTPUT_DIRECTORY:-.}/evidence_index_error.log" || true
import hashlib
import json
import os
import pathlib
import sys

root = pathlib.Path(sys.argv[1]).resolve()
index_path = root / "critical_evidence_index.json"
files = {}
for path in sorted(root.rglob("*")):
    if not path.is_file() or path == index_path or ".tmp." in path.name:
        continue
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        files[str(path.relative_to(root))] = {
            "sha256": digest.hexdigest(), "size_bytes": path.stat().st_size}
    except OSError:
        files[str(path.relative_to(root))] = {"status": "UNREADABLE"}
early = sys.argv[3] == "true"
required = (["runner_exit_diagnostics.jsonl", "nav2_startup_failure.json",
             "persistent_lifecycle_gate_summary.json", "persistent_lifecycle_gate.jsonl",
             "benchmark.log", "process_cleanup_trace.jsonl"] if early else ["runtime_stop_trigger.json"])
required.append("process_cleanup_summary.txt")
payload = {
    "schema": "tag_ch2_final_critical_evidence_index_v1",
    "run_id": sys.argv[2] if len(sys.argv) > 2 else "NOT_AVAILABLE",
    "files": files,
    "required_files": required,
    "missing_required_files": [name for name in required if not (root / name).is_file()],
}
if early:
    payload.update(stage_aborted="PRE_START_LIFECYCLE_FAIL",
                   runtime_stop_trigger="NOT_APPLICABLE_PRE_START")
temporary = index_path.with_name(index_path.name + ".tmp.final")
temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
temporary.replace(index_path)
PY
  exit "$final_status"
}
trap cleanup EXIT
trap "exit 130" INT
trap "exit 143" TERM
RUNNER_STAGE="CONTROL_SESSION_START"
start_control_session

if "$START_BENCHMARK"; then
  RUNNER_STAGE="BENCHMARK_LAUNCH"
  setsid /opt/benchmark_ws/launch.sh "$SCENE" >"$OUTPUT_DIRECTORY/benchmark.log" 2>&1 &
  BENCHMARK_PID=$!
  python3 "$(dirname "$0")/runtime_guards.py" capture-pid "$BENCHMARK_PID" --process-group \
    --output "$OUTPUT_DIRECTORY/benchmark_process_identity.json"
  benchmark_pgid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("pgid", ""))' \
    "$OUTPUT_DIRECTORY/benchmark_process_identity.json")
  BENCHMARK_PGID="$benchmark_pgid"
  BENCHMARK_STARTED_MONOTONIC=$(monotonic_ns)
  BENCHMARK_STARTED_WALL=$(date +%s.%N)
  record_runner_event benchmark_started 0
  if "$ENABLE_LIFECYCLE_PROBE"; then
    setsid python3 "$(dirname "$0")/persistent_lifecycle_probe.py" \
      --run-id "$RUN_ID" --output "$OUTPUT_DIRECTORY/persistent_lifecycle_probe.jsonl" \
      --status "$OUTPUT_DIRECTORY/persistent_probe_status.json" \
      >"$OUTPUT_DIRECTORY/persistent_probe.log" 2>&1 &
    PERSISTENT_PROBE_PID=$!
    PERSISTENT_PROBE_IDENTITY="$OUTPUT_DIRECTORY/persistent_probe_identity.json"
    python3 "$(dirname "$0")/runtime_guards.py" capture-pid "$PERSISTENT_PROBE_PID" --process-group \
      --output "$PERSISTENT_PROBE_IDENTITY"
  fi
  RUNNER_STAGE="NAV2_LIFECYCLE_WAIT"
  if [[ "$LIFECYCLE_GATE_MODE" == persistent ]]; then
    LIFECYCLE_STATE_SOURCE="PERSISTENT_GET_STATE"
    LIFECYCLE_GATE_RESULT="RUNNING"
    if python3 "$(dirname "$0")/persistent_lifecycle_gate.py" \
      --run-id "$RUN_ID" --output "$OUTPUT_DIRECTORY/persistent_lifecycle_gate.jsonl" \
      --summary "$OUTPUT_DIRECTORY/persistent_lifecycle_gate_summary.json" \
      --benchmark-pid "$BENCHMARK_PID" --benchmark-pgid "$BENCHMARK_PGID" --initial-deadline-s 180 --final-deadline-s 30 \
      --request-timeout-s 3; then
      gate_rc=0
    else
      gate_rc=$?
    fi
    if [[ "$gate_rc" -ne 0 ]]; then
      LIFECYCLE_GATE_RESULT="FAIL"
      RUNNER_CLEANUP_TRIGGER="PERSISTENT_LIFECYCLE_GATE_FAILED"
      record_runner_event lifecycle_gate_failed "$gate_rc"
      timeout 3 python3 "$(dirname "$0")/lifecycle_gate_result.py" diagnose \
        "$OUTPUT_DIRECTORY/persistent_lifecycle_gate_summary.json" --run-id "$RUN_ID" \
        --output "$OUTPUT_DIRECTORY/nav2_startup_failure.json" || echo "NAV2_DIAGNOSTIC_UNAVAILABLE" >&2
      exit "$gate_rc"
    fi
    validation_output="$OUTPUT_DIRECTORY/persistent_lifecycle_gate_validation.json"
    if python3 "$(dirname "$0")/lifecycle_gate_result.py" validate \
      "$OUTPUT_DIRECTORY/persistent_lifecycle_gate_summary.json" --run-id "$RUN_ID" --output "$validation_output"; then
      validation_rc=0
    else
      validation_rc=$?
    fi
    if [[ "$validation_rc" -ne 0 ]]; then
      LIFECYCLE_GATE_RESULT="INVALID"
      LIFECYCLE_STATE_SOURCE="PERSISTENT_GET_STATE"
      RUNNER_CLEANUP_TRIGGER="PERSISTENT_GATE_RESULT_INVALID"
      record_runner_event persistent_gate_result_invalid "$validation_rc"
      exit "$validation_rc"
    fi
    FIRST_ALL_ACTIVE_WALL=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("first_all_active_wall_epoch_s") or "")' "$validation_output")
    FIRST_ALL_ACTIVE_MONOTONIC=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("first_all_active_monotonic_ns") or "")' "$validation_output")
    LIFECYCLE_GATE_RESULT="PASS"
    LIFECYCLE_STATE_SOURCE="PERSISTENT_GET_STATE"
    run_final_lifecycle_assertion persistent "$validation_output" || {
      LIFECYCLE_GATE_RESULT="INVALID"
      RUNNER_CLEANUP_TRIGGER="PERSISTENT_GATE_RESULT_INVALID"
      record_runner_event persistent_gate_result_invalid 1
      exit 1
    }
  else
  readiness_deadline=$(( $(date +%s) + 180 ))
  LIFECYCLE_DEADLINE_EPOCH="$readiness_deadline"
  initial_iteration=0
  while (( $(date +%s) < readiness_deadline )); do
    # launch.sh may hand its process group to ros2 launch and exit while the
    # benchmark children remain healthy. Treat the group as authoritative.
    if ! kill -0 "$BENCHMARK_PID" 2>/dev/null && \
       { [[ -z "$benchmark_pgid" ]] || ! pgrep -g "$benchmark_pgid" >/dev/null 2>&1; }; then
      RUNNER_CLEANUP_TRIGGER="BENCHMARK_EXIT_BEFORE_READINESS"
      record_runner_event benchmark_exited 1
      echo "benchmark exited before readiness" >&2
      exit 1
    fi
    run_lifecycle_query /planner_server 2 NAV2_INITIAL_WAIT "$initial_iteration" planner
    run_lifecycle_query /controller_server 2 NAV2_INITIAL_WAIT "$initial_iteration" controller
    run_lifecycle_query /bt_navigator 2 NAV2_INITIAL_WAIT "$initial_iteration" navigator
    planner_state="$planner_state"; PLANNER_STATE_RAW="$planner_state"
    controller_state="$controller_state"; CONTROLLER_STATE_RAW="$controller_state"
    navigator_state="$navigator_state"; NAVIGATOR_STATE_RAW="$navigator_state"
    if grep -Eq '^active([[:space:]]|\[)' <<<"$planner_state" && grep -Eq '^active([[:space:]]|\[)' <<<"$controller_state" && grep -Eq '^active([[:space:]]|\[)' <<<"$navigator_state"; then
      if [[ -z "$FIRST_ALL_ACTIVE_MONOTONIC" ]]; then
        FIRST_ALL_ACTIVE_MONOTONIC=$(monotonic_ns)
        FIRST_ALL_ACTIVE_WALL=$(date +%s.%N)
      fi
      break
    fi
    initial_iteration=$((initial_iteration + 1))
    sleep 1
  done
  fi
  if [[ "$LIFECYCLE_GATE_MODE" == cli ]]; then
  final_readiness_deadline=$(( $(date +%s) + 30 ))
  LIFECYCLE_DEADLINE_EPOCH="$final_readiness_deadline"
  final_iteration=0
  while (( $(date +%s) < final_readiness_deadline )); do
    run_lifecycle_query /planner_server 3 NAV2_FINAL_CONFIRMATION "$final_iteration" planner
    run_lifecycle_query /controller_server 3 NAV2_FINAL_CONFIRMATION "$final_iteration" controller
    run_lifecycle_query /bt_navigator 3 NAV2_FINAL_CONFIRMATION "$final_iteration" navigator
    planner_state="$planner_state"; PLANNER_STATE_RAW="$planner_state"
    controller_state="$controller_state"; CONTROLLER_STATE_RAW="$controller_state"
    navigator_state="$navigator_state"; NAVIGATOR_STATE_RAW="$navigator_state"
    if grep -Eq '^active([[:space:]]|\[)' <<<"$planner_state" && \
       grep -Eq '^active([[:space:]]|\[)' <<<"$controller_state" && \
       grep -Eq '^active([[:space:]]|\[)' <<<"$navigator_state"; then
      if [[ -z "$FIRST_ALL_ACTIVE_MONOTONIC" ]]; then
        FIRST_ALL_ACTIVE_MONOTONIC=$(monotonic_ns)
        FIRST_ALL_ACTIVE_WALL=$(date +%s.%N)
      fi
      break
    fi
    final_iteration=$((final_iteration + 1))
    sleep 1
  done
  else
    # Persistent mode has already populated these fields from the validated
    # final GetState round.  Do not synthesize CLI-compatible text here.
    :
  fi
  python3 - "$OUTPUT_DIRECTORY/nav2_lifecycle_summary.json" "$RUN_ID" \
    "$BENCHMARK_STARTED_MONOTONIC" "$BENCHMARK_STARTED_WALL" \
    "$FIRST_ALL_ACTIVE_MONOTONIC" "$FIRST_ALL_ACTIVE_WALL" <<'PY' 2>/dev/null || true
import json, sys, time
path, run_id, started_mono, started_wall, active_mono, active_wall = sys.argv[1:]
def val(v, integer=False):
    if not v: return None
    try: return int(v) if integer else float(v)
    except ValueError: return None
data = {
    "schema": "tag_ch2_nav2_lifecycle_summary_v1",
    "run_id": run_id,
    "benchmark_started_monotonic_ns": val(started_mono, True),
    "benchmark_started_wall_epoch_s": val(started_wall),
    "first_all_active_monotonic_ns": val(active_mono, True),
    "first_all_active_wall_epoch_s": val(active_wall),
    "recorded_wall_epoch_s": time.time(),
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, sort_keys=True, indent=2); f.write("\n")
PY
  RUNNER_STAGE="NAV2_FINAL_LIFECYCLE_ASSERTIONS"
  record_runner_event lifecycle_final_observation 0
  RUNNER_CLEANUP_TRIGGER="LIFECYCLE_FINAL_ASSERTION"
  if [[ "$LIFECYCLE_GATE_MODE" == cli ]]; then
    if ! run_final_lifecycle_assertion cli "$planner_state" "$controller_state" "$navigator_state"; then
      record_runner_event lifecycle_final_failed 1
      exit 1
    fi
  else
    # Persistent mode was semantically validated from the final GetState
    # round above.  It must not be reinterpreted by the CLI text matcher.
    run_final_lifecycle_assertion persistent "$validation_output" || {
      record_runner_event lifecycle_final_failed 1
      exit 1
    }
  fi
  RUNNER_CLEANUP_TRIGGER="NONE"
  record_runner_event lifecycle_final_pass 0
  RUNNER_STAGE="ENVIRONMENT_READINESS"
  python3 "$(dirname "$0")/e1_runtime_readiness.py" \
    --output "$OUTPUT_DIRECTORY/environment_readiness.json" --timeout-s 180 \
    --stable-output "$OUTPUT_DIRECTORY/environment_readiness_stable.json"
fi

# The benchmark must provide only Gazebo/SLAM/Nav2.  Refuse to continue if it
# already started an Explorer, before launching the E1-owned instance.
if [[ "$START_BENCHMARK" == true ]]; then
  write_frontier_process_inventory
  nodes=$(count_frontier_nodes)
  processes=$(count_frontier_processes)
  if [[ "$nodes" -ne 0 || "$processes" -ne 0 ]]; then
    echo "benchmark started an unexpected frontier_explorer; nodes=$nodes processes=$processes" >&2
    exit 1
  fi
fi

if [[ "$SKIP_TAG_CH2" != true ]]; then
  launch_args=(required_source_revision:="$SOURCE_REVISION" output_directory:="$OUTPUT_DIRECTORY")
  if [[ "$ALGORITHM_ID" == FULL_PLANCOST_DP_V1 || "$ALGORITHM_ID" == FULL_PLANCOST_DA_V1 || "$ALGORITHM_ID" == FULL_PLANCOST_DIRECTION_V1 || "$ALGORITHM_ID" == FULL_PLANCOST_DA_DIRECTION_V1 ]]; then
    launch_args+=(tag_ch2_selection_strategy:="$ALGORITHM_ID")
    launch_args+=(distance_weight:=1.0 sensor_range_m:=0.0 gain_exponent:=0.0)
    launch_args+=(candidate_gain_exponent:="$CANDIDATE_GAIN_EXPONENT")
    launch_args+=(relative_cost_slack:=0.1 orientation_weight:=0.2)
    if [[ -n "${TAG_CH2_V641_REFERENCE:-}" ]]; then
      [[ "$ENGINEERING_PILOT" == true && -z "$FORMAL_SLOT" && "$PLANNING_HORIZON_OVERRIDE" == 4 &&
         "$ALGORITHM_ID" == FULL_PLANCOST_DA_DIRECTION_V1 ]] || exit 78
      launch_args+=(path_tangent:=true reverse_guard:=true)
    fi
    launch_args+=(full_plancost_episode_query_budget:="$MAX_PLANNER_SUBMISSIONS" full_plancost_max_decision_requests:=150)
  fi
  [[ "$LIGHTWEIGHT_RAW_COST_CURRENCY_ENABLED" == true ]] && launch_args+=(lightweight_raw_cost_currency_enabled:=true)
  [[ "$ENABLE_RAW_COSTMAP_PAIR_OBSERVABILITY" == true ]] && launch_args+=(raw_costmap_pair_observability_enabled:=true)
  [[ -n "$QUERY_BUDGET_OVERRIDE" ]] && launch_args+=(query_budget:="$QUERY_BUDGET_OVERRIDE")
  [[ -n "$PLANNING_HORIZON_OVERRIDE" ]] && launch_args+=(planning_horizon:="$PLANNING_HORIZON_OVERRIDE")
  [[ -n "$MAX_CANDIDATES_OVERRIDE" ]] && launch_args+=(max_candidates:="$MAX_CANDIDATES_OVERRIDE")
  [[ -n "$EPISODE_QUERY_BUDGET_OVERRIDE" ]] && launch_args+=(episode_query_budget:="$EPISODE_QUERY_BUDGET_OVERRIDE")
  [[ -n "$DP_BUDGET_OVERRIDE" ]] && launch_args+=(dp_budget:="$DP_BUDGET_OVERRIDE")
  [[ -n "$PHASE1_ALPHA_OVERRIDE" ]] && launch_args+=(phase1_alpha:="$PHASE1_ALPHA_OVERRIDE")
  setsid ros2 launch tag_ch2_ros_adapter tag_ch2_online_decision.launch.py "${launch_args[@]}" \
    >"$OUTPUT_DIRECTORY/tag_ch2_online.log" 2>&1 &
  ONLINE_PID=$!
  python3 "$(dirname "$0")/runtime_guards.py" capture-pid "$ONLINE_PID" --process-group \
    --output "$OUTPUT_DIRECTORY/tag_ch2_launch_identity.json"
fi
setsid ros2 launch frontier_exploration_ros2 frontier_explorer.launch.py \
  params_file:="$PARAMS_FILE" use_sim_time:=true autostart:=false \
  ours_endgame_policy_mode:="$OURS_ENDGAME_POLICY_MODE" \
  ours_endgame_evidence_directory:="$OUTPUT_DIRECTORY" \
  episode_boundary_observation_enabled:=true \
  episode_boundary_episode_id:="${RUN_ID}" \
  episode_boundary_event_topic:=/explore/episode_boundary_event \
  >"$OUTPUT_DIRECTORY/frontier_explorer.log" 2>&1 &
EXPLORER_PID=$!
python3 "$(dirname "$0")/runtime_guards.py" capture-pid "$EXPLORER_PID" --process-group \
  --output "$OUTPUT_DIRECTORY/explorer_launch_identity.json"

for _ in $(seq 1 120); do
  node_count=$(timeout 10 ros2 node list 2>/dev/null | awk '$1 == "/frontier_explorer" {count++} END {print count+0}')
  online_count=$(timeout 10 ros2 node list 2>/dev/null | awk '$1 == "/tag_ch2_online_decision_node" {count++} END {print count+0}')
  gate_args=(--explorer-count "$node_count" --online-count "$online_count")
  [[ "$SKIP_TAG_CH2" == true ]] && gate_args+=(--skip-tag-ch2)
  if python3 "$(dirname "$0")/node_gate.py" "${gate_args[@]}"; then break; fi
  sleep 1
done
node_count=$(timeout 10 ros2 node list 2>/dev/null | awk '$1 == "/frontier_explorer" {count++} END {print count+0}')
[[ "$node_count" -eq 1 ]] || { echo "expected exactly one /frontier_explorer, got $node_count" >&2; exit 1; }
online_count=$(timeout 10 ros2 node list 2>/dev/null | awk '$1 == "/tag_ch2_online_decision_node" {count++} END {print count+0}')
gate_args=(--explorer-count "$node_count" --online-count "$online_count")
[[ "$SKIP_TAG_CH2" == true ]] && gate_args+=(--skip-tag-ch2)
python3 "$(dirname "$0")/node_gate.py" "${gate_args[@]}" || { echo "node uniqueness gate failed: explorer=$node_count tag_ch2=$online_count skip=$SKIP_TAG_CH2" >&2; exit 1; }
require_unique_frontier
mkdir -p "$OUTPUT_DIRECTORY/metrics"
setsid python3 "$(dirname "$0")/../e2/collect_episode_metrics.py" --output "$OUTPUT_DIRECTORY/metrics" \
  --episode-id "$RUN_ID" \
  --ready-file "$OUTPUT_DIRECTORY/metrics/collector_ready.json" \
  >"$OUTPUT_DIRECTORY/metrics_collector.log" 2>&1 &
METRICS_PID=$!
python3 "$(dirname "$0")/runtime_guards.py" capture-pid "$METRICS_PID" --process-group \
  --output "$OUTPUT_DIRECTORY/metrics_collector_identity.json"
collector_ready=false
for _ in $(seq 1 30); do
  if ! kill -0 "$METRICS_PID" 2>/dev/null; then
    echo "METRICS_COLLECTOR_NOT_READY: process exited" >&2
    exit 1
  fi
  event_info=$(timeout 5 ros2 topic info /explore/episode_boundary_event 2>/dev/null || true)
  ready_file="$OUTPUT_DIRECTORY/metrics/collector_ready.json"
  ready_ok=false
  if [[ -f "$ready_file" ]]; then
    ready_ok=$(python3 - "$ready_file" "$RUN_ID" "$METRICS_PID" "$REQUIRE_FULL_MAP_TF_COLLECTOR" <<'PY'
import json, os, sys, time
try:
    p = json.load(open(sys.argv[1]))
    pid = int(sys.argv[3]); alive = False
    try: os.kill(pid, 0); alive = True
    except OSError: pass
    age_ok = all(isinstance(p.get(k), int) and (time.monotonic_ns() - p[k]) <= 5_000_000_000 for k in ("last_valid_clock_receive_monotonic_ns", "last_valid_odom_receive_monotonic_ns"))
    start_ticks = int(open(f"/proc/{pid}/stat").read().split()[21]) if alive else None
    identity_ok = alive and p.get("pid") == pid and p.get("process_start_ticks") == start_ticks
    required=["event_subscription_ready", "sim_clock_ready", "odometry_ready", "episode_identity_ready"]
    if sys.argv[4] == 'true': required += ['map_ready', 'numeric_tf_ready']
    print(str(identity_ok and age_ok and all(p.get(k) is True for k in required) and p.get("ready") is True and p.get("episode_id") == sys.argv[2]).lower())
except Exception:
    print("false")
PY
)
  fi
  if grep -Eq "Subscription count: [1-9][0-9]*" <<<"$event_info" && [[ "$ready_ok" == true ]]; then
    collector_ready=true
    break
  fi
  sleep 1
done
if [[ "$collector_ready" != true ]]; then
  echo "METRICS_COLLECTOR_NOT_READY: episode boundary subscriber unavailable" >&2
  exit 1
fi
if [[ "$ENABLE_NAV_STALL_OBSERVER" == true ]]; then
  RUNNER_STAGE="NAV_STALL_OBSERVER_START"
  observer_output="$OUTPUT_DIRECTORY/nav_diagnostic"
  mkdir -p "$observer_output"
  observer_config="$NAV_STALL_OBSERVER_CONFIG"
  setsid python3 "$(dirname "$0")/../e2/nav_stall_observer.py" \
    --output "$observer_output" --run-id "$RUN_ID" --episode-id "$RUN_ID" \
    --config "$observer_config" --source-revision "$algorithm_revision" \
    >"$OUTPUT_DIRECTORY/nav_stall_observer.log" 2>&1 &
  OBSERVER_PID=$!
  OBSERVER_IDENTITY="$OUTPUT_DIRECTORY/nav_stall_observer_identity.json"
  python3 "$(dirname "$0")/runtime_guards.py" capture-pid "$OBSERVER_PID" --process-group --output "$OBSERVER_IDENTITY"
  observer_ready=false
  observer_ready_deadline=$(( $(date +%s) + 30 ))
  while (( $(date +%s) < observer_ready_deadline )); do
    if ! kill -0 "$OBSERVER_PID" 2>/dev/null; then
      echo "NAV_STALL_OBSERVER_NOT_READY: process exited" >&2
      exit 1
    fi
    if [[ -f "$observer_output/observer_ready.json" ]]; then
      observer_ready=$(python3 - "$observer_output/observer_ready.json" "$RUN_ID" "$OBSERVER_PID" <<'PY'
import json, os, sys
try:
    p=json.load(open(sys.argv[1])); pid=int(sys.argv[3]); alive=True
    try: os.kill(pid,0)
    except OSError: alive=False
    start=int(open(f"/proc/{pid}/stat").read().split()[21]) if alive else None
    fresh=lambda k: isinstance(p.get(k),int) and __import__('time').monotonic_ns()-p[k] <= 5_000_000_000
    ok=alive and p.get('pid')==pid and p.get('process_start_ticks')==start and p.get('run_id')==sys.argv[2] and p.get('episode_id')==sys.argv[2] and p.get('ready') is True and p.get('subscriptions_created') is True and p.get('clock_ready') is True and p.get('odometry_ready') is True and fresh('last_valid_clock_receive_monotonic_ns') and fresh('last_valid_odom_receive_monotonic_ns')
    print(str(ok).lower())
except Exception: print('false')
PY
)
    fi
    [[ "$observer_ready" == true ]] && break
    sleep 1
  done
  if [[ "$observer_ready" != true ]]; then
    echo "NAV_STALL_OBSERVER_NOT_READY: clock/odometry readiness timeout" >&2
    exit 1
  fi
  python3 - "$OUTPUT_DIRECTORY/nav_stall_observer_runtime.json" "$OBSERVER_IDENTITY" "$observer_output/observer_ready.json" "$RUN_ID" <<'PY'
import json, pathlib, sys
identity=json.loads(pathlib.Path(sys.argv[2]).read_text())
ready=json.loads(pathlib.Path(sys.argv[3]).read_text())
pathlib.Path(sys.argv[1]).write_text(json.dumps({
    "schema":"tag_ch2_nav_stall_observer_runtime_v2",
    "run_id":sys.argv[4], "episode_id":sys.argv[4], "enabled":True,
    "pid":identity.get("pid"), "process_start_ticks":identity.get("start_ticks"),
    "process_group":identity.get("pgid"), "ready":ready.get("ready"),
    "subscription_count":ready.get("subscription_count"), "topics":ready.get("topics"),
    "source_revision":ready.get("source_revision"), "status":"READY"
}, indent=2, sort_keys=True)+"\n")
PY
fi
python3 "$(dirname "$0")/runtime_guards.py" capture-process \
  --basename frontier_explorer --role explorer --manifest "$DEPLOYMENT_MANIFEST" \
  --algorithm-sha "$algorithm_revision" --explorer-sha "$actual_source_revision" \
  --output "$OUTPUT_DIRECTORY/explorer_process_identity.json"
if [[ "$SKIP_TAG_CH2" != true ]]; then
  python3 "$(dirname "$0")/runtime_guards.py" capture-process \
    --basename tag_ch2_online_decision_node --role tag_ch2 --manifest "$DEPLOYMENT_MANIFEST" \
    --algorithm-sha "$algorithm_revision" --explorer-sha "$actual_source_revision" \
    --output "$OUTPUT_DIRECTORY/tag_ch2_process_identity.json"
fi
require_control_service
if [[ "$SKIP_TAG_CH2" != true ]]; then
  if ! run_prestart_topic_checks; then
    echo "PRESTART_TOPIC_CHECK_GATE_FAILED: Explorer Start is forbidden" >&2
    exit 1
  fi
fi
if ! run_prestart_parameter_gate; then
  echo "PRESTART_PARAMETER_GATE_FAILED: Explorer Start is forbidden" >&2
  exit 1
fi
# Calibration and every real Bookstore readiness/run use the same actual
# Gazebo readback gate.  Preflight exits above and therefore never requires
# Gazebo.  The readback must complete before the only Explorer Start request.
if [[ "$CALIBRATION_ONLY" == true || "$START_BENCHMARK" == true ]]; then
  pose_world=default
  [[ "$SCENE" != corridor ]] || pose_world=corridor
  RUNNER_STAGE="GAZEBO_ENTITY_POSE_READBACK"
  if ! python3 "$(dirname "$0")/../e2/read_gazebo_entity_pose.py" \
      --scene "$SCENE" \
      --starts "$(dirname "$0")/../e2/config/${SCENE}_multistart_starts.json" \
      --start "$START_NAME" --start-alias "$START_ALIAS" --world "$pose_world" --entity mogi_bot \
      --episode-id "$RUN_ID" --algorithm-sha "$algorithm_revision" --scene-sha "$SCENE_SHA" \
      --output "$OUTPUT_DIRECTORY/gazebo_initial_entity_pose.json" \
      >"$OUTPUT_DIRECTORY/gazebo_initial_entity_pose.log" 2>&1; then
    echo GAZEBO_ENTITY_POSE_NOT_VERIFIED_BEFORE_START >&2
    exit 78
  fi
fi
if "$START_BENCHMARK"; then
  python3 "$(dirname "$0")/readiness_responses.py" "$OUTPUT_DIRECTORY" --before-start
fi
if "$READINESS_ONLY"; then
START_REQUEST_STATE="NOT_SENT"
exit 0
fi
if [[ -n "$FORMAL_SLOT" || -n "${TAG_CH2_V641_REFERENCE:-}" ]]; then
  python3 -m scripts.e2.formal_seed "${FORMAL_SLOT:-$TAG_CH2_V641_REFERENCE}" "$OUTPUT_DIRECTORY" \
    >"$OUTPUT_DIRECTORY/gazebo_seed_check.json" || { echo FORMAL_SEED_UNVERIFIED >&2; exit 78; }
fi
START_REQUEST_STATE="SEND_ATTEMPTED"
if control_request START >"$OUTPUT_DIRECTORY/explorer_start.log" 2>&1; then
  START_REQUEST_STATE="SENT_CONFIRMED"
else
  echo "Explorer Start request delivery is uncertain" >&2
  exit 1
fi
python3 "$(dirname "$0")/monitor_e1_runtime.py" \
  --evidence-root "$OUTPUT_DIRECTORY" --duration-s "$DURATION_S" --pid "$EXPLORER_PID" \
  --run-id "$RUN_ID" \
  --mode "$RUN_MODE" --max-decisions "$MAX_DECISIONS" \
  --max-planner-submissions "$MAX_PLANNER_SUBMISSIONS" --max-navigate-submissions "$MAX_NAVIGATE_SUBMISSIONS" \
  --output "$OUTPUT_DIRECTORY/decision_navigation_closure_summary.json" \
  >"$OUTPUT_DIRECTORY/runtime_monitor.log" 2>&1 || true
MONITOR_TERMINATION_REASON=$(python3 - "$OUTPUT_DIRECTORY/runtime_stop_trigger.json" <<'PY'
import json, sys
try:
    print(json.load(open(sys.argv[1])).get("reason", "NOT_VERIFIED"))
except (OSError, ValueError):
    print("NOT_VERIFIED")
PY
)
if [[ "$MONITOR_TERMINATION_REASON" == "EXPLORATION_RECOVERY_EXHAUSTED" ||
      "$MONITOR_TERMINATION_REASON" == "REDECISION_EXHAUSTED" ]]; then
  RUNNER_CLEANUP_TRIGGER="$MONITOR_TERMINATION_REASON"
fi
if [[ "$START_REQUEST_STATE" == "SENT_CONFIRMED" ]]; then
  if control_request STOP >"$OUTPUT_DIRECTORY/cleanup_stop.log" 2>&1; then
    CONTROL_STOP_RESULT="CONFIRMED"
  else
    CONTROL_STOP_RESULT="APPLICATION_STOP_UNCONFIRMED"
  fi
fi
if [[ "$RUNNER_CLEANUP_TRIGGER" == "EXPLORATION_RECOVERY_EXHAUSTED" ||
      "$RUNNER_CLEANUP_TRIGGER" == "REDECISION_EXHAUSTED" ]]; then
  exit 2
fi
