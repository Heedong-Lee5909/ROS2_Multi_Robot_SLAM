import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import ExecuteProcess, GroupAction, IncludeLaunchDescription, TimerAction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import PushRosNamespace, SetParameter

# 2026-11-19: Nav2 3대를 동시에 띄우면 load가 50 가까이 치솟아 TF가 늦게 들어오고,
# lifecycle_manager가 "Aborting bringup"으로 포기한다. 로봇마다 실제 시간 기준으로
# 시차를 두고 띄워 부하 급상승을 나눈다. (빈 nav2_container는 이번에 제거)
# 2026-11-19b: Humble lifecycle_manager는 get_state 타임아웃이 2초로 고정돼 있고
# 재시도가 없다. autostart를 끄고 nav2_starter(긴 타임아웃 + 재시도)가 기동한다.
STAGGER_SEC = 90.0


def generate_launch_description():
    nav2_launch = os.path.join(
        get_package_share_directory("nav2_bringup"), "launch", "navigation_launch.py")
    param_dir = os.path.join(
        get_package_share_directory("multi_robot_bringup"), "param")

    actions = []
    for i in range(3):
        ns = f"tb3_{i}"
        params_file = os.path.join(param_dir, f"{ns}_nav2.yaml")

        group = GroupAction([
            PushRosNamespace(ns),
            SetParameter(name="bond_timeout", value=0.0),
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(nav2_launch),
                launch_arguments={
                    "namespace": ns,
                    "use_sim_time": "True",
                    "autostart": "False",
                    "use_composition": "False",
                    "container_name": "nav2_container",
                    "params_file": params_file,
                }.items(),
            ),
        ])

        if i == 0:
            actions.append(group)
        else:
            actions.append(TimerAction(period=STAGGER_SEC * i, actions=[group]))


    return LaunchDescription(actions)
