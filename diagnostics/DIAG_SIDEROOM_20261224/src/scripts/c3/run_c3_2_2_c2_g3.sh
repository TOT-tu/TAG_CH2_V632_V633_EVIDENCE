#!/usr/bin/env bash
set -euo pipefail

IMAGE_NAME=autonomous-exploration-benchmark:jazzy-harmonic
IMAGE_ID=sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59
G2_SOURCE=e9364aa61663fdf27c3d31c8ae003c07daaae05c
PROBE_SHA=b18d5f54275b32b258b2fe7bbad9c5f1f24bbb4ecf1d3f2dfe7688ec54df2700
ALGORITHM_REPO=/home/robot/tag_ch2_ws
FRONTIER_REPO=/home/robot/frontier_exploration_ros2
G2_EVIDENCE=/home/robot/TAG_CH2_C3_2_2_C2_G2_VERIFY_20261121
FRONTIER_SHA=37db975e0ec26cba504a194b0d5dad2a22d6d012
ROS_DOMAIN_ID_VALUE=190

usage() {
  echo "usage: $0 --problem DIR --output DIR [--execute-one-action]" >&2
}

problem=
output=
execute=false
while (($#)); do
  case "$1" in
    --problem) [[ $# -ge 2 ]] || { usage; exit 2; }; problem=$2; shift 2 ;;
    --output) [[ $# -ge 2 ]] || { usage; exit 2; }; output=$2; shift 2 ;;
    --execute-one-action) execute=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done
[[ -n "$problem" && -d "$problem" && ! -L "$problem" ]] || { echo "invalid problem directory" >&2; exit 2; }
[[ -n "$output" && "$output" = /* && ! -e "$output" && ! -L "$output" ]] || {
  echo "output must be a new absolute path" >&2; exit 2;
}

actual_image=$(docker image inspect "$IMAGE_NAME" --format '{{.Id}}')
[[ "$actual_image" == "$IMAGE_ID" ]] || { echo "IMAGE_ID_MISMATCH" >&2; exit 3; }
probe="$G2_EVIDENCE/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe"
[[ -x "$probe" && ! -L "$probe" ]] || { echo "PROBE_MISSING_OR_UNSAFE" >&2; exit 3; }
actual_probe=$(sha256sum "$probe" | awk '{print $1}')
[[ "$actual_probe" == "$PROBE_SHA" ]] || { echo "PROBE_SHA_MISMATCH" >&2; exit 3; }

algorithm_sha=$(git -C "$ALGORITHM_REPO" rev-parse HEAD)
frontier_sha=$(git -C "$FRONTIER_REPO" rev-parse HEAD)
[[ "$frontier_sha" == "$FRONTIER_SHA" ]] || { echo "FRONTIER_SHA_MISMATCH" >&2; exit 3; }
# The persisted probe may be reused only while its C++ source/build contract is
# unchanged from the G2 build source. Python G3 orchestration may evolve.
git -C "$ALGORITHM_REPO" diff --quiet "$G2_SOURCE" "$algorithm_sha" -- \
  src/tag_ch2_path_refinement src/tag_ch2_ros_adapter || {
    echo "PROBE_SOURCE_CHANGED_SINCE_G2" >&2; exit 3;
  }
git -C "$ALGORITHM_REPO" diff --quiet -- src/tag_ch2_path_refinement src/tag_ch2_ros_adapter || {
  echo "UNCOMMITTED_PROBE_SOURCE_CHANGE" >&2; exit 3;
}
if [[ "$execute" == true ]]; then
  [[ -z "$(git -C "$ALGORITHM_REPO" status --porcelain --untracked-files=all)" ]] || {
    echo "ACTION_REQUIRES_CLEAN_ALGORITHM_WORKTREE" >&2; exit 3;
  }
  [[ -z "$(git -C "$FRONTIER_REPO" status --porcelain --untracked-files=all)" ]] || {
    echo "ACTION_REQUIRES_CLEAN_FRONTIER_WORKTREE" >&2; exit 3;
  }
fi

mkdir "$output"
container="tag_ch2_c3_g3_${$}_$(date +%s)"
created=false
cleanup_container() {
  if [[ "$created" == true ]] && docker inspect "$container" >/dev/null 2>&1; then
    docker rm -f "$container" >/dev/null
  fi
}
trap cleanup_container EXIT

action_arg=()
if [[ "$execute" == true ]]; then action_arg=(--execute-one-action); fi
docker create --name "$container" --network none \
  -e ROS_DISTRO=jazzy -e ROS_DOMAIN_ID="$ROS_DOMAIN_ID_VALUE" -e ROS_LOCALHOST_ONLY=1 \
  -e TAG_CH2_IMAGE_ID="$IMAGE_ID" \
  -e GIT_CONFIG_COUNT=1 \
  -e GIT_CONFIG_KEY_0=safe.directory \
  -e GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws \
  -v "$ALGORITHM_REPO":/workspace/tag_ch2_ws:ro \
  -v "$FRONTIER_REPO":/workspace/frontier_exploration_ros2:ro \
  -v "$problem":/input/c1_problem:ro \
  -v "$G2_EVIDENCE":/evidence:ro \
  -v "$output":/g3 \
  "$IMAGE_NAME" bash -lc 'set -eo pipefail; set +u; source /opt/ros/jazzy/setup.bash; source /evidence/deployment_ws/install/setup.bash; set -u; export PYTHONPATH=/workspace/tag_ch2_ws/scripts/c2:/workspace/tag_ch2_ws/scripts/c3:/workspace/tag_ch2_ws/scripts/verification:$PYTHONPATH; exec /usr/bin/python3 /workspace/tag_ch2_ws/scripts/c3/c3_g3_single_real_action.py "$@"' bash \
  --problem /input/c1_problem --output /g3/run \
  --probe /evidence/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe \
  --expected-probe-sha "$PROBE_SHA" \
  --algorithm-repo /workspace/tag_ch2_ws --algorithm-sha "$algorithm_sha" \
  --frontier-repo /workspace/frontier_exploration_ros2 --frontier-sha "$frontier_sha" \
  --deployment-image-id "$IMAGE_ID" "${action_arg[@]}" > "$output/container_id.txt"
created=true
docker inspect "$container" > "$output/container_inspect.json"
set +e
docker start -a "$container" > "$output/execution.log" 2>&1
exit_code=$?
set -e
docker inspect "$container" > "$output/container_state.json"
printf '%s\n' "$exit_code" > "$output/container_exit_code.txt"

# The evidence files are created by the root user inside the isolated runtime
# container.  Finalize them in the same fixed image instead of relying on the
# host user to rewrite root-owned files.
docker run --rm --network none \
  -v "$ALGORITHM_REPO":/workspace/tag_ch2_ws:ro \
  -v "$output":/g3 \
  "$IMAGE_NAME" python3 /workspace/tag_ch2_ws/scripts/c3/finalize_g3_deployment.py \
  --output /g3 --algorithm-sha "$algorithm_sha" --frontier-sha "$frontier_sha" \
  --image-id "$actual_image" --probe-sha "$actual_probe"

cleanup_container
created=false
printf 'PASS\n' > "$output/container_cleanup_status.txt"
[[ "$exit_code" -eq 0 ]] || exit "$exit_code"
