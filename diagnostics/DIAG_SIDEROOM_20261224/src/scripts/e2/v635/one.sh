set -eo pipefail
export PYTHONDONTWRITEBYTECODE=1
D=/home/robot/TAG_CH2_V634A
tools=$(dirname "$(realpath "$0")")
name=$1; id=$2; shift 2
base=$name
if (( id >= 641001 && id <= 641006 )); then
  D=/home/robot/TAG_CH2_V641
  test "$PWD" = "$D" && test "$name" = "$id" || exit 78
fi
if (( id >= 635061 && id <= 635120 )); then name=${name}_${id}; fi
E=$PWD
cname=_$id
test ! -e "$name.rc"
(cd "$D"; sha256sum -c deployment.sha256 install.sha256 >/dev/null; test -z "$(git -C source status --porcelain)"; test "$(git -C source rev-parse HEAD)" = "$(head -1 freeze)"; test "$(git -C ../frontier_exploration_ros2 rev-parse HEAD)" = "$(tail -1 freeze)"; test -z "$(git -C ../frontier_exploration_ros2 status --porcelain)")
test -z "$(docker ps -q)"
test -z "$(docker ps -aq --filter name=$cname)"
test -z "$(ps -eo comm= | grep -E '^(gz|gzserver|gzclient|frontier_explor|slam_toolbox|bt_navigator|planner_server|controller_server|ros2|rviz2)$' || true)"
xdpyinfo >/dev/null
test -w runs/write_probe
test ! -e "$name.log"
! grep -q "$id" ../TAG_CH2_RUN_ID_REGISTRY.json || exit 3
p=$E/runs/${base}_$id
if (( id >= 641001 && id <= 641006 )); then p=$E/runs/$id; fi
export D
(
 for ((i=0;i<200;i++));do
   if [[ -s "$p.container_prestart_state.json" && -s "$p/episode/control_session_identity.json" ]];then
     cid=$(python3 -c 'import sys,json;print(json.load(open(sys.argv[1]))[0]["Id"])' "$p.container_prestart_state.json")
     timeout 260 docker exec -i "$cid" bash -ec 'set +u; source /opt/ros/jazzy/setup.bash; source /opt/benchmark_ws/install/setup.bash; source /validation/install/setup.bash; python3 - "$1"' watch "${p##*/}" <"$tools/watch.py" >"$name.live" 2>"$name.live.err"
     if [[ -s "$p/episode/prestart_start_gate_audit.json" ]]; then
       docker top "$cid" -eo pid,ppid,comm >"$name.processes"
     fi
     exit
   fi
   test ! -e "$name.rc" || exit 1
   sleep 1
 done
 exit 2
) &
watch=$!
rc=0
(cd "$tools/../../.." && bash scripts/e2/run_ch2_formal_bookstore.sh --runtime-checkout "$D/source" "$@") >"$name.log" 2>&1 || rc=$?
echo "$rc" >"$name.rc"
wait "$watch"
echo 0 >"$name.watchrc"
test -s "$name.processes"
