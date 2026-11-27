# ROS2 Multi-Robot SLAM & Cooperative Frontier Exploration

Three TurtleBot3 Burger robots explore an unknown house together in Gazebo. Each robot runs its own SLAM, the maps are merged into one global map, and a central frontier allocator sends each robot to a different unexplored area until the whole house is mapped.

Gazebo house 환경에서 TurtleBot3 Burger 3대가 협력하여 미지의 집을 탐색한다. 각 로봇이 독립적으로 SLAM을 수행하고, 맵을 하나의 global map으로 병합한 뒤, 중앙 frontier 할당기가 로봇마다 서로 다른 미탐색 영역을 배정하여 집 전체를 매핑할 때까지 탐색을 반복한다.

![demo](docs/demo.gif)

*Left: Gazebo (3 robots with LiDAR). Right: RViz (merged map, per-robot scans and Nav2 paths). 8x speed.*
*왼쪽: Gazebo, 오른쪽: RViz (병합 맵, 로봇별 scan·경로). 8배속.*

---

## Result (2026-11-27)

- Started from an empty map and explored the entire house, including the small room in the lower right that earlier versions never entered.
- Robots never left the house through the front door (outside-yard frontiers are filtered out).
- Exploration ended automatically with `EXPLORATION COMPLETE` after 3 consecutive confirmations on fresh maps.
- ~38 min wall time (≈ 230 s simulation time; the VM runs the simulation at ~0.1x real time).

- 빈 맵에서 시작해 집 전체를 탐색했다. 이전 버전에서 한 번도 들어가지 못했던 오른쪽 아래 방까지 포함한다.
- 현관문 밖(마당)으로 나간 로봇은 없었다.
- 새 맵 3장에서 연속으로 후보가 없음을 확인한 뒤 자동으로 `EXPLORATION COMPLETE`로 끝났다.

---

## System Overview

```text
Gazebo house world
  └─ TurtleBot3 Burger x3  (namespaces tb3_0, tb3_1, tb3_2)
       └─ SLAM Toolbox x3            → /tb3_X/map  (frame tb3_X/map)
            └─ multi_robot_map_merge → /merged_map (frame world)
                 └─ frontier_detect
                      ├─ ray-gap filling, small unknown-hole removal
                      ├─ frontier detection + clustering
                      ├─ goal candidate per cluster (BFS through free space)
                      ├─ utility allocation (information gain − distance)
                      │    · nearest-robot rule, idle robots only, asynchronous
                      │    · fallback for robots whose own area is finished
                      ├─ progress watchdog (cancel stuck goals)
                      └─ completion check (3 fresh maps with no work)
                           └─ Nav2 NavigateToPose x3 → robots move → maps update → re-assign
```

The system is not fully decentralized: map merging and frontier allocation run centrally.

완전 분산 시스템은 아니다. 맵 병합과 frontier 할당은 중앙에서 수행한다.

---

## Packages

| Path | Description |
|---|---|
| `multi_robot_bringup/launch/gazebo.launch.py` | House world, 3 robots, identity `world → tb3_X/map` static TFs |
| `multi_robot_bringup/launch/multi_slam.launch.py` | 3 SLAM Toolbox instances (tuned for slow simulation) |
| `multi_robot_bringup/launch/multi_nav2.launch.py` | 3 Nav2 stacks, staggered start, `autostart: False` |
| `multi_robot_bringup/multi_robot_bringup/nav2_starter.py` | Brings all 21 Nav2 lifecycle nodes to `active` with long timeouts and retries |
| `multi_robot_bringup/multi_robot_bringup/frontier_detect.py` | Frontier detection and multi-robot goal allocation |
| `multi_robot_bringup/param/tb3_X_nav2.yaml` | Per-robot Nav2 parameters (rolling-window global costmap, reduced loop rates) |
| `multi_robot_bringup/behavior_trees/nav_to_pose_slow_replan.xml` | NavigateToPose BT with replanning at 0.1 Hz |
| `multi_robot_map_merge/` | Merges the 3 SLAM maps into `/merged_map` |
| `config/multi_explore.rviz` | RViz layout for the merged map, scans, and paths |
| `scripts/ros_clean.sh` | Kills all leftover ROS/Gazebo processes before a restart |

