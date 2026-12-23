#!/usr/bin/env bash
set -euo pipefail
if [[ $# -ne 2 ]]; then
  echo "Usage: bash scripts/c2/run_c2_2.sh C1_PROBLEM_DIR NEW_OUTPUT_DIR" >&2
  exit 2
fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FRONTIER="${TAG_CH2_FRONTIER_WS:-/home/robot/frontier_exploration_ros2}"
PROBLEM="$(realpath "$1")"; OUTPUT="$(realpath -m "$2")"
[[ ! -e "$OUTPUT" ]] || { echo "Output must be new" >&2; exit 2; }
mkdir -p "$OUTPUT"
IMAGE=autonomous-exploration-benchmark:jazzy-harmonic
IMAGE_ID="$(docker image inspect "$IMAGE" --format '{{.Id}}')"
[[ "$IMAGE_ID" == sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59 ]]
printf '%s\n' "$IMAGE_ID" > "$OUTPUT/image_id.txt"
docker run --rm --network none -e ROS_DOMAIN_ID=184 -e ROS_LOCALHOST_ONLY=1 \
  -e TAG_CH2_IMAGE_ID="$IMAGE_ID" -v "$ROOT:/algorithm:ro" -v "$FRONTIER:/frontier:ro" \
  -v "$PROBLEM:/problem:ro" -v "$OUTPUT:/evidence" \
  "$IMAGE" bash -lc '
    set -eo pipefail; source /opt/ros/jazzy/setup.bash
    ws=/tmp/tag_ch2_c2_2_ws; mkdir -p "$ws/src"
    ln -s /algorithm/src/tag_ch2_path_refinement "$ws/src/tag_ch2_path_refinement"
    ln -s /algorithm/src/tag_ch2_ros_adapter "$ws/src/tag_ch2_ros_adapter"
    ln -s /frontier "$ws/src/frontier_exploration_ros2"
    cd "$ws"
    colcon --log-base "$ws/log" build --executor sequential --packages-up-to tag_ch2_ros_adapter \
      --build-base "$ws/build" --install-base "$ws/install" --cmake-args -DCMAKE_BUILD_TYPE=Debug -DBUILD_TESTING=ON
    source "$ws/install/setup.bash"
    exec python3 /algorithm/scripts/c2/planner_environment.py --problem /problem --output /evidence/run \
      --controlled-executable "$ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe" \
      --controlled-relations 0,2
  ' > "$OUTPUT/execution.log" 2>&1
