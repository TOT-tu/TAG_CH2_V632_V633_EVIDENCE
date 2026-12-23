#!/usr/bin/env bash
set -euo pipefail

IMAGE_NAME=autonomous-exploration-benchmark:jazzy-harmonic
IMAGE_ID=sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59
ALGORITHM_REPO=/home/robot/tag_ch2_ws
FRONTIER_REPO=/home/robot/frontier_exploration_ros2
FRONTIER_SHA=37db975e0ec26cba504a194b0d5dad2a22d6d012
PROBLEM_ID=5eea582d2cba674b2832e1409d4923d867d9f60ec5f43313b83095b45dcb1126
usage() { echo "usage: $0 --problem DIR --deployment-root DIR --output DIR --algorithm-sha SHA --controlled-probe-sha SHA --passive-probe-sha SHA" >&2; }
problem= deployment= output= algorithm_sha= controlled_sha= passive_sha=
while (($#)); do
  case "$1" in
    --problem) problem=$2; shift 2;;
    --deployment-root) deployment=$2; shift 2;;
    --output) output=$2; shift 2;;
    --algorithm-sha) algorithm_sha=$2; shift 2;;
    --controlled-probe-sha) controlled_sha=$2; shift 2;;
    --passive-probe-sha) passive_sha=$2; shift 2;;
    -h|--help) usage; exit 0;;
    *) echo "unknown argument: $1" >&2; usage; exit 2;;
  esac
