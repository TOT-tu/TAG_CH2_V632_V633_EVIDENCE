#!/usr/bin/env bash
# Fresh, isolated, source-read-only container; all runtime dependencies are in Git.
set -euo pipefail
if [[ $# -lt 2 || $# -gt 3 ]]; then
  echo "Usage: bash scripts/c2/run_c2_1.sh C1_PROBLEM_DIR NEW_OUTPUT_DIR [--inject-duplicate-map-source]" >&2
  exit 2
fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROBLEM="$(realpath "$1")"
OUTPUT="$(realpath -m "$2")"
MODE=()
if [[ $# == 3 ]]; then
  [[ "$3" == --inject-duplicate-map-source ]] || exit 2
  MODE=("$3")
fi
[[ ! -e "$OUTPUT" ]] || { echo "Output must be new; refusing overwrite" >&2; exit 2; }
mkdir -p "$OUTPUT"
IMAGE=autonomous-exploration-benchmark:jazzy-harmonic
IMAGE_ID="$(docker image inspect "$IMAGE" --format '{{.Id}}')"
[[ "$IMAGE_ID" == sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59 ]] || exit 2
printf '%s\n' "$IMAGE_ID" > "$OUTPUT/image_id.txt"
docker run --rm --network none \
  -e ROS_DOMAIN_ID=184 -e ROS_LOCALHOST_ONLY=1 -e PYTHONDONTWRITEBYTECODE=1 \
  -e TAG_CH2_IMAGE_ID="$IMAGE_ID" \
  -v "$ROOT:/algorithm:ro" -v "$PROBLEM:/problem:ro" -v "$OUTPUT:/evidence" \
  "$IMAGE" bash -lc '
    set -eo pipefail
    source /opt/ros/jazzy/setup.bash
    python3 -c "import sys; assert sys.flags.optimize == 0"
    exec python3 /algorithm/scripts/c2/planner_environment.py \
      --problem /problem --output /evidence/run "$@"
  ' bash "${MODE[@]}" > "$OUTPUT/execution.log" 2>&1
