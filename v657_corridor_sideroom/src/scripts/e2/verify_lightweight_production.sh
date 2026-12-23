#!/usr/bin/env bash
# Execute inside the verified Jazzy image. Source repositories are read-only;
# all generated binaries and original logs are retained in the supplied workspace.
set -eo pipefail
source /opt/ros/jazzy/setup.bash
validation_ws=${1:?absolute validation workspace required}
mkdir -p "$validation_ws/src"
[[ -L "$validation_ws/src/tag_ch2_path_refinement" ]] || ln -s /workspace/tag_ch2_ws/src/tag_ch2_path_refinement "$validation_ws/src/tag_ch2_path_refinement"
[[ -L "$validation_ws/src/tag_ch2_ros_adapter" ]] || ln -s /workspace/tag_ch2_ws/src/tag_ch2_ros_adapter "$validation_ws/src/tag_ch2_ros_adapter"
[[ -L "$validation_ws/src/frontier_exploration_ros2" ]] || ln -s /workspace/frontier_exploration_ros2 "$validation_ws/src/frontier_exploration_ros2"
[[ -L "$validation_ws/scripts" ]] || ln -s /workspace/tag_ch2_ws/scripts "$validation_ws/scripts"
cd "$validation_ws"
colcon --log-base "$validation_ws/log" build --executor sequential \
  --packages-up-to tag_ch2_ros_adapter --cmake-args \
  -DCMAKE_BUILD_TYPE=Debug -DBUILD_TESTING=ON -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DTAG_CH2_EXPECTED_EXPLORER_SOURCE_REVISION="$(git -C /workspace/frontier_exploration_ros2 rev-parse HEAD)" \
  >build.log 2>&1
source "$validation_ws/install/setup.bash"
if grep -R --include=compile_commands.json -- '-DNDEBUG' "$validation_ws/build"; then
  echo NDEBUG_FOUND; exit 1
fi
echo NDEBUG_NOT_PRESENT
ctest --test-dir build/tag_ch2_path_refinement --output-on-failure | tee core_ctest.log
ctest --test-dir build/tag_ch2_ros_adapter \
  -R 'test_tag_ch2_(online_admission|decision_ros_bridge|real_decision_oracle|real_refreeze|planner_action_executor|planner_query_contract)$' \
  --output-on-failure | tee adapter_ctest.log
ctest --test-dir build/frontier_exploration_ros2 --output-on-failure | tee explorer_ctest.log
