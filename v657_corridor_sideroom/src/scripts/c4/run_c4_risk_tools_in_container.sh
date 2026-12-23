#!/usr/bin/env bash
set -euo pipefail

# Adapter for the already-built C++ risk tools.  The host toolchain may not
# contain the ROS image's libstdc++; this wrapper keeps the actual tool inside
# the verified Jazzy image and preserves all positional arguments.
: "${TAG_CH2_RISK_TOOL:?TAG_CH2_RISK_TOOL must name the in-container binary}"
: "${TAG_CH2_RISK_OUTPUT_DIR:?TAG_CH2_RISK_OUTPUT_DIR must name a writable host output directory}"
: "${TAG_CH2_RISK_IMAGE_ID:?TAG_CH2_RISK_IMAGE_ID must match the verified image ID}"
: "${TAG_CH2_RISK_PROTECTED_INPUTS:?TAG_CH2_RISK_PROTECTED_INPUTS must list every formal input}"
case "$TAG_CH2_RISK_TOOL" in
  */tag_ch2_risk_export_worker|*/tag_ch2_risk_reference_audit) ;;
  *) echo "INVALID_RISK_TOOL" >&2; exit 2 ;;
esac
[[ ! -L "$TAG_CH2_RISK_OUTPUT_DIR" ]] || { echo RISK_OUTPUT_SYMLINK_FORBIDDEN >&2; exit 2; }
output_dir=$(realpath -e "$TAG_CH2_RISK_OUTPUT_DIR")
[[ -d "$output_dir" ]] || { echo RISK_OUTPUT_DIR_MISSING >&2; exit 2; }
image_name=autonomous-exploration-benchmark:jazzy-harmonic
verified_image_id=sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59
actual_image_id=$(docker image inspect "$image_name" --format '{{.Id}}')
[[ "$TAG_CH2_RISK_IMAGE_ID" == "$verified_image_id" && "$actual_image_id" == "$verified_image_id" ]] || { echo RISK_IMAGE_ID_MISMATCH >&2; exit 3; }
case "$output_dir" in /home/robot/*) ;; *) echo RISK_OUTPUT_PATH_UNSUPPORTED >&2; exit 2;; esac
protected_inputs=(/home/robot/tag_ch2_ws /home/robot/frontier_exploration_ros2 \
  /home/robot/TAG_CH2_C4_3_SIMPLIFIED_PILOT_REMAINING_20261126 \
  /home/robot/TAG_CH2_C4_1_C2_VERIFY_4_SERVICE_DISCOVERY_FIX_RUN1_DEPLOY_20261124_R1)
IFS=: read -r -a extra_inputs <<< "$TAG_CH2_RISK_PROTECTED_INPUTS"
protected_inputs+=("${extra_inputs[@]}")
for protected_path in "${protected_inputs[@]}"; do
  [[ -n "$protected_path" && -e "$protected_path" && ! -L "$protected_path" ]] || { echo RISK_PROTECTED_INPUT_INVALID >&2; exit 2; }
  protected_real=$(realpath -e "$protected_path")
  [[ "$output_dir" != "$protected_real" && "$output_dir" != "$protected_real"/* && "$protected_real" != "$output_dir"/* ]] || { echo RISK_OUTPUT_OVERLAPS_PROTECTED_INPUT >&2; exit 2; }
done
exec docker run --rm --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m \
  -v /home/robot:/home/robot:ro -v "$output_dir":"$output_dir":rw \
  "$verified_image_id" \
  "$TAG_CH2_RISK_TOOL" "$@"
