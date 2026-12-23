#!/usr/bin/env bash
set -euo pipefail
mode=preflight; out=""; episode_id=""; run_id=""
while (($#)); do
  case "$1" in
    --preflight) mode=preflight; shift;;
    --real-execution-authorized) mode=formal; shift;;
    --output) out=$2; shift 2;;
    --episode-id) episode_id=$2; shift 2;;
    --run-id) run_id=$2; shift 2;;
    -h|--help) echo "usage: $0 --preflight [--output DIR]"; echo "       $0 --real-execution-authorized --output DIR --episode-id ID --run-id N"; exit 0;;
    *) echo "unknown argument: $1" >&2; exit 2;;
  esac
done
[[ -n "$out" ]] || out="/tmp/tag_ch2_c4_3_single_episode_$(date +%Y%m%d_%H%M%S)"
[[ "$out" = /* && ! -e "$out" ]] || { echo "output must be new absolute path" >&2; exit 2; }
[[ "$mode" != formal || ( -n "$episode_id" && "$run_id" =~ ^[1-9][0-9]*$ ) ]] || { echo "formal mode requires episode-id and run-id" >&2; exit 2; }
identity_registry="${TAG_CH2_RUN_ID_REGISTRY:-/home/robot/TAG_CH2_RUN_ID_REGISTRY.json}"
if [[ "$mode" == formal ]]; then
  python3 scripts/c4/check_and_reserve_run_identity.py \
    --run-id "$run_id" --episode-id "$episode_id" --output "$out" \
    --registry "$identity_registry" > "$out.identity_reservation.json"
fi
mkdir -p "$out"
IMAGE_NAME=autonomous-exploration-benchmark:jazzy-harmonic
IMAGE_ID=sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59
ALGORITHM_REPO=/home/robot/tag_ch2_ws
FROZEN_FRONTIER=/home/robot/TAG_CH2_FRONTIER_FROZEN_SOURCE_37db975e
DEPLOYMENT_ROOT=/home/robot/TAG_CH2_C4_3_C2_A_SOURCE_GATE_DEPLOYMENT_MmOL
EXPLORER="$DEPLOYMENT_ROOT/deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer"
CONTROL="$DEPLOYMENT_ROOT/deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_exploration_ctl"
EXPORTER="$DEPLOYMENT_ROOT/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_fixed_problem_exporter"
actual_image=$(docker image inspect "$IMAGE_NAME" --format '{{.Id}}')
[[ "$actual_image" == "$IMAGE_ID" ]] || { echo IMAGE_ID_MISMATCH >&2; exit 3; }
common_env=(-e ROS_DISTRO=jazzy -e TAG_CH2_IMAGE_ID="$actual_image" -e TAG_CH2_EXPLORER_BINARY_SHA="$(sha256sum "$EXPLORER"|awk '{print $1}')" -e TAG_CH2_CONTROL_BINARY_SHA="$(sha256sum "$CONTROL"|awk '{print $1}')" -e TAG_CH2_EXPORTER_BINARY_SHA="$(sha256sum "$EXPORTER"|awk '{print $1}')" -e GIT_CONFIG_COUNT=2 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws -e GIT_CONFIG_KEY_1=safe.directory -e GIT_CONFIG_VALUE_1=/workspace/frontier_exploration_ros2 -e LIBGL_ALWAYS_SOFTWARE=0 -e NVIDIA_DRIVER_CAPABILITIES=all -e QT_X11_NO_MITSHM=1)
common_mounts=(-v "$ALGORITHM_REPO":/workspace/tag_ch2_ws:ro -v "$FROZEN_FRONTIER":/workspace/frontier_exploration_ros2:ro -v "$DEPLOYMENT_ROOT":/evidence:ro)
setup='set -eo pipefail; set +u; source /opt/ros/jazzy/setup.bash; source /evidence/deployment_ws/install/setup.bash; export PYTHONPATH="/workspace/tag_ch2_ws/scripts/c2:/workspace/tag_ch2_ws/scripts/c3:/workspace/tag_ch2_ws/scripts/c4:/workspace/tag_ch2_ws/scripts/verification:${PYTHONPATH:-}"'
preflight="$setup; exec python3 /workspace/tag_ch2_ws/scripts/c3/run_c4_1_c1_real_capture.py --deployment-preflight-only --run-id 1 --capture-configuration /workspace/tag_ch2_ws/TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json --capture-configuration-id ac4475c1f9e5ee3e80057f487ac75f74e02f596d9afae8bbd405f316723ea72a --expected-explorer-revision 37db975e0ec26cba504a194b0d5dad2a22d6d012 --explorer-executable /evidence/deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer --control-executable /evidence/deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_exploration_ctl --explorer-params-file /workspace/frontier_exploration_ros2/config/params.yaml --validator /workspace/tag_ch2_ws/scripts/verification/validate_c1_problem.py --benchmark-launch-script /opt/benchmark_ws/launch.sh"
if [[ "$mode" == preflight ]]; then
  printf '%s\n' "canonical preflight" > "$out/command.txt"
  set +e
  docker run --rm --network none "${common_env[@]}" "${common_mounts[@]}" -v "$out":/preflight "$IMAGE_NAME" bash -lc "$preflight" > "$out/preflight.log" 2>&1
  ec=$?
  set -e
  printf '%s\n' "$ec" > "$out/exit_code.txt"
  exit "$ec"
fi
printf '%s\n' "canonical formal single episode" > "$out/command.txt"
container="tag_ch2_c4_3_single_episode_${$}_$(date +%s)"
formal="${setup}; exec python3 /workspace/tag_ch2_ws/scripts/c3/run_c4_1_c1_real_capture.py --attempt-root /episode/attempt --run-id $run_id --episode-id '$episode_id' --pilot-slot-id SINGLE-EPISODE-01 --selection-protocol-id 306bbeedb5fe9e8f29207dd7b39be357996bec02c8785a6578531ceb3c4e261e --capture-configuration-id ac4475c1f9e5ee3e80057f487ac75f74e02f596d9afae8bbd405f316723ea72a --capture-configuration /workspace/tag_ch2_ws/TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json --simplified-pilot --min-selected-candidates 2 --max-selected-candidates 4 --target-candidate-count 2 --configured-planning-horizon 4 --capture-duration-s 90 --max-exported-problems 3 --max-navigate-goals 3 --max-candidates 12 --expected-explorer-revision 37db975e0ec26cba504a194b0d5dad2a22d6d012 --explorer-executable /evidence/deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_explorer --control-executable /evidence/deployment_ws/install/frontier_exploration_ros2/lib/frontier_exploration_ros2/frontier_exploration_ctl --explorer-params-file /workspace/frontier_exploration_ros2/config/params.yaml --validator /workspace/tag_ch2_ws/scripts/verification/validate_c1_problem.py --benchmark-launch-script /opt/benchmark_ws/launch.sh"
docker create --name "$container" --network bridge --shm-size 1g -e ROS_DOMAIN_ID=215 -e ROS_LOCALHOST_ONLY=0 -e DISPLAY=:0 -e XAUTHORITY=/tmp/c1_xauth "${common_env[@]}" "${common_mounts[@]}" -v "$out":/episode -v /tmp/.X11-unix:/tmp/.X11-unix:rw -v /run/user/1000/gdm/Xauthority:/tmp/c1_xauth:ro "$IMAGE_NAME" bash -lc "$formal" > "$out/container_id.txt"
set +e
docker start -a "$container" > "$out/container.log" 2>&1
ec=$?
set -e
docker inspect "$container" > "$out/container_state.json" 2>/dev/null || true
set +e
docker rm "$container" > "$out/container_remove.log" 2>&1
rm_ec=$?
docker inspect "$container" >/dev/null 2>&1
inspect_ec=$?
docker info > "$out/docker_info.log" 2>&1
docker_ec=$?
set -e
if [[ "$rm_ec" -eq 0 && "$inspect_ec" -ne 0 && "$docker_ec" -eq 0 ]]; then cleanup=PASS; else cleanup=FAIL; fi
printf '%s\n' "$ec" > "$out/exit_code.txt"
printf '%s\n' "$cleanup" > "$out/container_cleanup_status.txt"
python3 - "$out" "$rm_ec" "$inspect_ec" "$docker_ec" "$cleanup" <<'PY'
import json, pathlib, sys
out, rm_ec, inspect_ec, docker_ec, cleanup = sys.argv[1:]
pathlib.Path(out, "container_cleanup_status.json").write_text(json.dumps({
    "schema": "tag_ch2_c4_3_container_cleanup_v2",
    "docker_rm_returncode": int(rm_ec),
    "container_inspect_returncode_after_rm": int(inspect_ec),
    "docker_service_returncode": int(docker_ec),
    "container_absent": int(inspect_ec) != 0,
    "docker_service_available": int(docker_ec) == 0,
    "status": cleanup,
}, indent=2, sort_keys=True) + "\n")
PY
if [[ -d "$out/attempt" ]]; then python3 scripts/c4/verify_single_episode_capture.py --attempt-root "$out/attempt" --capture-configuration TAG_CH2_C4_3_PILOT_CAPTURE_CONFIGURATION_V3.json --output "$out/post_cleanup_verification.json" > "$out/post_cleanup_verification.log" 2>&1 || true; fi
exit "$ec"
