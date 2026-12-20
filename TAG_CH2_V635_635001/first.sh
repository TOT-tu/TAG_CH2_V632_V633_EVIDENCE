set -eo pipefail
export PYTHONDONTWRITEBYTECODE=1
D=/home/robot/TAG_CH2_V634A
name=B0-R1_P
id=635001
E=$PWD
cname=tag_ch2_formal_s0_635001
test ! -e "$name.rc"
(cd "$D"; sha256sum -c deployment.sha256 install.sha256 >/dev/null; test -z "$(git -C source status --porcelain)"; test "$(git -C source rev-parse HEAD)" = "$(head -1 freeze)"; test "$(git -C ../frontier_exploration_ros2 rev-parse HEAD)" = "$(tail -1 freeze)"; test -z "$(git -C ../frontier_exploration_ros2 status --porcelain)")
test -z "$(docker ps -q)"
test -z "$(docker ps -aq --filter name=$cname)"
test -z "$(ps -eo comm= | grep -E '^(gz|gzserver|gzclient|frontier_explor|slam_toolbox|bt_navigator|planner_server|controller_server|ros2|rviz2)$' || true)"
xdpyinfo >/dev/null
test -w runs/write_probe
test ! -e "$name.log"
! grep -q "$id" ../TAG_CH2_RUN_ID_REGISTRY.json || exit 3
p=$E/runs/${name}_$id
export D
(
 for ((i=0;i<200;i++));do
   if [[ -s "$p.container_prestart_state.json" && -s "$p/episode/control_session_identity.json" ]];then
     cid=$(python3 -c 'import sys,json;print(json.load(open(sys.argv[1]))[0]["Id"])' "$p.container_prestart_state.json")
     timeout 260 docker exec -i "$cid" bash -ec 'set +u; source /opt/ros/jazzy/setup.bash; source /opt/benchmark_ws/install/setup.bash; source /validation/install/setup.bash; python3 - "$1"' watch "${p##*/}" <watch.py >"$name.live" 2>"$name.live.err"
     if [[ -s "$p/episode/prestart_start_gate_audit.json" ]]; then
       bash pilot_tools/getparams "$cid" "$name" >"$name.mode.log" 2>&1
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
(cd /home/robot/TAG_CH2_V634A/source && bash scripts/e2/run_ch2_formal_bookstore.sh --real-execution-authorized --formal-slot 1 --seed 20263401 --deployment /home/robot/TAG_CH2_V634A/deploy --run-id 635001 --repetition 1 --scene bookstore --start B0 --evidence /home/robot/TAG_CH2_V635/runs/B0-R1_P_635001 --algorithm full_plancost_dp --plan-key 8505b9da76c8ea70c0e736d698a2800e8ffaa7559730ba5aad52e98259ba37da) >"$name.log" 2>&1 || rc=$?
echo "$rc" >"$name.rc"
watchrc=0; wait "$watch" || watchrc=$?
echo "$watchrc" >"$name.watchrc"
tail -3 "$name.log"|cut -c1-180
cat "$p.cleanup.txt"
test "$rc" = 0
test ! -e "$p.blocked"
test -z "$(docker ps -aq --filter name=$cname)"
date -Ins >"$name.closed"
