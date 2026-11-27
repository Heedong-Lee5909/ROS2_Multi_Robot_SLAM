#!/bin/bash
pkill -f "ros2 launch"; pkill -f "ros2 bag"; pkill -f frontier_detect; sleep 2
pkill -9 -f gzserver; pkill -9 -f gzclient
pkill -9 -f "/opt/ros/humble/lib/"; pkill -9 -f "/multi_robot_ws/install/"
pkill -9 -f "ros2 launch"; pkill -9 -f "ros2 run"; pkill -9 -f "ros2 bag"; pkill -9 -f rviz2
sleep 2
ros2 daemon stop 2>/dev/null; rm -f /dev/shm/fastrtps_* /dev/shm/sem.fastrtps_*
echo "left: $(ps -eo args | grep -E "gzserver|gzclient|/opt/ros/humble/lib/|multi_robot_ws/install|ros2 (launch|run|bag)|rviz2" | grep -v grep | wc -l)"
