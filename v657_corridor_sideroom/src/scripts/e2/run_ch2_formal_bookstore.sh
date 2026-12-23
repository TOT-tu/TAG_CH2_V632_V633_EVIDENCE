#!/usr/bin/env bash
# Host wrapper; all ROS behavior uses the existing Capture -> E2 -> E1 chain.
set -euo pipefail
formal_slot=
v641=false
unset TAG_CH2_V641_REFERENCE
mode=; deployment=; evidence=; run_id=; algorithm=; seed=; start_selector=S0; scene=bookstore; repetition=1; plan_key=; offline_e1_manifest=; policy_mode=off; runtime_checkout=; identity_registry=; engineering_pilot=false; candidate_gain_exponent=0.0
while (($#)); do
  case "$1" in
    --preflight|--offline-preflight|--calibration-preflight|--calibration|--real-execution-authorized|--readiness-only) [[ -z "$mode" ]] || { echo EXECUTION_MODE_CONFLICT >&2; exit 2; }; mode=$1; shift ;;
    --deployment) deployment=$2; shift 2 ;;
    --evidence) evidence=$2; shift 2 ;;
    --run-id) run_id=$2; shift 2 ;;
    --algorithm) algorithm=$2; shift 2 ;;
    --seed) seed=$2; shift 2 ;;
    --start) start_selector=$2; shift 2 ;;
    --endgame) policy_mode=$2; shift 2 ;;
    --candidate-gain-exponent) candidate_gain_exponent=$2; shift 2 ;;
    --runtime-checkout) runtime_checkout=$2; shift 2 ;;
    --identity-registry) identity_registry=$2; shift 2 ;;
    --scene) scene=$2; shift 2 ;;
    --repetition) repetition=$2; shift 2 ;;
    --plan-key) plan_key=$2; shift 2 ;;
    --offline-e1-manifest) offline_e1_manifest=$2; shift 2 ;;
    --v641-pilot) v641=true; shift ;;
    --formal-slot) formal_slot=$2; shift 2 ;;
    --engineering-pilot) engineering_pilot=true; shift ;;
    *) echo UNKNOWN_ARGUMENT:"$1" >&2; exit 2 ;;
  esac
