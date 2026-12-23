"""Use benchmark spawn entities and Gazebo launch API without editing installed files."""
import json
import runpy
from pathlib import Path
from ament_index_python.packages import get_package_share_directory as share
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription, RegisterEventHandler, TimerAction, Shutdown
from launch.event_handlers import OnProcessStart, OnProcessExit
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node


def generate_launch_description():
    root = Path(share('bme_ros2_navigation'))/'launch'
    request = json.loads(Path('/episode/request.json').read_text())
    scene = request['scene']
    world = f'/opt/benchmark_ws/simulation/worlds/{scene}/{scene}.world'
    # Populate upstream GZ_SIM_RESOURCE_PATH, without executing its GUI launch.
    runpy.run_path(str(root/'world.launch.py'))['generate_launch_description']()
    spawn = runpy.run_path(str(root/'spawn_robot.launch.py'))['generate_launch_description']()
    includes = [e for e in spawn.entities if isinstance(e, IncludeLaunchDescription)]
    if len(includes) != 1:
        raise RuntimeError('unexpected spawn layout')

    def record(event, context):
        if event.process_name.split('-')[0] == 'gazebo':
            with open('/episode/gazebo_seed.json','x') as out:
                json.dump(dict(episode_id=request['episode_id'],pid=event.pid,cmd=event.cmd),out)

    def unexpected_exit(event, context):
        if event.process_name.split('-')[0] == 'gazebo' and not context.is_shutdown:
            if not Path('/episode/closing.json').exists():
                Path('/episode/early_gazebo_exit').write_text(str(event.returncode))
                return [Shutdown(reason='Unexpected Gazebo exit')]

    def include(path, **arguments):
        return IncludeLaunchDescription(PythonLaunchDescriptionSource(str(path)),
                                        launch_arguments=arguments.items())

    gz = include(Path(share('ros_gz_sim'))/'launch/gz_sim.launch.py',
                 gz_args=f"{world} -s -r -v -v1 --seed {request['seed']}", on_exit_shutdown='false')
    nav = include(root/'navigation_with_slam.launch.py',rviz='false')
    package = 'rviz_autonomous_exploration_benchmark'
    tracker = Node(package=package, executable='frontier_path_tracker.py',
                   parameters=[str(Path(share(package))/'config/frontier_path_tracker.yaml'),
                               {'use_sim_time':True}])
    return LaunchDescription([RegisterEventHandler(OnProcessStart(on_start=record)),
                              RegisterEventHandler(OnProcessExit(on_exit=unexpected_exit)),
                              *(gz if e is includes[0] else e for e in spawn.entities),
                              TimerAction(period=5.,actions=[nav,tracker])])
