# ROS 2 Multi-Robot SLAM and Cooperative Frontier Exploration

A ROS 2 Humble workspace in which three TurtleBot3 Burger robots explore an unknown house in Gazebo. Each robot runs its own SLAM, the three maps are merged into one global map, and a frontier allocator sends each robot to a different unexplored area until the whole house is mapped.

![demo](docs/demo.gif)

Left: Gazebo (three robots with LiDAR). Right: RViz (merged map, per-robot scans and Nav2 paths). 8x speed.

Starting from an empty map, the robots explored the entire house, including a small side room, without leaving through the front door, and stopped automatically when no unexplored area remained.

## Features

- Multi-robot simulation: three namespaced TurtleBot3 Burger robots (`tb3_0`, `tb3_1`, `tb3_2`) in `turtlebot3_house.world`
- SLAM: one SLAM Toolbox instance per robot, tuned for a simulation running at about 0.1x real time
- Map merging: custom node that merges the three SLAM maps into `/merged_map` in a shared `world` frame
- Navigation: one Nav2 stack per robot, with a rolling-window global costmap and reduced loop rates
- Nav2 bringup: Python lifecycle starter that brings all 21 Nav2 nodes to `active` with long timeouts and retries
- Frontier allocation: frontier detection, utility-based goal assignment between robots, stuck-goal watchdog, and automatic completion

## System Overview

```text
Gazebo house world
        |
        v
TurtleBot3 Burger x3 (tb3_0, tb3_1, tb3_2)
        |  /tb3_X/scan, /tb3_X/odom
        v
SLAM Toolbox x3                         multi_slam.launch.py
        |  /tb3_X/map
        v
Map merge node                          multi_robot_map_merge
        |  /merged_map (world frame)
        v
Frontier allocator                      frontier_detect.py
  1. Map pre-processing
  2. Frontier detection and clustering
  3. Goal candidate per cluster
  4. Assignment to idle robots
  5. Watchdog and completion check
        |  NavigateToPose x3
        v
Nav2 x3                                 multi_nav2.launch.py, nav2_starter.py
        |
        v
Robots move, maps update, goals are reassigned
```

The system is not fully decentralized. Map merging and frontier allocation run in a central node.

## Packages

| Path | Description |
|---|---|
| `multi_robot_bringup/launch/gazebo.launch.py` | House world, three robots, identity `world` to `tb3_X/map` static transforms |
| `multi_robot_bringup/launch/multi_slam.launch.py` | Three SLAM Toolbox instances |
| `multi_robot_bringup/launch/multi_nav2.launch.py` | Three Nav2 stacks, started 90 s apart, with `autostart` off |
| `multi_robot_bringup/multi_robot_bringup/nav2_starter.py` | Lifecycle starter for the 21 Nav2 nodes |
| `multi_robot_bringup/multi_robot_bringup/frontier_detect.py` | Frontier detection and multi-robot goal allocation |
| `multi_robot_bringup/param/tb3_X_nav2.yaml` | Per-robot Nav2 parameters |
| `multi_robot_bringup/behavior_trees/nav_to_pose_slow_replan.xml` | NavigateToPose behavior tree that replans at 0.1 Hz |
| `multi_robot_map_merge` | Merges the three SLAM maps into `/merged_map` |
| `config/multi_explore.rviz` | RViz layout for the merged map, scans, and paths |
| `scripts/ros_clean.sh` | Stops all leftover ROS 2 and Gazebo processes before a restart |

## Frontier Allocation

Each time a new merged map arrives, or a robot finishes its goal, the allocator runs the steps below.

**Map pre-processing.** Unknown gaps between LiDAR rays are filled in, and small enclosed unknown regions, such as the space under furniture, are treated as obstacles.

**Frontiers.** A frontier cell is a free cell next to an unknown cell. Frontier cells are grouped into 4-connected clusters, and small clusters are dropped. Frontiers inside an excluded region (the yard outside the house) are ignored.

**Goal candidates.** For each cluster, a breadth-first search starts at the frontier cell closest to the cluster centroid and moves only through free cells. The first cell with enough clearance from obstacles becomes the goal candidate. Because the search never crosses occupied cells, a candidate is never placed on the far side of a wall.

**Assignment.** Only idle robots receive goals, so robots are reassigned one at a time as they arrive. Each robot-candidate pair is scored as:

```text
score = W_INFO * information_gain - distance
```

where `information_gain` is the fraction of unknown cells within `INFO_R` of the candidate. The highest-scoring pair is assigned first. A robot does not take a candidate if another robot is more than `NEAR_MARGIN` closer to it. A robot whose own area is finished receives a fallback goal that is at least `FREE_R` away from every other robot and goal.

**Watchdog.** If a robot moves less than 0.3 m in 30 s of simulation time, its goal is cancelled and the robot is reassigned.

**Completion.** Exploration ends when no robot is moving and no goal can be assigned on `COMPLETE_CONFIRM` different merged maps in a row.

## Parameters

