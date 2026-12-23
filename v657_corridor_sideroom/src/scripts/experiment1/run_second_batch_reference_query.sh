#!/usr/bin/env bash
set -euo pipefail

# Versioned C2/C3 entry for TAG_CH2-EXPERIMENT1-SECOND-BATCH-C2C3-REFERENCE-CONSTRUCTION-V1.
# It reuses c3_c3_full_m2_action.py; it does not create a second Action client.
IMAGE_NAME=autonomous-exploration-benchmark:jazzy-harmonic
IMAGE_ID=sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59
ALGORITHM_REPO=/home/robot/tag_ch2_ws
FRONTIER_REPO=/home/robot/frontier_exploration_ros2
DEPLOYMENT_ROOT_DEFAULT=/home/robot/TAG_CH2_C4_3_C2_A_EXPORTER_RECOVERY_DEPLOYMENT_20261125
FRONTIER_SHA=11bf6c2a542d05c924d1902e1e72588f9932ece2
CONTROLLED_PROBE_SHA=cd90d5353897efae1868e081789549dd77f75fc7b6ec6c900b9eee7b9bc675ff
PASSIVE_PROBE_SHA=3e9b2e9939ec90371bfb4f58e308493c1f3a3aaf78c981fc9732b1493d07297c
ROS_DOMAIN_ID_VALUE=198

