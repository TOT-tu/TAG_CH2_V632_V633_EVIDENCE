#!/usr/bin/env bash
set -euo pipefail

image_name=autonomous-exploration-benchmark:jazzy-harmonic
verified_image_id=sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59
actual_image_id=$(docker image inspect "$image_name" --format '{{.Id}}')
[[ "$actual_image_id" == "$verified_image_id" ]] || {
  echo RELATION_RISK_IMAGE_ID_MISMATCH >&2
  exit 3
}

problem=
context=
worker=
reference_audit=
output=
args=("$@")
while (($#)); do
  case "$1" in
    --problem) problem=${2:?}; shift 2 ;;
    --context) context=${2:?}; shift 2 ;;
    --worker) worker=${2:?}; shift 2 ;;
    --reference-audit) reference_audit=${2:?}; shift 2 ;;
    --output) output=${2:?}; shift 2 ;;
    *) shift ;;
  esac
done
for path in "$problem" "$context" "$worker" "$reference_audit"; do
  [[ -n "$path" && -e "$path" && ! -L "$path" ]] || {
    echo RELATION_RISK_PROTECTED_INPUT_INVALID >&2
    exit 2
  }
done
[[ -n "$output" && ! -e "$output" && ! -L "$output" ]] || {
  echo RELATION_RISK_OUTPUT_INVALID >&2
  exit 2
}
output_parent=$(realpath -e "$(dirname "$output")")
output_real="$output_parent/$(basename "$output")"
for protected in /home/robot/tag_ch2_ws "$problem" "$context" "$worker" "$reference_audit"; do
  protected_real=$(realpath -e "$protected")
  [[ "$output_real" != "$protected_real" && "$output_real" != "$protected_real"/* &&
     "$protected_real" != "$output_real"/* ]] || {
    echo RELATION_RISK_OUTPUT_OVERLAPS_PROTECTED_INPUT >&2
    exit 2
  }
done

exec docker run --rm --network none --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m \
  -v /home/robot:/home/robot:ro \
  -v "$output_parent":"$output_parent":rw \
  -e GIT_CONFIG_COUNT=1 \
  -e GIT_CONFIG_KEY_0=safe.directory \
  -e GIT_CONFIG_VALUE_0=/home/robot/tag_ch2_ws \
  "$verified_image_id" \
  python3 /home/robot/tag_ch2_ws/scripts/dataset/relation_risk_diagnostic.py "${args[@]}"