| Parameter | Value | Description |
|---|---|---|
| `W_INFO` | 10.0 | Weight of information gain in the score (gain 1.0 is worth 10 m of travel) |
| `INFO_R` | 1.5 m | Radius used to estimate information gain |
| `INFO_MIN` | 0.10 | Candidates with less information gain are dropped |
| `MIN_D` | 0.4 m | Candidates closer than this to a robot are treated as reached |
| `SEP` | 2.5 m | Minimum distance between goals of different robots |
| `NEAR_MARGIN` | 3.0 m | A candidate belongs to another robot if that robot is this much closer |
| `FREE_R` | 3.0 m | Minimum distance from other robots and goals for a fallback goal |
| Clearance | 0.2 m | Free space required around a goal candidate |
| Search radius | 1.0 m | Maximum BFS distance from the frontier to the candidate |
| Hole size | 4 m² | Enclosed unknown regions smaller than this are treated as obstacles |
| `COMPLETE_CONFIRM` | 3 | Fresh maps with no assignable goal before exploration ends |
| `EXPLORE_EXCLUDE` | (−4.9, −20.0) to (4.75, −0.2) | Region in the `world` frame where frontiers are ignored (house yard) |

## Implementation Challenges

Running three SLAM and Nav2 stacks on a 6-vCPU virtual machine makes the simulation run at about 0.1x real time. Many ROS 2 Humble loops run on wall-clock time, and most problems came from this mismatch.

| Problem | Cause | Fix |
|---|---|---|
| SLAM `map` to `odom` transform stopped updating | `transform_publish_period` of 0.05 s in wall-clock time overloaded DDS | Set `transform_publish_period` to 0.5 and tuned other SLAM parameters |
| Nav2 bringup failed with `Aborting bringup` | The Humble lifecycle manager uses a fixed 2 s `get_state` timeout with no retry | Turned `autostart` off, added `nav2_starter.py`, and started the three stacks 90 s apart |
| Goals outside a robot's own SLAM map could not be planned | The global costmap was sized to the robot's own map | Rolling-window global costmap (30 m × 20 m) |
| Behavior tree action and service calls timed out | Default 20 ms server timeout | `default_server_timeout` of 10000 ms, lower loop rates, slower replanning |
| Nav2 did not start after a restart | A `map_merge_node` left over from a previous run doubled DDS load | Run `scripts/ros_clean.sh` before every restart |
| Goals were placed behind walls | The candidate search used a straight-line square around the cluster centroid | Breadth-first search through free cells only |
| Robots left the house through the front door | The yard outside the house is open space with frontiers | `EXPLORE_EXCLUDE` region |
| Exploration ended while robots were still moving | Completion was declared on the first map with no candidates | Completion requires all robots to be idle on several fresh maps |

## Requirements

- Ubuntu 22.04
- ROS 2 Humble
- Gazebo 11 with `gazebo_ros`
- Nav2 (`nav2_bringup`)
- SLAM Toolbox
- TurtleBot3 packages (`turtlebot3_gazebo`)

## Build

```bash
mkdir -p ~/multi_robot_ws/src
cd ~/multi_robot_ws/src
git clone https://github.com/Heedong-Lee5909/ROS2_Multi_Robot_SLAM.git
cd ~/multi_robot_ws
rosdep install --from-paths src --ignore-src -r -y
colcon build
source install/setup.bash
```

Before running, set `default_nav_to_pose_bt_xml` in `multi_robot_bringup/param/tb3_X_nav2.yaml` to the absolute path of `nav_to_pose_slow_replan.xml` on your machine, then rebuild.

## Run

Run each command in a separate terminal after sourcing the workspace (`source install/setup.bash`) and setting `export TURTLEBOT3_MODEL=burger`. Wait for each step to finish before starting the next.

```bash
# 0. Stop leftover processes (expect "left: 0")
~/multi_robot_ws/src/ROS2_Multi_Robot_SLAM/scripts/ros_clean.sh

# 1. Gazebo with three robots
ros2 launch multi_robot_bringup gazebo.launch.py

# 2. Cap simulation speed and close the Gazebo GUI to save CPU
gz physics -u 100; pkill gzclient

# 3. SLAM (wait for "Registering sensor" three times, then about 1 min)
ros2 launch multi_robot_bringup multi_slam.launch.py

# 4. Map merge (wait 1 to 3 min)
ros2 launch multi_robot_map_merge map_merge.launch.py

# 5. Nav2
ros2 launch multi_robot_bringup multi_nav2.launch.py

# 6. Nav2 lifecycle starter (wait for "NAV2 STARTER: ALL 21 ACTIVE", 4 to 6 min)
python3 -u -m multi_robot_bringup.nav2_starter tb3_0 tb3_1 tb3_2

# 7. Frontier exploration (runs until "EXPLORATION COMPLETE")
ros2 run multi_robot_bringup frontier_detect
```

To record a run, start `gz log -d 1` (Gazebo state) and the bag below just before step 7:

```bash
ros2 bag record -o demo_bag /merged_map /tf /tf_static \
  /tb3_0/scan /tb3_1/scan /tb3_2/scan /tb3_0/plan /tb3_1/plan /tb3_2/plan /frontier_goal
```

## Limitations

- The behavior tree path in the Nav2 parameter files is absolute and must be edited for each machine.
- `EXPLORE_EXCLUDE` is a hard-coded rectangle for `turtlebot3_house.world`.
- Information gain and the nearest-robot rule use straight-line distance, so unknown space behind walls is also counted.
- The fallback can assign a goal to a distant idle robot even when a busy robot will soon finish closer to it.
- Robot names are matched to spawn positions in a different order on each launch.
- At 0.1x simulation speed, one full exploration takes about 38 min of wall-clock time, and completion confirmation adds about 5 min.