done
[[ -d "$problem" && ! -L "$problem" && -d "$deployment" && ! -L "$deployment" ]] || { echo INVALID_INPUT >&2; exit 2; }
[[ "$output" = /* && ! -e "$output" && ! -L "$output" ]] || { echo OUTPUT_MUST_BE_NEW >&2; exit 2; }
[[ -n "$algorithm_sha" && -n "$controlled_sha" && -n "$passive_sha" ]] || { echo SHAS_REQUIRED >&2; exit 2; }
actual_image=$(docker image inspect "$IMAGE_NAME" --format '{{.Id}}')
[[ "$actual_image" == "$IMAGE_ID" ]] || { echo IMAGE_ID_MISMATCH >&2; exit 3; }
[[ "$(basename "$problem")" == problem_${PROBLEM_ID} ]] || { echo PROBLEM_ID_PATH_MISMATCH >&2; exit 3; }
controlled="$deployment/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe"
passive="$deployment/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_graph_discovery_probe"
[[ -x "$controlled" && -x "$passive" && ! -L "$controlled" && ! -L "$passive" ]] || { echo PROBE_INVALID >&2; exit 3; }
[[ "$(sha256sum "$controlled" | awk '{print $1}')" == "$controlled_sha" ]] || { echo CONTROLLED_SHA_MISMATCH >&2; exit 3; }
[[ "$(sha256sum "$passive" | awk '{print $1}')" == "$passive_sha" ]] || { echo PASSIVE_SHA_MISMATCH >&2; exit 3; }
[[ "$(git -C "$ALGORITHM_REPO" rev-parse HEAD)" == "$algorithm_sha" ]] || { echo ALGORITHM_SHA_MISMATCH >&2; exit 3; }
[[ "$(git -C "$FRONTIER_REPO" rev-parse HEAD)" == "$FRONTIER_SHA" ]] || { echo FRONTIER_SHA_MISMATCH >&2; exit 3; }
[[ -z "$(git -C "$ALGORITHM_REPO" status --porcelain --untracked-files=all)" ]] || { echo ALGORITHM_WORKTREE_NOT_CLEAN >&2; exit 3; }
[[ -z "$(git -C "$FRONTIER_REPO" status --porcelain --untracked-files=all)" ]] || { echo FRONTIER_WORKTREE_NOT_CLEAN >&2; exit 3; }
mkdir -p "$(dirname "$output")"
preflight_json=$(docker run --rm --network none -e ROS_DISTRO=jazzy -e ROS_LOCALHOST_ONLY=1 \
  -e TAG_CH2_IMAGE_ID="$IMAGE_ID" -e GIT_CONFIG_COUNT=2 \
  -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws \
  -e GIT_CONFIG_KEY_1=safe.directory -e GIT_CONFIG_VALUE_1=/workspace/frontier_exploration_ros2 \
  -v "$ALGORITHM_REPO":/workspace/tag_ch2_ws:ro -v "$FRONTIER_REPO":/workspace/frontier_exploration_ros2:ro \
  -v "$problem":/input/c1_problem:ro -v "$deployment":/evidence:ro "$IMAGE_NAME" bash -lc \
  'set -e; source /opt/ros/jazzy/setup.bash; source /evidence/deployment_ws/install/setup.bash; \
   test "$ROS_DISTRO" = jazzy; test "$TAG_CH2_IMAGE_ID" = sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59; \
   test "$(git -C /workspace/tag_ch2_ws rev-parse HEAD)" = '"$algorithm_sha"'; \
   test "$(git -C /workspace/frontier_exploration_ros2 rev-parse HEAD)" = '"$FRONTIER_SHA"'; \
   test -r /input/c1_problem/problem_manifest.json; test -x /evidence/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe; \
   test -x /evidence/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_graph_discovery_probe; \
   python3 -c "import rclpy, yaml"; printf "{\\"status\\":\\"PASS\\",\\"ros_distro\\":\\"%s\\",\\"tag_ch2_image_id\\":\\"%s\\",\\"algorithm_sha\\":\\"%s\\",\\"frontier_sha\\":\\"%s\\"}\\n" "$ROS_DISTRO" "$TAG_CH2_IMAGE_ID" '"$algorithm_sha"' '"$FRONTIER_SHA"'')
mkdir "$output"
printf '%s\n' "$preflight_json" > "$output/deployment_preflight.json"
container="tag_ch2_c4_1_c2_verify_4_run_1_${$}_$(date +%s)"; created=false
cleanup() { if [[ "$created" == true ]] && docker inspect "$container" >/dev/null 2>&1; then docker rm -f "$container" >/dev/null || true; fi; }
trap cleanup EXIT
docker create --name "$container" --network none -e ROS_DISTRO=jazzy -e ROS_DOMAIN_ID=198 -e ROS_LOCALHOST_ONLY=1 \
  -e TAG_CH2_IMAGE_ID="$IMAGE_ID" -e GIT_CONFIG_COUNT=2 \
  -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws \
  -e GIT_CONFIG_KEY_1=safe.directory -e GIT_CONFIG_VALUE_1=/workspace/frontier_exploration_ros2 \
  -v "$ALGORITHM_REPO":/workspace/tag_ch2_ws:ro -v "$FRONTIER_REPO":/workspace/frontier_exploration_ros2:ro \
  -v "$problem":/input/c1_problem:ro -v "$deployment":/evidence:ro -v "$output":/m3 \
  "$IMAGE_NAME" bash -lc 'set -eo pipefail; set +u; source /opt/ros/jazzy/setup.bash; source /evidence/deployment_ws/install/setup.bash; set -u; \
    export PYTHONPATH=/workspace/tag_ch2_ws/scripts/c2:/workspace/tag_ch2_ws/scripts/c3:/workspace/tag_ch2_ws/scripts/verification:$PYTHONPATH; \
    exec /usr/bin/python3 /workspace/tag_ch2_ws/scripts/c3/c3_c3_full_m2_action.py "$@"' bash \
  --problem /input/c1_problem --output /m3/run --probe /evidence/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe \
  --expected-probe-sha "$controlled_sha" --passive-probe /evidence/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_graph_discovery_probe \
  --expected-passive-probe-sha "$passive_sha" --complete-preflight-required --execute-full-m2 \
  --algorithm-repo /workspace/tag_ch2_ws --algorithm-sha "$algorithm_sha" --frontier-repo /workspace/frontier_exploration_ros2 \
  --frontier-sha "$FRONTIER_SHA" --deployment-image-id "$IMAGE_ID" > "$output/container_id.txt"
created=true
docker inspect "$container" > "$output/container_inspect.json"
set +e; docker start -a "$container" > "$output/execution.log" 2>&1; exit_code=$?; set -e
docker inspect "$container" > "$output/container_state.json"
printf '%s\n' "$exit_code" > "$output/container_exit_code.txt"
if [[ "$exit_code" -eq 0 ]]; then printf 'PASS\n' > "$output/container_cleanup_status.txt"; else printf 'FAIL\n' > "$output/container_cleanup_status.txt"; fi
cleanup; created=false
if docker inspect "$container" >/dev/null 2>&1; then
  printf 'FAIL\n' > "$output/container_removal_status.txt"
  exit 4
else
  printf 'PASS\n' > "$output/container_removal_status.txt"
fi
exit "$exit_code"
