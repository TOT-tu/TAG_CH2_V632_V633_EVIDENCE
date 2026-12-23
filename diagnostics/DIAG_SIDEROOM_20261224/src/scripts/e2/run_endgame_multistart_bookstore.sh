#!/usr/bin/env bash
# Host wrapper; all ROS behavior uses the existing Capture -> E2 -> E1 chain.
set -euo pipefail
mode=${1:?--preflight or --real-execution-authorized}
deployment=${2:?absolute Debug validation workspace}
evidence=${3:?new absolute evidence root}
run_id=${4:?unique numeric run identity}
start_name=${5:?S1 or S2}
policy_mode=${6:?shadow or active}
[[ "$mode" == --preflight || "$mode" == --real-execution-authorized ]]
[[ "$deployment" = /* && "$evidence" = /* && ! -e "$evidence" && "$run_id" =~ ^[1-9][0-9]*$ ]]
[[ "$start_name" == S1 || "$start_name" == S2 ]]
[[ "$policy_mode" == shadow || "$policy_mode" == active ]]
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
  --episode-id "OURS_ENDGAME_BOOKSTORE_$run_id" --output "$evidence" >"$evidence.identity.json"
if [[ "$mode" == --real-execution-authorized ]]; then
  DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority xdpyinfo >/dev/null
  [[ -z "$(docker ps --format '{{.Names}}' | grep -E 'tag_ch2.*(pilot|runtime)' || true)" ]]
fi
container="tag_ch2_endgame_multistart_${run_id}"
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
    python3 scripts/e2/prepare_multistart_spawn.py --start "$4" \
      --config scripts/e2/config/bookstore_multistart_starts.json \
      --output "/evidence_parent/$2.spawn_override_manifest.json"
    bash -n /opt/benchmark_ws/launch.sh
    if [[ "$1" == --real-execution-authorized ]]; then glxinfo -B; fi
    exec python3 scripts/e2/capture_e2_runner.py --run-id "$3" --require-runtime-fingerprint \
      --evidence-root "/evidence_parent/$2" -- bash scripts/e2/run_e2_experiment.sh "$1" \
      --diagnostic-only --diagnostic-max-navigate-submissions 100 \
      --algorithm-id TWO_STAGE_OURS_ONLINE --episode-id "OURS_ENDGAME_BOOKSTORE_$3" \
      --output "/evidence_parent/$2/episode" --configuration scripts/e2/e2_pilot_configuration.json \
      --scene bookstore --source-revision "$TAG_CH2_EXPLORER_RUNTIME_SHA" \
      --deployment-manifest /validation/deployment_manifest.json --lifecycle-gate-mode persistent \
      --ours-endgame-policy-mode "$5" --enable-lightweight-raw-cost-currency --enable-nav-stall-observer \
      --nav-stall-observer-config scripts/e2/nav_stall_observer_config_v1.json \
      --enable-raw-costmap-pair-observability
  ' pilot "$mode" "$(basename "$evidence")" "$run_id" "$start_name" "$policy_mode" >/dev/null
# G0/G1: retain actual container configuration before any Benchmark can start.
docker inspect "$container" >"$evidence.container_prestart_state.json"
python3 - "$evidence.container_prestart_state.json" "$evidence.runtime_environment_comparison.json" "$mode" <<'PYG0' || { docker rm "$container" >"$evidence.prestart_rejected_cleanup.log" 2>&1; exit 78; }
import json, pathlib, sys
record=json.loads(pathlib.Path(sys.argv[1]).read_text())[0]
host=record['HostConfig']; env=dict(x.split('=',1) for x in record['Config']['Env'])
expected={'image_id':'sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59',
    'runtime':'runc','network':'bridge','shm_bytes':1073741824,'ROS_LOCALHOST_ONLY':'0',
    'DISPLAY':':0','XAUTHORITY':'/tmp/c1_xauth','LIBGL_ALWAYS_SOFTWARE':'0',
    'NVIDIA_DRIVER_CAPABILITIES':'all','QT_X11_NO_MITSHM':'1'}
actual={'image_id':record['Image'],'runtime':host['Runtime'],'network':host['NetworkMode'],
    'shm_bytes':host['ShmSize'],**{k:env.get(k,'NOT_VERIFIED') for k in expected if k not in {'image_id','runtime','network','shm_bytes'}}}
mounts=record['Mounts']
auth_readonly=any(m['Destination']=='/tmp/c1_xauth' and m['RW'] is False for m in mounts)
rows={k:{'historical':v,'actual':actual[k],'match':v==actual[k]} for k,v in expected.items()}
value={'schema':'tag_ch2_endgame_runtime_comparison_v1','comparison':rows,
    'xauthority_read_only':auth_readonly,'host_display_probe':'PASS' if sys.argv[3]=='--real-execution-authorized' else 'NOT_APPLICABLE',
    'ros_domain_id':env.get('ROS_DOMAIN_ID'),'historical_ros_domain_id':'223 (75001)',
    'configured_rmw':env.get('RMW_IMPLEMENTATION','<unset>'),'actual_rmw':'NOT_VERIFIED_UNTIL_CAPTURE_DIRECT_QUERY',
    'user_config':record['Config']['User'],'mounts':mounts,
    'expected_differences':['new source/build identities','isolated validation and evidence mounts','new run id','frozen Bookstore spawn override','endgame shadow/active'],
    'pass':all(r['match'] for r in rows.values()) and auth_readonly}
pathlib.Path(sys.argv[2]).write_text(json.dumps(value,indent=2)+'\n')
if not value['pass']: raise SystemExit('G0_RUNTIME_COMPARISON_FAILED')
PYG0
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
