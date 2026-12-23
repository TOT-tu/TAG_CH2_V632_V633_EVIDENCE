#!/usr/bin/env bash
# Host wrapper; all ROS behavior uses the existing Capture -> E2 -> E1 chain.
set -euo pipefail
mode=${1:?--preflight or --real-execution-authorized}
deployment=${2:?absolute Debug validation workspace}
evidence=${3:?new absolute evidence root}
run_id=${4:?unique numeric run identity}
[[ "$mode" == --preflight || "$mode" == --real-execution-authorized ]]
[[ "$deployment" = /* && "$evidence" = /* && ! -e "$evidence" && "$run_id" =~ ^[1-9][0-9]*$ ]]
repo=$(git rev-parse --show-toplevel)
explorer=/home/robot/frontier_exploration_ros2
algorithm_sha=$(git rev-parse HEAD)
explorer_sha=$(git -C "$explorer" rev-parse HEAD)
image=autonomous-exploration-benchmark:jazzy-harmonic
image_id=$(docker image inspect "$image" --format '{{.Id}}')
[[ "$image_id" == sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59 ]]
[[ -f "$deployment/deployment_manifest.json" ]]
mkdir -p "$(dirname "$evidence")"
python3 scripts/c4/check_and_reserve_run_identity.py --run-id "$run_id" \
  --episode-id "LIGHTWEIGHT_BOOKSTORE_$run_id" --output "$evidence" >"$evidence.identity.json"
if [[ "$mode" == --real-execution-authorized ]]; then
  DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority xdpyinfo >/dev/null
  [[ -z "$(docker ps --format '{{.Names}}' | grep -E 'tag_ch2.*(pilot|runtime)' || true)" ]]
fi
container="tag_ch2_lightweight_${run_id}"
docker create --name "$container" --runtime runc --network bridge --shm-size 1g \
  -v "$repo:/workspace/tag_ch2_ws:ro" -v "$explorer:/workspace/frontier_exploration_ros2:ro" \
  -v "$deployment:/validation:ro" -v "$(dirname "$evidence"):/evidence_parent:rw" \
  -v /tmp/.X11-unix:/tmp/.X11-unix:rw \
  -v /run/user/1000/gdm/Xauthority:/tmp/c1_xauth:ro \
  -e DISPLAY=:0 -e XAUTHORITY=/tmp/c1_xauth -e ROS_DOMAIN_ID=223 -e ROS_LOCALHOST_ONLY=0 \
  -e LIBGL_ALWAYS_SOFTWARE=0 -e QT_X11_NO_MITSHM=1 -e NVIDIA_DRIVER_CAPABILITIES=all \
  -e TAG_CH2_OVERLAY=/validation -e TAG_CH2_IMAGE_ID="$image_id" \
  -e TAG_CH2_ALGORITHM_RUNTIME_SHA="$algorithm_sha" -e TAG_CH2_EXPLORER_RUNTIME_SHA="$explorer_sha" \
  -e TAG_CH2_EVIDENCE_OWNER_UID="$(id -u)" -e TAG_CH2_EVIDENCE_OWNER_GID="$(id -g)" \
  -e GIT_CONFIG_COUNT=2 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws \
  -e GIT_CONFIG_KEY_1=safe.directory -e GIT_CONFIG_VALUE_1=/workspace/frontier_exploration_ros2 \
  "$image" bash -lc '
    set -eo pipefail
    source /opt/ros/jazzy/setup.bash
    source /opt/benchmark_ws/install/setup.bash
    source /validation/install/setup.bash
    cd /workspace/tag_ch2_ws
    if [[ "$1" == --real-execution-authorized ]]; then glxinfo -B; fi
    exec python3 scripts/e2/capture_e2_runner.py --run-id "$3" --require-runtime-fingerprint \
      --evidence-root "/evidence_parent/$2" -- bash scripts/e2/run_e2_experiment.sh "$1" \
      --diagnostic-only --diagnostic-max-navigate-submissions 100 \
      --algorithm-id TWO_STAGE_OURS_ONLINE --episode-id "LIGHTWEIGHT_BOOKSTORE_$3" \
      --output "/evidence_parent/$2/episode" --configuration scripts/e2/e2_pilot_configuration.json \
      --scene bookstore --source-revision "$TAG_CH2_EXPLORER_RUNTIME_SHA" \
      --deployment-manifest /validation/deployment_manifest.json --lifecycle-gate-mode persistent \
      --enable-lightweight-raw-cost-currency --enable-nav-stall-observer \
      --nav-stall-observer-config scripts/e2/nav_stall_observer_config_v1.json \
      --enable-raw-costmap-pair-observability
  ' pilot "$mode" "$(basename "$evidence")" "$run_id" >/dev/null
set +e
docker start -a "$container" >"$evidence.container.log" 2>&1
run_rc=$?
docker inspect "$container" >"$evidence.container_state.json"
docker rm "$container" >"$evidence.container_remove.log" 2>&1
remove_rc=$?
docker inspect "$container" >/dev/null 2>&1
absent_rc=$?
set -e
printf 'run_exit=%s remove_exit=%s absent_exit=%s\n' "$run_rc" "$remove_rc" "$absent_rc" >"$evidence.cleanup.txt"
[[ "$remove_rc" == 0 && "$absent_rc" != 0 ]] || exit 78
exit "$run_rc"