usage() { echo "usage: $0 --problem DIR --output DIR [--deployment-root DIR] [--execute-full-m2] [--batch-deadline-s SEC] [--max-action-submissions N]" >&2; }
problem= output= deployment="$DEPLOYMENT_ROOT_DEFAULT" execute=false deadline= max_actions=
while (($#)); do
  case "$1" in
    --problem) [[ $# -ge 2 ]] || { usage; exit 2; }; problem=$2; shift 2 ;;
    --output) [[ $# -ge 2 ]] || { usage; exit 2; }; output=$2; shift 2 ;;
    --deployment-root) [[ $# -ge 2 ]] || { usage; exit 2; }; deployment=$2; shift 2 ;;
    --execute-full-m2) execute=true; shift ;;
    --batch-deadline-s) [[ $# -ge 2 ]] || { usage; exit 2; }; deadline=$2; shift 2 ;;
    --max-action-submissions) [[ $# -ge 2 ]] || { usage; exit 2; }; max_actions=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

[[ -d "$problem" && ! -L "$problem" ]] || { echo C1_PROBLEM_DIRECTORY_INVALID >&2; exit 2; }
[[ "$output" = /* && ! -e "$output" && ! -L "$output" ]] || { echo OUTPUT_MUST_BE_NEW_ABSOLUTE_PATH >&2; exit 2; }
[[ -d "$deployment/deployment_ws" && ! -L "$deployment/deployment_ws" ]] || { echo DEPLOYMENT_ROOT_INVALID >&2; exit 3; }
actual_image=$(docker image inspect "$IMAGE_NAME" --format '{{.Id}}')
[[ "$actual_image" == "$IMAGE_ID" ]] || { echo IMAGE_ID_MISMATCH >&2; exit 3; }
controlled="$deployment/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe"
passive="$deployment/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_graph_discovery_probe"
[[ -x "$controlled" && ! -L "$controlled" ]] || { echo CONTROLLED_PROBE_INVALID >&2; exit 3; }
[[ -x "$passive" && ! -L "$passive" ]] || { echo PASSIVE_PROBE_INVALID >&2; exit 3; }
[[ "$(sha256sum "$controlled" | awk '{print $1}')" == "$CONTROLLED_PROBE_SHA" ]] || { echo CONTROLLED_PROBE_SHA_MISMATCH >&2; exit 3; }
[[ "$(sha256sum "$passive" | awk '{print $1}')" == "$PASSIVE_PROBE_SHA" ]] || { echo PASSIVE_PROBE_SHA_MISMATCH >&2; exit 3; }
algorithm_sha=$(git -C "$ALGORITHM_REPO" rev-parse HEAD)
frontier_sha=$(git -C "$FRONTIER_REPO" rev-parse HEAD)
[[ "$frontier_sha" == "$FRONTIER_SHA" ]] || { echo FRONTIER_SHA_MISMATCH >&2; exit 3; }
if [[ "$execute" == true ]]; then
  [[ -z "$(git -C "$ALGORITHM_REPO" status --porcelain --untracked-files=all)" ]] || { echo ALGORITHM_WORKTREE_NOT_CLEAN >&2; exit 3; }
  [[ -z "$(git -C "$FRONTIER_REPO" status --porcelain --untracked-files=all)" ]] || { echo FRONTIER_WORKTREE_NOT_CLEAN >&2; exit 3; }
fi

mkdir "$output"
python3 - "$output" "$algorithm_sha" "$frontier_sha" "$actual_image" "$controlled" "$passive" "$execute" "$ROS_DOMAIN_ID_VALUE" <<'PY'
import hashlib, json, os, sys
from pathlib import Path
out = Path(sys.argv[1])
def digest(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()
(out/'pre_container_identity.json').write_text(json.dumps({
    'schema':'tag_ch2_second_batch_pre_container_identity_v1',
    'algorithm_git_sha':sys.argv[2], 'frontier_git_sha':sys.argv[3],
    'image_id':sys.argv[4], 'controlled_probe_sha256':digest(sys.argv[5]),
    'passive_probe_sha256':digest(sys.argv[6]), 'execute_full_m2':sys.argv[7]=='true',
    'ros_domain_id':sys.argv[8], 'pid':os.getpid()}, indent=2, sort_keys=True)+'\n')
PY

container="tag_ch2_second_batch_c3_${$}_$(date +%s)"
cleanup() {
  set +e
  local rm_rc=0 exists_before=0 exists_after=0
  if docker inspect "$container" >/dev/null 2>&1; then
    exists_before=1
    docker rm -f "$container" >/dev/null 2>&1
    rm_rc=$?
  fi
  if docker inspect "$container" >/dev/null 2>&1; then exists_after=1; fi
  local status=FAIL
  if [[ "$rm_rc" -eq 0 && "$exists_after" -eq 0 ]]; then status=PASS; fi
  printf '{"container":"%s","docker_rm_returncode":%d,"exists_before":%d,"exists_after":%d,"status":"%s"}\n' "$container" "$rm_rc" "$exists_before" "$exists_after" "$status" > "$output/container_cleanup_verification.json"
  set -e
}
trap cleanup EXIT

action_args=()
if [[ "$execute" == true ]]; then action_args+=(--execute-full-m2); fi
[[ -n "$deadline" ]] && action_args+=(--batch-deadline-s "$deadline")
[[ -n "$max_actions" ]] && action_args+=(--max-action-submissions "$max_actions")

docker create --name "$container" --network none \
  -e ROS_DISTRO=jazzy -e ROS_DOMAIN_ID="$ROS_DOMAIN_ID_VALUE" -e ROS_LOCALHOST_ONLY=1 \
  -e TAG_CH2_IMAGE_ID="$IMAGE_ID" \
  -e GIT_CONFIG_COUNT=2 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws \
  -e GIT_CONFIG_KEY_1=safe.directory -e GIT_CONFIG_VALUE_1=/workspace/frontier_exploration_ros2 \
  -v "$ALGORITHM_REPO":/workspace/tag_ch2_ws:ro \
  -v "$FRONTIER_REPO":/workspace/frontier_exploration_ros2:ro \
  -v "$problem":/input/c1_problem:ro -v "$deployment":/evidence:ro -v "$output":/c3 \
  "$IMAGE_NAME" bash -lc 'set -eo pipefail; set +u; source /opt/ros/jazzy/setup.bash; source /evidence/deployment_ws/install/setup.bash; set -u; export PYTHONPATH=/workspace/tag_ch2_ws/scripts/c2:/workspace/tag_ch2_ws/scripts/c3:/workspace/tag_ch2_ws/scripts/verification:$PYTHONPATH; exec /usr/bin/python3 /workspace/tag_ch2_ws/scripts/c3/c3_c3_full_m2_action.py "$@"' bash \
  --problem /input/c1_problem --output /c3/run \
  --probe /evidence/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe \
  --expected-probe-sha "$CONTROLLED_PROBE_SHA" \
  --passive-probe /evidence/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_graph_discovery_probe \
  --expected-passive-probe-sha "$PASSIVE_PROBE_SHA" --complete-preflight-required \
  --algorithm-repo /workspace/tag_ch2_ws --algorithm-sha "$algorithm_sha" \
  --frontier-repo /workspace/frontier_exploration_ros2 --frontier-sha "$frontier_sha" \
  --deployment-image-id "$IMAGE_ID" "${action_args[@]}" > "$output/container_id.txt"
docker inspect "$container" > "$output/container_inspect.json"
set +e
docker start -a "$container" > "$output/execution.log" 2>&1
exit_code=$?
set -e
docker inspect "$container" > "$output/container_state.json"
printf '%s\n' "$exit_code" > "$output/container_exit_code.txt"
printf '%s\n' "$exit_code" > "$output/runner_exit_code.txt"
exit "$exit_code"