done
[[ -n "$mode" && -n "$evidence" && -n "$run_id" && -n "$algorithm" && -n "$seed" ]] || { echo REQUIRED_ARGUMENT_MISSING >&2; exit 2; }
[[ "$policy_mode" == off ]] || { echo FORMAL_ENDGAME_OFF_REQUIRED >&2; exit 2; }
[[ "$evidence" = /* && "$run_id" =~ ^[1-9][0-9]*$ && "$seed" =~ ^[0-9]+$ ]]
[[ "$repetition" == 1 || "$repetition" == 2 ]] || { echo REPETITION_INVALID >&2; exit 2; }
[[ "$scene" == bookstore || "$scene" == corridor ]] || { echo SCENE_INVALID >&2; exit 2; }
if [[ "$mode" != --offline-preflight ]]; then
  [[ -n "$deployment" && "$deployment" = /* ]] || { echo DEPLOYMENT_ARGUMENT_MISSING >&2; exit 2; }
  [[ -z "$offline_e1_manifest" ]] || { echo OFFLINE_E1_MANIFEST_MODE_INVALID >&2; exit 2; }
fi
if [[ "$engineering_pilot" == true ]]; then
  [[ "$mode" == --preflight || "$mode" == --real-execution-authorized ]] || { echo ENGINEERING_PILOT_MODE_INVALID >&2; exit 2; }
fi
if [[ "$mode" == --calibration || "$mode" == --calibration-preflight ]]; then
  [[ "$algorithm" == ours ]] || { echo CALIBRATION_OURS_ONLY >&2; exit 2; }
  episode_prefix=CH2_CALIBRATION
  calibration_flag=(--calibration-only)
  [[ "$mode" == --calibration ]] && inner_mode=--real-execution-authorized || inner_mode=--preflight
else
  episode_prefix=CH2_FORMAL
  calibration_flag=()
  inner_mode="$mode"
fi
engineering_flag=()
[[ "$engineering_pilot" == true ]] && engineering_flag=(--engineering-pilot)
cge_flag=(--candidate-gain-exponent "$candidate_gain_exponent")
repo=$(cd "$(dirname "$0")/../.." && pwd)
cd "$repo"
if [[ -n "$formal_slot" ]]; then
  [[ "$mode" == --real-execution-authorized && "$engineering_pilot" == false &&
     "$candidate_gain_exponent" == 0.0 && -z "$identity_registry" ]] || {
    echo FORMAL_SLOT_MODE_CONFLICT >&2; exit 78;
  }
  python3 -m scripts.e2.formal_slot "$formal_slot" "$scene" "$start_selector" "$algorithm" \
    "$run_id" "$seed" "$repetition" "$plan_key" "$evidence" || exit 78
  engineering_flag=(--formal-slot "$formal_slot")
elif [[ "$run_id" =~ ^635(00[1-9]|0[1-9][0-9]|1[01][0-9]|120)$ || "$evidence" == /home/robot/TAG_CH2_V635/runs/* ]]; then
  echo FORMAL_SLOT_REQUIRED >&2; exit 78
fi
# Coverage is a post-Episode metric now.  Start admission is based on the
# identity, parameter, readiness, Collector, and G0-G8 gates below; it does
# not depend on an end-of-Episode map or the historical S1 reference.
if [[ "$mode" == --offline-preflight ]]; then
  [[ ! -e "$evidence" ]] || { echo EVIDENCE_PATH_ALREADY_EXISTS >&2; exit 78; }
  for suffix in static_gate.json identity_manifest.json identity.json offline_preflight_result.json; do
    [[ ! -e "$evidence.$suffix" ]] || { echo EVIDENCE_PATH_ALREADY_EXISTS >&2; exit 78; }
  done
  mkdir -p "$evidence"
  explorer=/home/robot/frontier_exploration_ros2
  algorithm_sha=$(git rev-parse HEAD)
  explorer_sha=$(git -C "$explorer" rev-parse HEAD)
  case "$scene" in
    bookstore) world=/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/bookstore/bookstore.world ;;
    corridor) world=/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/corridor/corridor.world ;;
  esac
  case "$algorithm" in
    original) algorithm_id=ORIGINAL_MRTSP; strategy=original_mrtsp ;;
    heuristic) algorithm_id=HEURISTIC_DP_ONLINE; strategy=heuristic_dp ;;
    ours) algorithm_id=TWO_STAGE_OURS_ONLINE; strategy=two_stage_ours ;;
    full_plancost_dp) algorithm_id=FULL_PLANCOST_DP_V1; strategy=FULL_PLANCOST_DP_V1 ;;
    full_plancost_da) algorithm_id=FULL_PLANCOST_DA_V1; strategy=FULL_PLANCOST_DA_V1 ;;
    full_plancost_direction) algorithm_id=FULL_PLANCOST_DIRECTION_V1; strategy=FULL_PLANCOST_DIRECTION_V1 ;;
    full_plancost|full_plancost_da_direction) algorithm_id=FULL_PLANCOST_DA_DIRECTION_V1; strategy=FULL_PLANCOST_DA_DIRECTION_V1 ;;
    *) echo ALGORITHM_INVALID >&2; exit 2 ;;
  esac
  plan_args=()
  [[ -n "$plan_key" ]] && plan_args+=(--plan-key "$plan_key")
  python3 -m scripts.e2.validate_ch2_formal_bookstore --repo "$repo" --explorer "$explorer" \
    --world "$world" --algorithm "$algorithm" --strategy "$strategy" \
    --algorithm-sha "$algorithm_sha" --explorer-sha "$explorer_sha" --seed "$seed" \
    --scene "$scene" --start "$start_selector" --repetition "$repetition" "${plan_args[@]}" \
    --candidate-gain-exponent "$candidate_gain_exponent" --output "$evidence.static_gate.json"
  episode_start_identity="$evidence.identity_manifest.json"
  if [[ "$scene" == bookstore ]]; then
    start_name=${start_selector#B}
    [[ "$start_name" == "$start_selector" ]] || start_name="S$start_name"
  else
    start_name="$start_selector"
  fi
  episode_id="CH2_FORMAL_${algorithm_id}_${scene}_${start_name}_$run_id"
  [[ "$scene" == bookstore ]] && episode_id="CH2_FORMAL_${algorithm_id}_${start_name}_$run_id"
  gate_plan_key=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["plan_key"])' "$evidence.static_gate.json")
  [[ -z "$plan_key" ]] && plan_key="$gate_plan_key"
  [[ "$plan_key" == "$gate_plan_key" ]] || { echo PLAN_KEY_MISMATCH >&2; exit 78; }
  python3 - "$evidence.static_gate.json" "$episode_start_identity" "$algorithm_id" "$strategy" \
    "$repetition" "$seed" "$plan_key" "$episode_id" "$run_id" "$evidence" <<'PYID'
import json, pathlib, sys
from scripts.e2.multistart_contract import bind_episode_identity
gate_path, output, algorithm_id, strategy, repetition, seed, plan_key, episode_id, run_id, evidence = sys.argv[1:]
gate = json.loads(pathlib.Path(gate_path).read_text())
identity = bind_episode_identity(gate["start_identity"], algorithm_id=algorithm_id,
    strategy=strategy, repetition=int(repetition), seed=int(seed), plan_key=plan_key,
    episode_id=episode_id, run_id=int(run_id), evidence_path=pathlib.Path(evidence))
pathlib.Path(output).write_text(json.dumps(identity, indent=2, sort_keys=True) + "\n")
PYID
  identity_args=()
  identity_registry=${identity_registry:-$evidence.identity_registry.json}
  identity_args=(--registry "$identity_registry" --identity-manifest "$episode_start_identity")
  python3 scripts/c4/check_and_reserve_run_identity.py --run-id "$run_id" \
    --episode-id "$episode_id" --output "$evidence" "${identity_args[@]}" >"$evidence.identity.json"
  if [[ -n "$offline_e1_manifest" ]]; then
    [[ "$offline_e1_manifest" = /* ]] || { echo OFFLINE_E1_MANIFEST_PATH_NOT_ABSOLUTE >&2; exit 78; }
    [[ -f "$offline_e1_manifest" ]] || { echo OFFLINE_E1_MANIFEST_MISSING >&2; exit 78; }
    scene_sha=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["start_identity"]["world_sha256"])' "$evidence.static_gate.json")
    bash scripts/e2/run_e2_experiment.sh --preflight --algorithm-id "$algorithm_id" \
      --episode-id "$episode_id" --output "$evidence/episode" \
      --configuration scripts/e2/e2_pilot_configuration.json --scene "$scene" \
      --start-name "$start_name" --start-alias "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["start_alias"])' "$evidence.static_gate.json")" \
      --scene-sha "$scene_sha" --source-revision "$explorer_sha" \
      --deployment-manifest "$offline_e1_manifest" --lifecycle-gate-mode persistent \
      --repetition "$repetition" --seed "$seed" --plan-key "$plan_key" \
      --identity-manifest "$episode_start_identity" \
      --ours-endgame-policy-mode off --candidate-gain-exponent "$candidate_gain_exponent"
  fi
  python3 - "$evidence/offline_preflight_result.json" "$algorithm_id" "$algorithm_sha" "$explorer_sha" <<'PYOFF'
import json, pathlib, sys
pathlib.Path(sys.argv[1]).write_text(json.dumps({
    'schema':'tag_ch2_formal_bookstore_offline_preflight_v1',
    'status':'STATIC_ONLY', 'algorithm_id':sys.argv[2],
    'endgame':'NOT_APPLICABLE' if sys.argv[2]=='ORIGINAL_MRTSP' else 'off',
    'algorithm_source_sha':sys.argv[3], 'explorer_source_sha':sys.argv[4],
    'gazebo_started':False, 'explorer_start_sent':False,
    'compute_path_to_pose_submissions':0, 'navigate_to_pose_submissions':0,
    'collector_runtime_started':False, 'evidence_scope':'OFFLINE_ONLY'},
    indent=2, sort_keys=True)+'\n')
PYOFF
  python3 - "$evidence/offline_preflight_result.json" "$evidence/episode/preflight_forwarding_status.json" "$evidence/episode" <<'PYRESULT'
import json, pathlib, sys
result_path, forwarding_path, episode_root = map(pathlib.Path, sys.argv[1:])
result = json.loads(result_path.read_text())
if forwarding_path.is_file():
    forwarding = json.loads(forwarding_path.read_text())
    request = json.loads((episode_root / "episode_request.json").read_text())
    result.update(status="PASS" if forwarding.get("status") == "PASS" else "FAIL",
                  e2_e1_preflight=forwarding,
                  episode_request_path=str(episode_root / "episode_request.json"),
                  real_ros_start_count=request.get("real_ros_start_count"),
                  real_action_submission_count=request.get("real_action_submission_count"))
    result["evidence_scope"] = "SYNTHETIC_DEPLOYMENT_MANIFEST_E1_PREFLIGHT"
    result_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
PYRESULT
  exit 0
fi
if [[ "$mode" == --readiness-only || "$engineering_pilot" == true || -n "$formal_slot" ]]; then
  case "$scene:$start_selector" in
    bookstore:B0|bookstore:S0) start_name=S0; start_alias=B0 ;;
    bookstore:B1|bookstore:S1) start_name=S1; start_alias=B1 ;;
    bookstore:B2|bookstore:S2) start_name=S2; start_alias=B2 ;;
    corridor:C0) start_name=C0; start_alias=C0 ;;
    corridor:C1) start_name=C1; start_alias=C1 ;;
    corridor:C2) start_name=C2; start_alias=C2 ;;
    *) echo REAL_SCENE_OR_START_NOT_AUTHORIZED_BY_OFFLINE_ONLY_TASK >&2; exit 78 ;;
  esac
else
  if [[ "$scene" != bookstore || "$start_selector" != S0 && "$start_selector" != S1 ]]; then
    echo "REAL_SCENE_OR_START_NOT_AUTHORIZED_BY_OFFLINE_ONLY_TASK" >&2
    exit 78
  fi
  start_name="$start_selector"
  start_alias="B${start_name#S}"
fi
if "$v641"; then
  [[ "$engineering_pilot" == true && -z "$formal_slot" && "$algorithm" == full_plancost_da_direction &&
     "$candidate_gain_exponent" == 0.0 && "$evidence" == "/home/robot/TAG_CH2_V641/runs/$run_id" ]] || exit 78
  TAG_CH2_V641_REFERENCE=$(python3 -m scripts.e2.v641_pilot "$run_id" "$scene" "$start_alias" "$repetition" "$seed")
  export TAG_CH2_V641_REFERENCE
  episode_prefix=CH2_V641_PILOT
fi

[[ ! -e "$evidence" ]] || { echo EVIDENCE_PATH_ALREADY_EXISTS >&2; exit 78; }
for suffix in geometry.json readiness_final.json identity_manifest.json static_gate.json identity.json container_prestart_state.json runtime_environment_comparison.json spawn_override_manifest.json container.log container_state.json container_remove.log cleanup.txt attach.json interrupt stop.log before_stop.json blocked before_remove.txt after_remove.txt after_remove.log prestart_rejected_cleanup.log; do
  [[ ! -e "$evidence.$suffix" && ! -L "$evidence.$suffix" ]] || { echo EVIDENCE_PATH_ALREADY_EXISTS >&2; exit 78; }
done
[[ "$algorithm" == original || "$algorithm" == heuristic || "$algorithm" == ours || "$algorithm" == full_plancost || "$algorithm" == full_plancost_dp || "$algorithm" == full_plancost_da || "$algorithm" == full_plancost_direction || "$algorithm" == full_plancost_da_direction ]]
[[ "$seed" =~ ^[0-9]+$ ]]
[[ "$run_id" != 75001 && "$run_id" != 76002 && "$run_id" != 77002 && "$run_id" != 78002 ]]
explorer=/home/robot/frontier_exploration_ros2
algorithm_sha=$(git rev-parse HEAD)
explorer_sha=$(git -C "$explorer" rev-parse HEAD)
runtime_checkout=${runtime_checkout:-$repo}
[[ "$runtime_checkout" = /* && -d "$runtime_checkout/.git" ]]
runtime_sha=$(git -C "$runtime_checkout" rev-parse HEAD)
manifest_sha=$(python3 - "$deployment/deployment_manifest.json" <<'PY'
import json,sys
print(json.load(open(sys.argv[1]))['algorithm_source_sha'])
PY
)
[[ "$runtime_sha" == "$manifest_sha" ]] || {
  echo DEPLOYMENT_MANIFEST_SHA_MISMATCH >&2; exit 78;
}
prod_paths=(
  scripts/e2/v641_pilot.py docs/chapter2/v634/plan.jsonl scripts/e2/formal_slot.py scripts/e2/formal_landmarks.py scripts/e2/formal_seed.py
  src CMakeLists.txt package.xml
  scripts/e1/e1_runtime_readiness.py scripts/e1/readiness_responses.py
  scripts/e1/oracle_evidence.py scripts/e1/run_e1_online.sh scripts/e1/prestart_parameter_gate.py scripts/e1/runtime_guards.py
  scripts/e2/run_ch2_formal_bookstore.sh scripts/e2/validate_ch2_formal_bookstore.py scripts/e2/multistart_contract.py
  scripts/e2/formal_runtime_environment.py scripts/e2/formal_attach.py
  scripts/e2/scene_start_audit.py scripts/e2/scene_roi_reference.py
  scripts/e2/bookstore_coverage_reference.py scripts/e2/verify_bookstore_spawn_clearance.py
  scripts/e2/tag_ch2_simple_map_coverage_evaluator.py scripts/e2/evaluate_ch2_calibration_map.py
  scripts/e2/formal_episode_artifacts.py
  scripts/e2/e2_experiment_config.py scripts/e2/finalize_episode_metrics.py
  scripts/c4/check_and_reserve_run_identity.py scripts/e2/read_gazebo_entity_pose.py
  scripts/e2/config/bookstore_multistart_starts.json scripts/e2/config/bookstore_roi_definition.json
  scripts/e2/config/corridor_multistart_starts.json scripts/e2/config/corridor_roi_definition.json
  scripts/e2/config/original_mrtsp_explorer.yaml
  scripts/e2/config/fastdds_udp.xml
  scripts/e2/nav_stall_observer_bookstore_velocity_v1.json
  scripts/e2/run_e2_experiment.sh scripts/e2/capture_e2_runner.py scripts/e2/prepare_multistart_spawn.py
  scripts/e2/collect_episode_metrics.py scripts/e2/nav_stall_observer.py scripts/e2/e2_pilot_configuration.json
  scripts/e2/config/tag_ch2_online_explorer_heuristic.yaml
  scripts/e2/config/tag_ch2_online_explorer_ours.yaml
  scripts/e2/config/tag_ch2_online_explorer_full_plancost_dp.yaml
  scripts/e2/config/tag_ch2_online_explorer_full_plancost_da.yaml
  scripts/e2/config/tag_ch2_online_explorer_full_plancost_direction.yaml
  scripts/e2/config/tag_ch2_online_explorer_full_plancost_da_direction.yaml
)
# Git diff cannot see newly supplied production files outside the index.
check_production_tree() {
  local tree=$1 role=$2 extras
  if ! git -C "$tree" diff --quiet HEAD -- "${prod_paths[@]}"; then
    echo "PRODUCTION_SOURCE_DIRTY_UNCOMMITTED:$role" >&2; exit 78
  fi
  if ! extras=$(git -C "$tree" ls-files --others --exclude-standard -- "${prod_paths[@]}"); then
    echo "PRODUCTION_SOURCE_SCAN_FAILED:$role" >&2; exit 78
  fi
  if [[ -n "$extras" ]]; then
    echo "PRODUCTION_SOURCE_UNTRACKED:$role:$extras" >&2; exit 78
  fi
}
check_production_tree "$repo" repo
check_production_tree "$runtime_checkout" runtime_checkout
set +e
diff_output=$(git -C "$repo" diff --name-only "$runtime_sha" "$algorithm_sha" -- "${prod_paths[@]}" 2>&1)
diff_rc=$?
set -e
if [[ "$diff_rc" -ne 0 ]]; then
  echo "DEPLOYMENT_SOURCE_DIFF_FAILED:$diff_output" >&2; exit 78
fi
if [[ "$v641" == true && "$run_id" == 641006 && "$runtime_sha" == 6480f61cc9ee62ac819e08371302ea5bfc926296 ]]; then
  lock=docs/chapter2/v641/recovery.sha256
  git show "HEAD:$lock" | cmp -s - "$lock" || exit 78
  [[ "$diff_output" == "$(cut -c67- "$lock")" ]] || exit 78
  sha256sum --quiet -c "$lock" || exit 78
elif [[ -n "$diff_output" ]]; then
  # V6.35E: allow only the four hash-pinned host/pose scripts against the frozen runtime.
  lock=scripts/e2/v635/pose-overlay.sha256
  if [[ -z "$formal_slot" || "$runtime_sha" != 3ddaef61fe51986ed3ae5f58af3bc4f7102c25a1 ]] ||
     ! git show "HEAD:$lock" | cmp -s - "$lock" ||
     [[ "$diff_output" != "$(cut -c67- "$lock")" ]] ||
     ! sha256sum --quiet -c "$lock"; then
    echo "PRODUCTION_SOURCE_DELTA_FROM_DEPLOYMENT:$diff_output" >&2; exit 78
  fi
fi
if [[ "$algorithm" == original ]]; then
  algorithm_id=ORIGINAL_MRTSP
  strategy=original_mrtsp
  lightweight_flag=()
elif [[ "$algorithm" == heuristic ]]; then
  algorithm_id=HEURISTIC_DP_ONLINE
  strategy=heuristic_dp
  lightweight_flag=(--enable-lightweight-raw-cost-currency)
elif [[ "$algorithm" == full_plancost_dp ]]; then
  algorithm_id=FULL_PLANCOST_DP_V1
  strategy=FULL_PLANCOST_DP_V1
  lightweight_flag=()
elif [[ "$algorithm" == full_plancost_da ]]; then
  algorithm_id=FULL_PLANCOST_DA_V1
  strategy=FULL_PLANCOST_DA_V1
  lightweight_flag=()
elif [[ "$algorithm" == full_plancost_direction ]]; then
  algorithm_id=FULL_PLANCOST_DIRECTION_V1
  strategy=FULL_PLANCOST_DIRECTION_V1
  lightweight_flag=()
elif [[ "$algorithm" == full_plancost || "$algorithm" == full_plancost_da_direction ]]; then
  algorithm_id=FULL_PLANCOST_DA_DIRECTION_V1
  strategy=FULL_PLANCOST_DA_DIRECTION_V1
  lightweight_flag=()
else
  algorithm_id=TWO_STAGE_OURS_ONLINE
  strategy=two_stage_ours
  lightweight_flag=(--enable-lightweight-raw-cost-currency)
fi
world="/home/robot/autonomous-exploration-demo-benchmark/simulation/worlds/$scene/$scene.world"
plan_args=()
[[ -n "$plan_key" ]] && plan_args+=(--plan-key "$plan_key")
python3 -m scripts.e2.validate_ch2_formal_bookstore --repo "$repo" --explorer "$explorer" \
  "${plan_args[@]}" \
  --world "$world" --algorithm "$algorithm" --strategy "$strategy" \
  --algorithm-sha "$algorithm_sha" --explorer-sha "$explorer_sha" --seed "$seed" \
  --scene "$scene" --start "$start_name" --repetition "$repetition" \
  --candidate-gain-exponent "$candidate_gain_exponent" \
  --output "$evidence.static_gate.json"
gate_plan_key=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["plan_key"])' "$evidence.static_gate.json")
if [[ -z "$plan_key" ]]; then plan_key="$gate_plan_key"; fi
[[ "$plan_key" == "$gate_plan_key" ]] || { echo PLAN_KEY_MISMATCH >&2; exit 78; }
episode_id="${episode_prefix}_${algorithm_id}_${start_name}_$run_id"
if [[ "$scene" == corridor ]]; then episode_id="${episode_prefix}_${algorithm_id}_corridor_${start_name}_$run_id"; fi
episode_start_identity="$evidence.identity_manifest.json"
python3 - "$evidence.static_gate.json" "$episode_start_identity" "$algorithm_id" "$strategy" \
  "$repetition" "$seed" "$plan_key" "$episode_id" "$run_id" "$evidence" <<'PYID'
import json, pathlib, sys
from scripts.e2.multistart_contract import bind_episode_identity
gate_path, output, algorithm_id, strategy, repetition, seed, plan_key, episode_id, run_id, evidence = sys.argv[1:]
gate = json.loads(pathlib.Path(gate_path).read_text())
identity = bind_episode_identity(gate["start_identity"], algorithm_id=algorithm_id,
    strategy=strategy, repetition=int(repetition), seed=int(seed), plan_key=plan_key,
    episode_id=episode_id, run_id=int(run_id), evidence_path=pathlib.Path(evidence))
pathlib.Path(output).write_text(json.dumps(identity, indent=2, sort_keys=True) + "\n")
PYID
if [[ -n "$formal_slot" ]]; then
  python3 - "$formal_slot" "$episode_start_identity" <<'PYROW'
import json, sys
from scripts.e2.formal_slot import verify_binding
verify_binding(sys.argv[1], json.load(open(sys.argv[2])))
PYROW
fi
if [[ -n "$formal_slot" || "$scene" == corridor || "$start_name" == S2 || "$start_name" == S1 ]]; then
  python3 -m scripts.e2.scene_start_audit --scene "$scene" --start "$start_name" >"$evidence.geometry.json" || {
    echo START_GEOMETRY_REJECTED >&2; exit 78;
  }
fi
graphics=$(python3 -c 'from scripts.e2.formal_runtime_environment import EXPECTED, HOST_AUTHORITY; print(EXPECTED["DISPLAY"], HOST_AUTHORITY, EXPECTED["XAUTHORITY"])')
read -r host_display host_xauthority container_xauthority <<<"$graphics"
readonly host_display host_xauthority container_xauthority
# Bound daemon calls even during cleanup. Attached execution has its own clock.
docker() { timeout -k 5 45 docker "$@"; }
image=autonomous-exploration-benchmark:jazzy-harmonic
image_id=$(docker image inspect "$image" --format '{{.Id}}')
[[ "$image_id" == sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59 ]]
[[ -f "$deployment/deployment_manifest.json" ]]
mkdir -p "$(dirname "$evidence")"
python3 scripts/c4/check_and_reserve_run_identity.py --run-id "$run_id" \
  --episode-id "$episode_id" --output "$evidence" --identity-manifest "$episode_start_identity" >"$evidence.identity.json"
if [[ "$mode" == --real-execution-authorized || "$mode" == --calibration || "$mode" == --readiness-only ]]; then
  DISPLAY="$host_display" XAUTHORITY="$host_xauthority" timeout -k 2 15 xdpyinfo >/dev/null || { echo BLOCKED_X11_ACCESS >&2; exit 78; }
  running=$(docker ps --format '{{.Names}}')
  if grep -Eq '^tag_ch2.*(pilot|runtime|formal|calibration)' <<<"$running"; then
    echo RUNTIME_CONTAINER_CONFLICT >&2
    exit 78
  fi
fi
[[ "$mode" == --calibration || "$mode" == --calibration-preflight ]] && container="tag_ch2_calibration_${start_name,,}_${run_id}" || container="tag_ch2_formal_${start_name,,}_${run_id}"
if ! container_id=$(docker create --name "$container" --runtime runc --network bridge --shm-size 1g \
  -v "$repo:/workspace/tag_ch2_ws:ro" -v "$explorer:/workspace/frontier_exploration_ros2:ro" \
  -v "$runtime_checkout:/runtime_source:ro" \
  -v "$deployment:/validation:ro" -v "$(dirname "$evidence"):/evidence_parent:rw" \
  -v /tmp/.X11-unix:/tmp/.X11-unix:rw \
  -v "$host_xauthority:$container_xauthority:ro" \
  -e DISPLAY="$host_display" -e XAUTHORITY="$container_xauthority" -e ROS_DOMAIN_ID=223 -e ROS_LOCALHOST_ONLY=0 \
  -e FASTRTPS_DEFAULT_PROFILES_FILE=/workspace/tag_ch2_ws/scripts/e2/config/fastdds_udp.xml \
  -e LIBGL_ALWAYS_SOFTWARE=0 -e QT_X11_NO_MITSHM=1 -e NVIDIA_DRIVER_CAPABILITIES=all \
  -e TAG_CH2_OVERLAY=/validation -e TAG_CH2_IMAGE_ID="$image_id" \
  -e TAG_CH2_BENCHMARK_WORLDS=/opt/benchmark_ws/simulation/worlds \
  -e TAG_CH2_ALGORITHM_RUNTIME_SHA="$runtime_sha" -e TAG_CH2_EXPLORER_RUNTIME_SHA="$explorer_sha" \
  -e TAG_CH2_ALGORITHM_CHECKOUT=/runtime_source \
  -e TAG_CH2_V641_REFERENCE="${TAG_CH2_V641_REFERENCE:-}" \
  -e TAG_CH2_FORMAL_SLOT="$formal_slot" \
  -e TAG_CH2_FORMAL_SEED="$seed" \
  -e TAG_CH2_EVIDENCE_OWNER_UID="$(id -u)" -e TAG_CH2_EVIDENCE_OWNER_GID="$(id -g)" \
  -e GIT_CONFIG_COUNT=2 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws \
  -e GIT_CONFIG_KEY_1=safe.directory -e GIT_CONFIG_VALUE_1=/workspace/frontier_exploration_ros2 \
  "$image" bash -lc '
    set -eo pipefail
    source /opt/ros/jazzy/setup.bash
    source /opt/benchmark_ws/install/setup.bash
    source /validation/install/setup.bash
    cd /workspace/tag_ch2_ws
    python3 scripts/e2/prepare_multistart_spawn.py --disable-rviz --scene "$7" --start "$4" \
      --config "scripts/e2/config/${7}_multistart_starts.json" \
      --output "/evidence_parent/$2.spawn_override_manifest.json"
    bash -n /opt/benchmark_ws/launch.sh
    if [[ "$1" == --readiness-only ]]; then
      glxinfo -B || { echo BLOCKED_X11_ACCESS >&2; exit 78; }
    elif [[ "$1" == --real-execution-authorized ]]; then glxinfo -B; fi
    exec python3 scripts/e2/capture_e2_runner.py --run-id "$3" --require-runtime-fingerprint \
      --evidence-root "/evidence_parent/$2" -- bash scripts/e2/run_e2_experiment.sh "$1" \
      --algorithm-id "$5" --episode-id "$8" \
      --output "/evidence_parent/$2/episode" --configuration scripts/e2/e2_pilot_configuration.json \
      --scene "$7" --start-name "$4" --start-alias "$9" \
      --repetition "${10}" --seed "${11}" --plan-key "${12}" \
      --identity-manifest "/evidence_parent/$2.identity_manifest.json" \
      --scene-sha "$(sha256sum "/opt/benchmark_ws/simulation/worlds/$7/$7.world" | cut -d " " -f1)" \
      --source-revision "$TAG_CH2_EXPLORER_RUNTIME_SHA" \
      --deployment-manifest /validation/deployment_manifest.json --lifecycle-gate-mode persistent \
      --ours-endgame-policy-mode off "${@:13}" --enable-nav-stall-observer \
      --nav-stall-observer-config scripts/e2/nav_stall_observer_bookstore_velocity_v1.json \
      --enable-raw-costmap-pair-observability
  ' pilot "$inner_mode" "$(basename "$evidence")" "$run_id" "$start_name" "$algorithm_id" "$episode_prefix" "$scene" "$episode_id" "$start_alias" "$repetition" "$seed" "$plan_key" "${lightweight_flag[@]}" "${calibration_flag[@]}" "${engineering_flag[@]}" "${cge_flag[@]}"); then
  echo CREATE_FAILED >&2
  exit 78
fi
[[ "$container_id" =~ ^[0-9a-f]{64}$ ]] || { echo INVALID_CONTAINER_ID >&2; exit 78; }

# Never remove by name. Confirm ownership and an inactive state independently.
cleanup_owned() {
  local phase=$1 log=$2 listing line id name state extra owned=false
  remove_rc=125 absent_rc=0 absent_verified=false
  if listing=$(docker ps -a --no-trunc --format '{{.ID}} {{.Names}} {{.State}}'); then
    printf '%s\n' "$listing" >"$evidence.before_remove.txt"
    while read -r id name state extra; do
      if [[ "$id" == "$container_id" && "$name" == "$container" && -z "$extra" ]]; then
        if [[ "$state" == created || ( "$phase" == finished && "$state" == exited ) ]]; then owned=true; fi
      fi
    done <<<"$listing"
  fi
  if [[ "$owned" == true && "$phase" != conflict ]]; then
    if docker rm "$container_id" >"$log" 2>&1; then remove_rc=0; else remove_rc=$?; fi
    if docker inspect "$container_id" >"$evidence.after_remove.log" 2>&1; then absent_rc=0; else absent_rc=$?; fi
    if listing=$(docker ps -a --no-trunc --format '{{.ID}} {{.Names}} {{.State}}'); then
      printf '%s\n' "$listing" >"$evidence.after_remove.txt"
      if [[ "$absent_rc" == 1 ]]; then absent_verified=true; fi
      while read -r id name state extra; do
        [[ -z "$id" ]] && continue
        if [[ ! "$id" =~ ^[0-9a-f]{64}$ || -z "$name" || -z "$state" || -n "$extra" || "$id" == "$container_id" || "$name" == "$container" ]]; then
          absent_verified=false
        fi
      done <<<"$listing"
    fi
  fi
  printf 'run_exit=%s remove_exit=%s absent_exit=%s\n' "$run_rc" "$remove_rc" "$absent_rc" >"$evidence.cleanup.txt"
  printf 'id=%s phase=%s inspect_exit=%s absent_verified=%s\n' "$container_id" "$phase" "$inspect_rc" "$absent_verified" >>"$evidence.cleanup.txt"
}
run_rc=NOT_STARTED
inspect_rc=0
docker inspect "$container_id" >"$evidence.container_prestart_state.json" || inspect_rc=$?
if [[ "$inspect_rc" != 0 ]] || ! python3 scripts/e2/formal_runtime_environment.py \
  --inspect "$evidence.container_prestart_state.json" --output "$evidence.runtime_environment_comparison.json" \
  --repo "$repo" --explorer "$explorer" --checkout "$runtime_checkout" --deployment "$deployment" \
  --parent "$(dirname "$evidence")" --id "$container_id" --name "$container" --mode="$mode"; then
  phase=prestart
  if [[ "$inspect_rc" == 0 ]] && ! python3 - "$evidence.container_prestart_state.json" "$container_id" "$container" <<'PYOWNER'
import json, sys
with open(sys.argv[1]) as stream:
    record, = json.load(stream)
if record["Id"] != sys.argv[2] or record["Name"] != "/" + sys.argv[3]:
    raise SystemExit(78)
PYOWNER
  then phase=conflict; fi
  cleanup_owned "$phase" "$evidence.prestart_rejected_cleanup.log"
  exit 78
fi
trap 'printf "%s\n" INTERRUPTED >"$evidence.interrupt"' INT TERM HUP
python3 scripts/e2/formal_attach.py "$container_id" "$evidence" &
monitor=$!
run_rc=0
wait "$monitor" || run_rc=$?
if [[ -f "$evidence.interrupt" ]]; then
  trap '' INT TERM HUP
  wait "$monitor" 2>/dev/null || true
  run_rc=78
fi
if [[ "$run_rc" != 0 ]]; then
  printf 'HOLD id=%s run_exit=%s Start=UNKNOWN Action=UNKNOWN Oracle=UNKNOWN\n' "$container_id" "$run_rc" >"$evidence.blocked"
  # An attached client exiting does not imply that its container exited.
  if docker inspect "$container_id" >"$evidence.before_stop.json" &&
    python3 - "$evidence.before_stop.json" "$container_id" "$container" <<'PYRUNNING'
import json, sys
with open(sys.argv[1]) as stream:
    record, = json.load(stream)
if not (record["Id"] == sys.argv[2] and record["Name"] == "/" + sys.argv[3]
        and record["State"]["Running"] is True and record["State"]["Status"] == "running"):
    raise SystemExit(78)
PYRUNNING
  then
    docker stop --time 20 "$container_id" >"$evidence.stop.log" 2>&1 || echo "stop_exit=$?" >>"$evidence.blocked"
  fi
fi
phase=finished
docker inspect "$container_id" >"$evidence.container_state.json" || inspect_rc=$?
if [[ "$inspect_rc" == 0 ]]; then
  python3 - "$evidence.container_state.json" "$container_id" "$container" <<'PYEND' || inspect_rc=$?
import json, sys
with open(sys.argv[1]) as stream:
    record, = json.load(stream)
if (record["Id"] != sys.argv[2] or record["Name"] != "/" + sys.argv[3]
        or record["State"]["Running"] is not False or record["State"]["Status"] != "exited"):
    raise SystemExit(78)
PYEND
  [[ "$inspect_rc" == 0 ]] || phase=conflict
fi
cleanup_owned "$phase" "$evidence.container_remove.log"
trap - INT TERM HUP
if [[ -f "$evidence.interrupt" ]]; then run_rc=78; fi
if [[ "$inspect_rc" != 0 || "$remove_rc" != 0 || "$absent_rc" != 1 || "$absent_verified" != true || "$run_rc" != 0 ]]; then
  printf 'HOLD inspect=%s remove=%s absent_rc=%s verified=%s run=%s\n' "$inspect_rc" "$remove_rc" "$absent_rc" "$absent_verified" "$run_rc" >>"$evidence.blocked"
fi
if [[ "$mode" == --readiness-only ]]; then
  python3 - "$evidence/episode/readiness_only_result.json" "$run_rc" "$remove_rc" "$absent_rc" "$absent_verified" "$evidence.readiness_final.json" "$inspect_rc" <<'PYREADINESS'
import json, pathlib, sys
import hashlib
path = pathlib.Path(sys.argv[1])
run_rc, remove_rc, absent_rc = map(int, sys.argv[2:5])
episode = path.parent
raw = b""
try:
    raw = path.read_bytes()
    result = json.loads(raw)
    if not isinstance(result, dict):
        result = {}
except (OSError, ValueError):
    result = {"schema": "tag_ch2_e2_readiness_only_v1"}
def indexed(root):
    try:
        record = json.loads((root / "critical_evidence_index.json").read_text())["files"][str(path.relative_to(root))]
        return bool(result) and path.is_file() and record["sha256"] == hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, KeyError, TypeError):
        return False
def read_json(name):
    try:
        return json.loads((episode / name).read_text())
    except (OSError, ValueError):
        return {}
request = read_json("episode_request.json")
metric_status = read_json("metric_finalization_status.json")
runner_status = read_json("runner_invocation_status.json")
checks = {
    "e2_e1_exit": run_rc == 0,
    "end_inspect": sys.argv[7] == "0",
    "container_remove": remove_rc == 0,
    "container_absent": absent_rc != 0 and sys.argv[5] == "true",
    "capture_index": indexed(episode.parent),
    "e1_index": indexed(episode),
    "explorer_start_withheld": result.get("explorer_start_sent") is False,
    "e1_cleanup": result.get("cleanup_status") == "PASS",
    "start_not_sent": result.get("start_request_state") == "NOT_SENT",
    "e2_mode": request.get("status") == "READINESS_ONLY",
    "e2_runner_exit": runner_status.get("runner_exit_code") == 0,
    "metrics_not_applicable": metric_status.get("metric_finalization_status") == "NOT_APPLICABLE",
    "formal_admission_not_granted": (
        metric_status.get("episode_final_admission") == "NOT_APPLICABLE"
        and request.get("formal_episode_admission") in ("UNDECIDED", "NOT_ADMITTED")),
}
passed = all(checks.values()) and result.get("status") == "READY_NO_START"
result.update(status="READY_NO_START" if passed else "FAILED",
              outer_exit_code=run_rc, container_remove_exit_code=remove_rc,
              container_absent_exit_code=absent_rc, outer_cleanup_checks=checks)
# Preserve both indexed E1 and Capture bytes. This sibling is the wrapper verdict.
result.update(schema="tag_ch2_readiness_final_v1", e1_result_sha256=hashlib.sha256(raw).hexdigest() if raw else None)
with pathlib.Path(sys.argv[6]).open("x") as output:
    output.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
if not passed:
    raise SystemExit(run_rc if run_rc != 0 else 78)
PYREADINESS
  exit 0
fi
[[ "$remove_rc" == 0 && "$absent_rc" != 0 && "$absent_verified" == true && "$inspect_rc" == 0 ]] || exit 78
if [[ -f "$evidence/episode/metrics/full_map_artifacts/artifact_manifest.json" ]]; then
  roi_args=(--roi "$repo/TAG_CH2_BOOKSTORE_SIMPLE_INDOOR_ROI_V1.json")
  if [[ -n "$formal_slot" || "$engineering_pilot" == true || "$scene" == corridor || "$start_name" == S2 ]]; then
    roi_args=(--scene "$scene" --start "$start_name")
  fi
  eval_stdout=$(mktemp)
  eval_stderr=$(mktemp)
  set +e
  python3 -m scripts.e2.tag_ch2_simple_map_coverage_evaluator \
    --episode-root "$evidence/episode" \
    "${roi_args[@]}" \
    --output "$evidence.coverage_evaluation.json" >"$eval_stdout" 2>"$eval_stderr"
  eval_rc=$?
  set -e
  python3 - "$evidence.coverage_evaluation_execution.json" "$eval_rc" "$eval_stdout" "$eval_stderr" "$evidence.coverage_evaluation.json" <<'PYPOSTEVAL'
import json, pathlib, sys
rc=int(sys.argv[2]); out=pathlib.Path(sys.argv[3]); err=pathlib.Path(sys.argv[4]); result=pathlib.Path(sys.argv[5])
payload={'schema':'tag_ch2_simple_map_coverage_execution_v1','status':'PASS' if rc==0 and result.is_file() else 'FAIL','exit_code':rc,'stdout':out.read_text(errors='replace')[:4096],'stderr':err.read_text(errors='replace')[:4096],'result_path':str(result)}
if rc != 0 or not result.is_file():
    result.write_text(json.dumps({'schema':'tag_ch2_simple_map_coverage_result_v1','status':'EVALUATION_FAILED','reason':'coverage evaluator exited non-zero; raw episode evidence retained','evaluator_exit_code':rc},indent=2,sort_keys=True)+'\n')
pathlib.Path(sys.argv[1]).write_text(json.dumps(payload,indent=2,sort_keys=True)+'\n')
PYPOSTEVAL
  rm -f "$eval_stdout" "$eval_stderr"
  if [[ -n "$formal_slot" ]]; then
    if [[ "$eval_rc" != 0 ]] || ! python3 -c 'import json,sys; sys.exit(json.load(open(sys.argv[1])).get("formal_coverage_qualification")!="FIXED_ROI_METRIC_QUALIFIED")' "$evidence.coverage_evaluation.json"; then
      echo HOLD_FORMAL_COVERAGE_UNVERIFIED >>"$evidence.blocked"
      exit 78
    fi
  fi
  [[ "$eval_rc" == 0 ]] || exit "$eval_rc"
else
  python3 - "$evidence.coverage_evaluation.json" "$mode" <<'PYPOST'
import json, pathlib, sys
pathlib.Path(sys.argv[1]).write_text(json.dumps({
    'schema':'tag_ch2_simple_map_coverage_result_v1',
    'status':'NOT_VERIFIED',
    'coverage_evaluation_status':('NOT_APPLICABLE_PRESTART' if sys.argv[2] == 'preflight' else 'NOT_VERIFIED_REAL_EPISODE_NO_ARTIFACT'),
    'reason':('No Episode artifact exists because this was a preflight' if sys.argv[2] == 'preflight' else 'Real Episode completed without a readable artifact manifest'),
    'execution_mode':sys.argv[2]}, indent=2, sort_keys=True)+'\n')
PYPOST
  if [[ -n "$formal_slot" ]]; then echo HOLD_FORMAL_MAP_MISSING >>"$evidence.blocked"; exit 78; fi
fi
exit "$run_rc"
