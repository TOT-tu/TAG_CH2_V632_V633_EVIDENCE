#!/usr/bin/env bash
set -euo pipefail

# Runtime wrapper for this task's two bounded real stages.  It creates the
# deployment probe from commands executed in the actual container, reserves a
# unique identity, performs the no-ROS plan gate, and then delegates to the
# existing production C1 runner.  It does not start a second ROS stack.

MODE="${1:?bookstore-prestart, bookstore-full, or corridor-full}"
RUN_ID="${2:?run id}"
EPISODE_ID="${3:?episode id}"
ATTEMPT_ROOT="${4:?container-visible attempt root}"
SCENE="${5:?bookstore or corridor}"
ATTEMPT_PARENT="$(dirname "${ATTEMPT_ROOT}")"
RAW_ROOT="${TAG_CH2_RAW_ROOT:-/episode}"
ALG_ROOT="/workspace/tag_ch2_ws"
EXP_ROOT="/workspace/frontier_exploration_ros2"
BUILD_ROOT="${TAG_CH2_RUNTIME_BUILD_ROOT:-/runtime_build}"
CONFIG="${TAG_CH2_CAPTURE_CONFIG:-${ALG_ROOT}/scripts/experiment1/config/experiment1_s1_staged_capture_v1.json}"
EXPLORER="${BUILD_ROOT}/explorer_install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer"
CONTROL="${BUILD_ROOT}/explorer_install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_exploration_ctl"
EXPORTER="${BUILD_ROOT}/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_fixed_problem_exporter"
PARAMS="${BUILD_ROOT}/explorer_install/frontier_exploration_ros2/share/frontier_exploration_ros2/config/params.yaml"
LAUNCH="${TAG_CH2_BENCHMARK_LAUNCH_SCRIPT:-${ALG_ROOT}/scripts/experiment1/verified_bookstore_benchmark_launch.sh}"
WORLD="/opt/benchmark_ws/simulation/worlds/${SCENE}/${SCENE}.world"
IDENTITY_DIR="${ATTEMPT_PARENT}/identity"
PLAN="${IDENTITY_DIR}/plan_preflight.json"
IDENTITY="${IDENTITY_DIR}/experiment1_runtime_identity.json"
PROBE="${IDENTITY_DIR}/deployment_probe.json"
REGISTRY="${IDENTITY_DIR}/run_identity_registry.json"

mkdir -p "${IDENTITY_DIR}" "${ATTEMPT_PARENT}"
ALG_SHA="$(git -C "${ALG_ROOT}" rev-parse HEAD)"
EXP_SHA="$(git -C "${EXP_ROOT}" rev-parse HEAD)"
IMAGE_ID="${TAG_CH2_IMAGE_ID:?TAG_CH2_IMAGE_ID is required}"
ACTUAL_RMW="$(python3 -c 'from rclpy.utilities import get_rmw_implementation_identifier; print(get_rmw_implementation_identifier())')"
ALG_SHA="$ALG_SHA" EXP_SHA="$EXP_SHA" IMAGE_ID="$IMAGE_ID" ACTUAL_RMW="$ACTUAL_RMW" PROBE="$PROBE" \
python3 -c 'import json,os; json.dump({"schema":"tag_ch2_deployment_probe_v1","evidence_type":"REAL_DEPLOYMENT_PROBE","image_id":os.environ["IMAGE_ID"],"actual_rmw":os.environ["ACTUAL_RMW"],"algorithm_git_sha":os.environ["ALG_SHA"],"explorer_git_sha":os.environ["EXP_SHA"]},open(os.environ["PROBE"],"w"),indent=2); open(os.environ["PROBE"],"a").write("\n")'

if [[ "${TAG_CH2_S1_V2:-0}" != "1" ]]; then
python3 "${ALG_ROOT}/scripts/c4/check_and_reserve_run_identity.py" \
  --run-id "${RUN_ID}" --episode-id "${EPISODE_ID}" \
  --output "${IDENTITY_DIR}/run_identity.json" --registry "${REGISTRY}"
fi