---

## Frontier Allocation

1. **Map pre-processing:** unknown gaps between LiDAR rays are filled, and small enclosed unknown regions (e.g. under furniture, < 4 m²) are treated as obstacles.
2. **Frontiers:** free cells next to unknown cells, grouped into 4-connected clusters (≥ 5 cells). Frontiers inside an excluded region (`EXPLORE_EXCLUDE`, the yard outside the house) are ignored.
3. **Goal candidate:** starting from the frontier cell nearest the cluster centroid, a BFS walks **only through free cells** (up to 1 m) and takes the first cell with 0.2 m clearance from obstacles. This keeps goals on the same side of a wall as the frontier.
4. **Allocation:** score = `10 × information gain − distance`. Only idle robots receive goals (asynchronous). A goal is skipped for a robot if another robot is ≥ 3 m closer to it. Robots whose own area is finished get a **fallback** goal that is at least 3 m away from every other robot and goal.
5. **Watchdog:** a goal is cancelled if the robot moves less than 0.3 m in 30 s of simulation time.
6. **Completion:** when no robot is moving and no goal can be assigned on 3 different fresh maps, exploration ends.

1. 라이다 광선 사이의 unknown 틈을 메우고, 가구 밑처럼 닫힌 작은 unknown 영역(4 m² 미만)은 장애물로 처리한다.
2. unknown과 맞닿은 free 셀을 frontier로 보고 클러스터로 묶는다. 집 밖 마당 영역의 frontier는 버린다.
3. 클러스터 중심에 가장 가까운 frontier 셀에서 free 셀만 따라 BFS하여, 장애물과 0.2 m 떨어진 첫 셀을 후보로 한다. 그래서 벽 반대편이 후보로 뽑히지 않는다.
4. 점수 = `10 × 정보량 − 거리`. idle 로봇에만 비동기로 할당한다. 다른 로봇이 3 m 이상 더 가까운 후보는 그 로봇 몫이다. 자기 구역이 끝난 로봇은 다른 로봇과 3 m 이상 떨어진 후보를 fallback으로 받는다.
5. sim 30초 동안 0.3 m도 못 움직이면 goal을 취소한다.
6. 이동 중인 로봇이 없고, 서로 다른 새 맵 3장에서 할당할 것이 없으면 탐색을 끝낸다.

---

## Engineering Notes

Running 3 × (SLAM + Nav2) on a 6-vCPU VM makes the simulation run at about 0.1x real time. Many ROS 2 Humble loops run on wall-clock time, so most problems came from that mismatch.

6 vCPU VM에서 SLAM과 Nav2를 3세트 돌리면 sim이 실제 시간의 약 0.1배로 돈다. ROS 2 Humble의 많은 루프는 실제 시간 기준이라, 대부분의 문제가 이 차이에서 생겼다.

| Problem | Cause | Fix |
|---|---|---|
| SLAM `map → odom` TF stopped updating | `transform_publish_period` (0.05 s, wall clock) flooded DDS at 0.1x sim speed | `transform_publish_period: 0.5`, other SLAM parameters tuned |
| Nav2 bringup failed (`Aborting bringup`) | Humble `lifecycle_manager` uses a fixed 2 s `get_state` timeout with no retry | `autostart: False` + `nav2_starter.py` (long timeouts, retries), staggered launch |
| Goals outside a robot's own SLAM map could not be planned | Global costmap sized to the robot's own map | Rolling-window global costmap (30 × 20 m) |
| BT action / service timeouts | Default 20 ms server timeout | `default_server_timeout: 10000`, lower loop rates, slower replanning BT |
| Nav2 never came up after a restart | Orphan `map_merge_node` from a previous run doubled DDS load | `scripts/ros_clean.sh` before every restart |
| Goals placed behind walls | Old candidate search used a straight-line square around the centroid | BFS through free cells only |
| Robots left the house through the front door | Yard outside the house is open space with frontiers | `EXPLORE_EXCLUDE` region |
| Exploration ended while robots were still moving | Completion was declared on the first map with no candidates | Completion requires all robots idle and 3 fresh maps |

