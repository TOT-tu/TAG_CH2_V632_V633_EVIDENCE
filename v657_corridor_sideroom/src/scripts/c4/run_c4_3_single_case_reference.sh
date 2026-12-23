#!/usr/bin/env bash
set -euo pipefail

usage(){ echo "usage: $0 --problem DIR --authorization JSON --manifest-sha SHA --output DIR [--preflight|--execute]" >&2; }
problem= authorization= manifest_sha= output= mode=
while (($#)); do case "$1" in
  --problem) problem=$2; shift 2;;
  --authorization) authorization=$2; shift 2;;
  --manifest-sha) manifest_sha=$2; shift 2;;
  --output) output=$2; shift 2;;
  --preflight) mode=preflight; shift;;
  --execute) mode=execute; shift;;
  -h|--help) usage; exit 0;; *) usage; exit 2;;
esac; done
[[ -d "$problem" && -f "$authorization" && -n "$manifest_sha" && -n "$output" && -n "$mode" ]] || { usage; exit 2; }
[[ "$output" = /* && ! -e "$output" && ! -L "$output" ]] || { echo OUTPUT_MUST_BE_NEW >&2; exit 2; }
algorithm_sha=$(git -C /home/robot/tag_ch2_ws rev-parse HEAD)
python3 - "$problem" "$authorization" "$manifest_sha" "$output" "$mode" "$algorithm_sha" <<'PY'
import hashlib,json,sys,shutil
from pathlib import Path
root=Path.cwd();sys.path[:0]=[str(root/'scripts/c2'),str(root/'scripts/verification')]
from c1_problem_reader import read_c1_problem, plain
problem,auth_path,expected,out,mode,algorithm=sys.argv[1:]
p=Path(problem).resolve(); auth=Path(auth_path).resolve(); manifest=p/'problem_manifest.json'; actual=hashlib.sha256(manifest.read_bytes()).hexdigest()
loaded=read_c1_problem(p); m=int(plain(loaded.manifest)['candidate_count'])
record=json.loads(auth.read_text())
required=('task_id','problem_id','problem_manifest_sha256','problem_source','attempt_source','capture_event_source','capture_configuration_source','episode_id','attempt_id','run_id','session_id','batch_id','capture_sequence','M','K','case_category','expected_legal_relations','max_action_submissions','query_loop_deadline_s')
if any(k not in record for k in required): raise SystemExit('AUTHORIZATION_FIELD_MISSING')
if actual != expected or actual != record['problem_manifest_sha256']: raise SystemExit('MANIFEST_SHA_MISMATCH')
attempt_source=Path(record['attempt_source']).resolve()
if (loaded.problem_id != record['problem_id'] or str(p) != str(Path(record['problem_source']).resolve()) or
    attempt_source not in p.parents or not attempt_source.is_dir()):
    raise SystemExit('AUTHORIZED_PROBLEM_BINDING_INVALID')
if m != int(record['M']) or int(plain(loaded.manifest)['effective_horizon']) != int(record['K']): raise SystemExit('AUTHORIZED_SCALE_BINDING_INVALID')
if int(record['expected_legal_relations']) != m*m or int(record['max_action_submissions']) != m*m: raise SystemExit('AUTHORIZED_RELATION_COUNT_INVALID')
try: deadline=float(record['query_loop_deadline_s'])
except (TypeError,ValueError): raise SystemExit('AUTHORIZED_QUERY_DEADLINE_INVALID')
if not __import__('math').isfinite(deadline) or deadline <= 0: raise SystemExit('AUTHORIZED_QUERY_DEADLINE_INVALID')
events=Path(record['capture_event_source']).resolve()
if not events.is_file(): raise SystemExit('CAPTURE_EVENT_SOURCE_MISSING')
items=[json.loads(x) for x in events.read_text().splitlines() if x.strip()]
sequence=int(record['capture_sequence'])
event=items[sequence-1] if 1 <= sequence <= len(items) else None
if (event is None or str(event.get('run_id')) != str(record['run_id']) or
    str(event.get('batch_id')) != str(record['batch_id']) or
    event.get('problem_id') != loaded.problem_id or
    event.get('session_id') != record['session_id'] or
    event.get('source_revision') != record.get('explorer_source_revision')):
    raise SystemExit('CAPTURE_EVENT_BINDING_INVALID')
configuration_path=Path(record['capture_configuration_source']).resolve()
configuration=json.loads(configuration_path.read_text()) if configuration_path.is_file() else None
if (not isinstance(configuration,dict) or configuration.get('episode_id') != record['episode_id'] or
    str(configuration.get('run_id')) != str(record['run_id'])):
    raise SystemExit('CAPTURE_CONFIGURATION_BINDING_INVALID')
allowed_status = {'PRE_QUERY_SELECTED_PILOT_CASE', 'EXTENDED_SCALE_PRE_QUERY_SELECTED_CASE'}
if record.get('status') not in allowed_status or record.get('execution_authorized') is not True: raise SystemExit('AUTHORIZATION_NOT_FROZEN')
if record.get('case_category') == 'EXTENDED_SCALE_PILOT_CASE' and record.get('status') != 'EXTENDED_SCALE_PRE_QUERY_SELECTED_CASE': raise SystemExit('EXTENDED_CASE_STATUS_INVALID')
Path(out).mkdir(parents=True)
shutil.copyfile(auth,Path(out)/'pre_query_case_authorization.json')
Path(out, 'authorized_action_budget.txt').write_text(str(m*m) + '\n', encoding='ascii')
Path(out, 'authorized_batch_deadline_s.txt').write_text(format(deadline,'.17g') + '\n', encoding='ascii')
print(json.dumps({'status':'PASS','problem_id':loaded.problem_id,'M':m,'K':int(record['K']),'legal_relation_count':m*m,'case_category':record['case_category']},sort_keys=True))
PY
if [[ "$mode" == preflight ]]; then exit 0; fi
IMAGE_NAME=autonomous-exploration-benchmark:jazzy-harmonic
IMAGE_ID=sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59
DEPLOYMENT_ROOT=/home/robot/TAG_CH2_C4_1_C2_VERIFY_4_SERVICE_DISCOVERY_FIX_RUN1_DEPLOY_20261124_R1
FRONTIER_REPO=/home/robot/TAG_CH2_FRONTIER_FROZEN_SOURCE_37db975e
FRONTIER_SHA=37db975e0ec26cba504a194b0d5dad2a22d6d012
CONTROLLED_SHA=34d364c2780ced2896f4f7574fa5ae2d6e240cc3a1daaed78a9ab6ecfd7ac2db
PASSIVE_SHA=26314abcd6ef63807a7c0f13aa6d7ef1e048c6435d57f1107c9f6ed3e2424e8b
actual_image=$(docker image inspect "$IMAGE_NAME" --format '{{.Id}}')
[[ "$actual_image" == "$IMAGE_ID" ]] || { echo IMAGE_ID_MISMATCH >&2; exit 3; }
controlled="$DEPLOYMENT_ROOT/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe"
passive="$DEPLOYMENT_ROOT/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_graph_discovery_probe"
[[ "$(sha256sum "$controlled"|awk '{print $1}')" == "$CONTROLLED_SHA" ]] || { echo CONTROLLED_SHA_MISMATCH >&2; exit 3; }
[[ "$(sha256sum "$passive"|awk '{print $1}')" == "$PASSIVE_SHA" ]] || { echo PASSIVE_SHA_MISMATCH >&2; exit 3; }
[[ -z "$(git -C /home/robot/tag_ch2_ws status --porcelain --untracked-files=all)" ]] || { echo ALGORITHM_WORKTREE_NOT_CLEAN >&2; exit 3; }
[[ "$(git -C "$FRONTIER_REPO" rev-parse HEAD)" == "$FRONTIER_SHA" ]] || { echo FROZEN_FRONTIER_SHA_MISMATCH >&2; exit 3; }
mkdir -p "$output"
max_action_submissions=$(tr -d '[:space:]' < "$output/authorized_action_budget.txt")
[[ "$max_action_submissions" =~ ^[1-9][0-9]*$ ]] || { echo AUTHORIZED_ACTION_BUDGET_INVALID >&2; exit 3; }
batch_deadline_s=$(tr -d '[:space:]' < "$output/authorized_batch_deadline_s.txt")
registry=/home/robot/TAG_CH2_REFERENCE_AUTHORIZATION_REGISTRY.json
ledger_record=$(mktemp)
python3 scripts/c4/reference_authorization_record.py \
  --authorization "$output/pre_query_case_authorization.json" \
  --budget "$max_action_submissions" --deadline-s "$batch_deadline_s" --output "$ledger_record"
python3 scripts/c4/reference_authorization_ledger.py --ledger "$registry" --record "$ledger_record" --require-existing
rm -f "$ledger_record"
container="tag_ch2_c4_3_case_reference_${$}_$(date +%s)"; created=false
cleanup(){
  [[ "$created" == true ]] || return 0
  # Exactly one cleanup proof attempt per call; an EXIT trap must not turn an
  # unknown query result into an implicit retry that can mask the first error.
  created=false
  /home/robot/tag_ch2_ws/scripts/c4/docker_cleanup_guard.sh "$container" \
    --status-file "$output/container_cleanup_status.txt" \
    | tee -a "$output/docker_cleanup_result.txt"
}
trap cleanup EXIT
docker create --name "$container" --network none -e ROS_DISTRO=jazzy -e ROS_DOMAIN_ID=198 -e ROS_LOCALHOST_ONLY=1 \
  -e TAG_CH2_IMAGE_ID="$IMAGE_ID" -e GIT_CONFIG_COUNT=2 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/workspace/tag_ch2_ws \
  -e GIT_CONFIG_KEY_1=safe.directory -e GIT_CONFIG_VALUE_1=/workspace/frontier_exploration_ros2 \
  -v /home/robot/tag_ch2_ws:/workspace/tag_ch2_ws:ro -v "$FRONTIER_REPO":/workspace/frontier_exploration_ros2:ro \
  -v "$problem":/input/c1_problem:ro -v "$DEPLOYMENT_ROOT":/evidence:ro -v "$output":/m3 \
  "$IMAGE_ID" bash -lc 'set -eo pipefail; set +u; source /opt/ros/jazzy/setup.bash; source /evidence/deployment_ws/install/setup.bash; set -u; export PYTHONPATH=/workspace/tag_ch2_ws/scripts/c2:/workspace/tag_ch2_ws/scripts/c3:/workspace/tag_ch2_ws/scripts/verification:$PYTHONPATH; exec /usr/bin/python3 /workspace/tag_ch2_ws/scripts/c3/c3_c3_full_m2_action.py "$@"' bash \
  --problem /input/c1_problem --output /m3/run --probe /evidence/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_controlled_query_probe --expected-probe-sha "$CONTROLLED_SHA" \
  --passive-probe /evidence/deployment_ws/install/tag_ch2_ros_adapter/lib/tag_ch2_ros_adapter/tag_ch2_graph_discovery_probe --expected-passive-probe-sha "$PASSIVE_SHA" \
  --complete-preflight-required --execute-full-m2 --algorithm-repo /workspace/tag_ch2_ws --algorithm-sha "$algorithm_sha" \
  --frontier-repo /workspace/frontier_exploration_ros2 --frontier-sha "$FRONTIER_SHA" --deployment-image-id "$IMAGE_ID" --max-action-submissions "$max_action_submissions" --batch-deadline-s "$batch_deadline_s" > "$output/container_id.txt"
created=true
docker inspect "$container" > "$output/container_inspect.json"
set +e
docker start -a "$container" > "$output/execution.log" 2>&1
code=$?
set -e
docker inspect "$container" > "$output/container_state.json"
printf '%s\n' "$code" > "$output/container_exit_code.txt"
cleanup
[[ "$code" -eq 0 ]] || exit "$code"