EXECUTION_ARGS=(--plan-real-execution)
if [[ "${TAG_CH2_S1_V2:-0}" == "1" && "${TAG_CH2_PLAN_ONLY:-0}" != "1" ]]; then
  if [[ "$SCENE" == "bookstore" && "$MODE" =~ ^bookstore-(full|prestart|baseline-s0|historical-s1)$ ]]; then
    :
  elif [[ "$MODE" == "corridor-full" && "$SCENE" == "corridor" ]]; then
    :
  else
    echo "RUNTIME_MODE_INVALID" >&2
    exit 2
  fi
  EXECUTION_ARGS=(--real-execution-authorized --attempt-root "$ATTEMPT_ROOT"
                  --reservation-root "$IDENTITY_DIR/reservation" --run-identity-registry "$REGISTRY")
fi

python3 "${ALG_ROOT}/scripts/experiment1/experiment1_real_runner.py" \
  --config "${CONFIG}" --scene "${SCENE}" "${EXECUTION_ARGS[@]}" --output "${PLAN}" \
  --run-id "${RUN_ID}" --episode-id "${EPISODE_ID}" \
  --explorer-executable "${EXPLORER}" --control-executable "${CONTROL}" \
  --exporter-binary "${EXPORTER}" --explorer-source-root "${EXP_ROOT}" \
  --explorer-params-file "${PARAMS}" --benchmark-launch-script "${LAUNCH}" \
  --world-file "${WORLD}" --deployment-probe "${PROBE}" \
  --expected-algorithm-git-sha "${ALG_SHA}" --expected-image-id "${IMAGE_ID}" \
  --expected-actual-rmw "${ACTUAL_RMW}" \
  --expected-explorer-binary-sha "${TAG_CH2_EXPLORER_BINARY_SHA:?}" \
  --expected-control-binary-sha "${TAG_CH2_CONTROL_BINARY_SHA:?}" \
  --expected-exporter-binary-sha "${TAG_CH2_EXPORTER_BINARY_SHA:?}" \
  --expected-explorer-params-sha "${TAG_CH2_EXPLORER_PARAMS_SHA:?}"
if [[ "${TAG_CH2_S1_V2:-0}" == "1" ]]; then
  exit 0
fi
PLAN="${PLAN}" IDENTITY="${IDENTITY}" python3 -c 'import json,os; x=json.load(open(os.environ["PLAN"])); json.dump(x["identity"],open(os.environ["IDENTITY"],"w"),indent=2); open(os.environ["IDENTITY"],"a").write("\n")'

ARGS=(
  --experiment1-mode --s1-staged-mode
  --attempt-root "${ATTEMPT_ROOT}" --run-id "${RUN_ID}" --episode-id "${EPISODE_ID}" --scene "${SCENE}"
  --explorer-executable "${EXPLORER}" --control-executable "${CONTROL}"
  --explorer-params-file "${PARAMS}" --validator "${ALG_ROOT}/scripts/verification/validate_c1_problem.py"
  --benchmark-launch-script "${LAUNCH}" --capture-duration-s 900 --max-navigate-goals 30
  --max-exported-problems 24 --max-candidates 12 --readiness-timeout-s 180
  --configured-planning-horizon 8 --capture-configuration "${CONFIG}"
  --capture-configuration-id dfd185d7db609213cdfc98cfe5c17d770a262eb57c1292554f51d4bf2ae9dc61
  --experiment1-runtime-identity "${IDENTITY}"
  --expected-explorer-revision "${EXP_SHA}"
  --selection-protocol-id EARLIEST_ELIGIBLE_DISTINCT_BATCH_PER_COMPLETE_EVENT_STAGE
)
if [[ "${MODE}" == "bookstore-prestart" || "${MODE}" == "bookstore-baseline-s0" || "${MODE}" == "bookstore-historical-s1" || "${MODE}" == "bookstore-r1-prestart" ]]; then
  [[ "${SCENE}" == "bookstore" ]] || { echo "PRESTART_SCENE_INVALID" >&2; exit 2; }
  ARGS+=(--prestart-recovery-only)
elif [[ "${MODE}" == "bookstore-full" && "${SCENE}" == "bookstore" ]]; then
  :
elif [[ "${MODE}" == "corridor-full" && "${SCENE}" == "corridor" ]]; then
  :
else
  echo "RUNTIME_MODE_INVALID" >&2
  exit 2
fi
exec python3 "${ALG_ROOT}/scripts/c3/run_c4_1_c1_real_capture.py" "${ARGS[@]}"
