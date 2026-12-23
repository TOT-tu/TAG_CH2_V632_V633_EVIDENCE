#!/usr/bin/env bash
set -euo pipefail

# S1-only benchmark launcher.  It reuses the verified benchmark world and
# navigation stack, while making the spawn pose an explicit, hashed input.
# S0 continues to use the unchanged benchmark launch.sh.

BENCHMARK_ROOT="${TAG_CH2_BENCHMARK_ROOT:-/opt/benchmark_ws}"
if [[ $# -ne 5 ]]; then
  echo "Usage: $0 <bookstore|corridor> <x> <y> <z> <yaw>" >&2
  exit 2
fi
WORLD="$1"
SPAWN_X="$2"
SPAWN_Y="$3"
SPAWN_Z="$4"
SPAWN_YAW="$5"
if [[ "$WORLD" != "bookstore" && "$WORLD" != "corridor" ]]; then
  echo "Unknown S1 world: $WORLD" >&2
  exit 2
fi
WORLD_FILE="${BENCHMARK_ROOT}/simulation/worlds/${WORLD}/${WORLD}.world"
[[ -f "$WORLD_FILE" ]] || { echo "S1 world missing: $WORLD_FILE" >&2; exit 2; }

set +u
source /opt/ros/jazzy/setup.bash
source "${BENCHMARK_ROOT}/install/setup.bash"
set -u

declare -a NAV2_PATTERNS=(
  "nav2_lifecycle_manager/lifecycle_manager"
  "nav2_controller/controller_server"
  "nav2_planner/planner_server"
  "nav2_bt_navigator/bt_navigator"
  "nav2_waypoint_follower/waypoint_follower"
  "nav2_behaviors/behavior_server"
  "nav2_map_server/map_server"
  "nav2_amcl/amcl"
  "nav2_velocity_smoother/velocity_smoother"
  "nav2_collision_monitor/collision_monitor"
  "nav2_smoother/smoother_server"
)
OWNER_ID="${TAG_CH2_OWNER_ID:-}"
OWNERSHIP_FILE="${TAG_CH2_OWNERSHIP_FILE:-${TAG_CH2_ATTEMPT_ROOT:-/tmp}/benchmark_launcher_ownership.json}"
CONFLICT_FILE="${TAG_CH2_CONFLICT_FILE:-${TAG_CH2_ATTEMPT_ROOT:-/tmp}/benchmark_launcher_conflict.json}"
if [[ -z "$OWNER_ID" ]]; then
  echo "UNOWNED_PROCESS_CONFLICT: TAG_CH2_OWNER_ID is required" >&2
  exit 73
fi

proc_start_ticks() {
  local pid="$1"
  [[ -r "/proc/${pid}/stat" ]] || return 1
  awk '{print $22}' "/proc/${pid}/stat" 2>/dev/null
}

proc_owner_id() {
  local pid="$1"
  [[ -r "/proc/${pid}/environ" ]] || return 0
  tr '\0' '\n' < "/proc/${pid}/environ" 2>/dev/null |
    sed -n 's/^TAG_CH2_OWNER_ID=//p' | head -n 1
}

write_conflict() {
  local reason="$1" pids="$2"
  mkdir -p "$(dirname "$CONFLICT_FILE")"
  printf '{"status":"UNOWNED_PROCESS_CONFLICT","reason":"%s","owner_id":"%s","pids":"%s"}\n' \
    "$reason" "$OWNER_ID" "$pids" > "$CONFLICT_FILE"
}

check_process_ownership() {
  local pattern pid owner conflict_pids=""
  for pattern in "${NAV2_PATTERNS[@]}"; do
    while read -r pid; do
      [[ -n "$pid" && "$pid" != "$$" ]] || continue
      owner="$(proc_owner_id "$pid")"
      if [[ "$owner" != "$OWNER_ID" ]]; then
        conflict_pids+="${pid},"
      fi
    done < <(pgrep -f "$pattern" 2>/dev/null || true)
  done
  if [[ -n "$conflict_pids" ]]; then
    write_conflict "existing_navigation_process_has_no_matching_run_owner" "$conflict_pids"
    echo "UNOWNED_PROCESS_CONFLICT: ${conflict_pids}" >&2
    return 73
  fi
  return 0
}

record_owned_process() {
  local label="$1" pid="$2" pgid
  pgid="$(ps -o pgid= -p "$pid" | tr -d ' ' || true)"
  printf '{"label":"%s","pid":%s,"pgid":%s,"start_ticks":%s,"owner_id":"%s"}\n' \
    "$label" "$pid" "${pgid:-0}" "$(proc_start_ticks "$pid" || echo 0)" "$OWNER_ID" >> "$OWNERSHIP_FILE"
}
SPAWN_PID=""
NAV_PID=""
TRACKER_PID=""
S1_MODEL="mogi_bot.urdf"
S1_MODEL_OVERLAY_DIR=""
cleanup() {
  trap - EXIT INT TERM
  local cleanup_status="OWNED_PROCESS_CLEANUP_PASS"
  for pid in "$TRACKER_PID" "$NAV_PID" "$SPAWN_PID"; do
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill -TERM "$pid" 2>/dev/null || cleanup_status="OWNED_PROCESS_CLEANUP_FAILED"
    fi
  done
  sleep 1
  for pid in "$TRACKER_PID" "$NAV_PID" "$SPAWN_PID"; do
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill -KILL "$pid" 2>/dev/null || cleanup_status="OWNED_PROCESS_CLEANUP_FAILED"
    fi
  done
  mkdir -p "$(dirname "$OWNERSHIP_FILE")"
  printf '{"status":"%s","owner_id":"%s"}\n' "$cleanup_status" "$OWNER_ID" >> "$OWNERSHIP_FILE"
}
trap cleanup EXIT INT TERM
mkdir -p "$(dirname "$OWNERSHIP_FILE")"
: > "$OWNERSHIP_FILE"
check_process_ownership

if [[ "${TAG_CH2_S1_CPU_LIDAR:-0}" == "1" ]]; then
  # The verified image's gpu_lidar publishes, but the Bookstore render path
  # returns all-nonfinite ranges after its drawable fails.  Use the same robot
  # description and sensor geometry with Gazebo's CPU lidar implementation;
  # the bridge remains the unchanged LaserScan topic/type contract.
  S1_MODEL_OVERLAY_DIR="$(mktemp -d /tmp/tag_ch2_s1_cpu_lidar.XXXXXX)"
  BME_SHARE="$(ros2 pkg prefix bme_ros2_navigation)/share/bme_ros2_navigation"
  cp "${BME_SHARE}/urdf/mogi_bot.urdf" "${S1_MODEL_OVERLAY_DIR}/mogi_bot_s1_cpu_lidar.urdf"
  cp "${BME_SHARE}/urdf/mogi_bot.gazebo" "${S1_MODEL_OVERLAY_DIR}/mogi_bot_s1_cpu_lidar.gazebo"
  sed -i "s|\$(find bme_ros2_navigation)/urdf/mogi_bot.gazebo|${S1_MODEL_OVERLAY_DIR}/mogi_bot_s1_cpu_lidar.gazebo|" \
    "${S1_MODEL_OVERLAY_DIR}/mogi_bot_s1_cpu_lidar.urdf"
  sed -i 's/type="gpu_lidar"/type="lidar"/' \
    "${S1_MODEL_OVERLAY_DIR}/mogi_bot_s1_cpu_lidar.gazebo"
  printf '{"status":"PASS","sensor_type":"lidar","source_sensor_type":"gpu_lidar","model_sha256":"%s","gazebo_fragment_sha256":"%s"}\n' \
    "$(sha256sum "${S1_MODEL_OVERLAY_DIR}/mogi_bot_s1_cpu_lidar.urdf" | awk '{print $1}')" \
    "$(sha256sum "${S1_MODEL_OVERLAY_DIR}/mogi_bot_s1_cpu_lidar.gazebo" | awk '{print $1}')" \
    > "${TAG_CH2_ATTEMPT_ROOT:-/tmp}/s1_sensor_overlay_manifest.json"
  # spawn_robot.launch.py resolves model below the installed package's urdf
  # directory; this relative path resolves back to the container /tmp overlay
  # without changing the verified launch file.
  S1_MODEL="../../../../../../../${S1_MODEL_OVERLAY_DIR#/}/mogi_bot_s1_cpu_lidar.urdf"
fi

ros2 launch bme_ros2_navigation spawn_robot.launch.py \
  world:="$WORLD" model:="$S1_MODEL" x:="$SPAWN_X" y:="$SPAWN_Y" z:="$SPAWN_Z" yaw:="$SPAWN_YAW" &
SPAWN_PID=$!
record_owned_process "spawn_launch" "$SPAWN_PID"
echo "S1 spawn started pid=${SPAWN_PID} world=${WORLD} x=${SPAWN_X} y=${SPAWN_Y} z=${SPAWN_Z} yaw=${SPAWN_YAW}"
sleep 5
# RViz is not part of the S1 production data path.  In the Bookstore world,
# starting its second GL context races the Gazebo GPU LiDAR render context and
# can turn an otherwise publishing scan into an all-nonfinite scan.  Keep the
# Gazebo/SLAM/Nav2 chain unchanged while avoiding that unrelated visual client.
ros2 launch bme_ros2_navigation navigation_with_slam.launch.py rviz:=false &
NAV_PID=$!
record_owned_process "navigation_launch" "$NAV_PID"
TRACKER_PARAMS_FILE="${BENCHMARK_ROOT}/install/rviz_autonomous_exploration_benchmark/share/rviz_autonomous_exploration_benchmark/config/frontier_path_tracker.yaml"
if [[ ! -f "$TRACKER_PARAMS_FILE" ]]; then
  TRACKER_PARAMS_FILE="${BENCHMARK_ROOT}/rviz/src/frontier_path_tracker.yaml"
fi
ros2 run rviz_autonomous_exploration_benchmark frontier_path_tracker.py \
  --ros-args --params-file "$TRACKER_PARAMS_FILE" -p use_sim_time:=true &
TRACKER_PID=$!
record_owned_process "frontier_path_tracker" "$TRACKER_PID"
echo "S1 benchmark world/navigation/tracker running"
set +e
wait "$SPAWN_PID" "$NAV_PID" "$TRACKER_PID"
wait_status=$?
set -e
exit "$wait_status"
