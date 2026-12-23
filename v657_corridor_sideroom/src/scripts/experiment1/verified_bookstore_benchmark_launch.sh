#!/usr/bin/env bash
set -euo pipefail

# Verified baseline launcher.
#
# The benchmark image owns the historical launch chain.  This wrapper never
# edits /opt/benchmark_ws/launch.sh.  For a non-default start it makes a
# private temporary project view, copies the verified launcher, and changes
# only the four spawn literals before executing that copy.  The symlinked
# project directories keep the original launcher's package/world resolution
# unchanged.

ORIGINAL="/opt/benchmark_ws/launch.sh"
EXPECTED_ORIGINAL_SHA="8813cea52654d9c1c880886f18f6007addbf59a55d0bdce9c29f7862dc829fdb"
SCENE="${1:?world name required}"

if [[ "$#" != 1 && "$#" != 5 ]]; then
  echo "Usage: $0 <world> [x y z yaw]" >&2
  exit 2
fi

actual_sha="$(sha256sum "$ORIGINAL" | awk '{print $1}')"
if [[ "$actual_sha" != "$EXPECTED_ORIGINAL_SHA" ]]; then
  echo "BASELINE_LAUNCH_SHA_MISMATCH expected=$EXPECTED_ORIGINAL_SHA actual=$actual_sha" >&2
  exit 3
fi

echo "TAG_CH2_VERIFIED_BASELINE original_launch=$ORIGINAL original_sha=$actual_sha"
echo "TAG_CH2_VERIFIED_BASELINE cpu_lidar_override=0"

if [[ "$#" == 1 ]]; then
  exec bash "$ORIGINAL" "$SCENE"
fi

X="$2"
Y="$3"
Z="$4"
YAW="$5"
for value in "$X" "$Y" "$Z" "$YAW"; do
  [[ "$value" =~ ^[-+0-9.eE]+$ ]] || {
    echo "SPAWN_VALUE_INVALID: $value" >&2
    exit 4
  }
done

tmp_root="$(mktemp -d /tmp/tag-ch2-verified-baseline.XXXXXX)"
cleanup() { rm -rf "$tmp_root"; }
trap cleanup EXIT INT TERM
mkdir -p "$tmp_root/simulation/worlds"
for world_dir in /opt/benchmark_ws/simulation/worlds/*; do
  [[ -d "$world_dir" ]] || continue
  world_name="$(basename "$world_dir")"
  mkdir "$tmp_root/simulation/worlds/$world_name"
  for resource in "$world_dir"/*; do
    [[ -e "$resource" ]] || continue
    ln -s "$resource" "$tmp_root/simulation/worlds/$world_name/$(basename "$resource")"
  done
done
if [[ -d /opt/benchmark_ws/install ]]; then
  ln -s /opt/benchmark_ws/install "$tmp_root/install"
fi
cp --preserve=mode "$ORIGINAL" "$tmp_root/launch.sh"

python3 - "$tmp_root/launch.sh" "$SCENE" "$X" "$Y" "$Z" "$YAW" <<'PY'
import pathlib
import re
import sys

path = pathlib.Path(sys.argv[1])
scene, x, y, z, yaw = sys.argv[2:]
text = path.read_text(encoding="utf-8")
replacements = {
    "SPAWN_X": x,
    "SPAWN_Y": y,
    "SPAWN_Z": z,
    "SPAWN_YAW": yaw,
}
marker = 'if [[ "${WORLD}" == "bookstore" ]]; then'
start = text.find(marker)
if start < 0:
    raise SystemExit("BOOKSTORE_SPAWN_BLOCK_NOT_FOUND")
end = text.find("\nfi", start)
if end < 0:
    raise SystemExit("BOOKSTORE_SPAWN_BLOCK_END_NOT_FOUND")
prefix, block, suffix = text[:start], text[start:end], text[end:]
for name, value in replacements.items():
    pattern = rf'(?m)^(\s*{name}=)"[^"]*"$'
    block, count = re.subn(pattern, rf'\1"{value}"', block)
    if count != 1:
        raise SystemExit(f"{name}_PATCH_COUNT={count}")
path.write_text(prefix + block + suffix, encoding="utf-8")
PY

echo "TAG_CH2_VERIFIED_BASELINE spawn_override scene=$SCENE x=$X y=$Y z=$Z yaw=$YAW"
exec bash "$tmp_root/launch.sh" "$SCENE"