---

## Environment

- Ubuntu 22.04 (VMware VM, 6 vCPU, ~12.6 GB RAM)
- ROS 2 Humble, Gazebo 11, Nav2, SLAM Toolbox
- TurtleBot3 Burger × 3, `turtlebot3_house.world`

```bash
export TURTLEBOT3_MODEL=burger
```

---

## How to Run

Clone into a workspace `src` folder and build:

```bash
mkdir -p ~/multi_robot_ws/src && cd ~/multi_robot_ws/src
git clone https://github.com/Heedong-Lee5909/ROS2_Multi_Robot_SLAM.git .
cd ~/multi_robot_ws && colcon build && source install/setup.bash
```

Open a new terminal for each step (`cd ~/multi_robot_ws && source install/setup.bash` first). Wait for each step before starting the next.

각 단계마다 새 터미널을 열고, 앞 단계가 뜬 것을 확인한 뒤 다음으로 넘어간다.

| # | Command | Wait for |
|---|---|---|
| 0 | `scripts/ros_clean.sh` | `left: 0` |
| 1 | `ros2 launch multi_robot_bringup gazebo.launch.py` | 3 robots spawned |
| 2 | `gz physics -u 100; pkill gzclient` | – (caps sim speed, closes the GUI to save CPU) |
| 3 | `ros2 launch multi_robot_bringup multi_slam.launch.py` | `Registering sensor` × 3, then ~1 min |
| 4 | `ros2 launch multi_robot_map_merge map_merge.launch.py` | 1–3 min |
| 5 | `ros2 launch multi_robot_bringup multi_nav2.launch.py` | – |
| 6 | `python3 -u -m multi_robot_bringup.nav2_starter tb3_0 tb3_1 tb3_2` | `NAV2 STARTER: ALL 21 ACTIVE` (4–6 min) |
| 7 | `ros2 run multi_robot_bringup frontier_detect` | `EXPLORATION COMPLETE` |

Optional recording: `gz log -d 1` (Gazebo state) and `ros2 bag record` of `/merged_map /tf /tf_static /tb3_X/scan /tb3_X/plan /frontier_goal`, started right before step 7.

---

## Known Limitations / Future Work

- `default_nav_to_pose_bt_xml` in `param/tb3_X_nav2.yaml` is an absolute path (`/home/dong/...`). Change it to your path.
- `EXPLORE_EXCLUDE` is a hard-coded rectangle for `turtlebot3_house.world`.
- Information gain and the nearest-robot rule use straight-line distance, so unknown space behind walls is also counted.
- The fallback can send a far idle robot to a goal that a nearer, busy robot would reach soon. Planned: wait for busy robots that will end nearer.
- Robot names are assigned to spawn positions in a different order on each launch. Planned: fixed assignment.
- Completion takes ~5 min of wall time at 0.1x simulation speed (3 confirmations).

- BT xml 경로가 절대경로이므로 환경에 맞게 바꿔야 한다.
- `EXPLORE_EXCLUDE`는 house world 전용 하드코딩이다.
- 정보량과 가장 가까운 로봇 규칙이 직선 거리 기준이라 벽 너머 unknown도 센다.
- fallback이 곧 끝날 가까운 로봇을 기다리지 않고 먼 idle 로봇에 goal을 줄 수 있다. 개선 예정.
- 실행할 때마다 로봇 이름과 스폰 위치의 대응이 바뀐다. 고정 예정.

---

## Daily Log

Development notes for each session are in [`Daily Log/`](Daily%20Log/).

세션별 개발 기록은 `Daily Log/` 폴더에 있다.
