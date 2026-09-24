# Day 17 - Multi-Robot Nav2 & NavigateToPose

---

# Chapter 1. Multi-Robot Nav2 Environment

## Goal | 목표

3대의 TurtleBot3가 각각 Nav2를 구성하고, 각 로봇이 독립적으로 `NavigateToPose` action을 통해 목표 위치까지 자율주행할 수 있는지 검증하는 것을 목표로 하였다.

The objective was to configure Nav2 for three TurtleBot3 robots and verify that each robot could autonomously navigate to a target pose using the `NavigateToPose` action.

---

## Environment

```text
Ubuntu 22.04
ROS2 Humble
Gazebo 11
TurtleBot3 Burger ×3
```

3대의 로봇에 대해 각각 namespace를 분리하여 Nav2를 구성하였다.

```text
/tb3_0/...
/tb3_1/...
/tb3_2/...
```

기존 Multi-Robot SLAM 및 Map Merge 환경에서 Nav2를 추가하여 통합하였다.

---

## Lab Summary

* 3대 TurtleBot3의 개별 Nav2 구성
* Multi-Robot SLAM / Map Merge 환경에 Nav2 통합
* 각 로봇별 NavigateToPose action 구성

---

# Chapter 2. Simulation Performance Investigation

## Problem

초기 Multi-Robot Nav2 테스트에서는 Gazebo와 SLAM, Map Merge, Nav2가 동시에 실행되면서 Simulation Real-Time Factor(RTF)가 크게 저하되는 문제가 있었다.

특히 RViz를 여러 개 실행한 상태에서는 simulation performance가 더욱 저하되었다.

---

## Investigation

다음 요소들의 CPU 사용량과 Gazebo RTF를 확인하였다.

```text
Gazebo
SLAM Toolbox ×3
Map Merge
Nav2 ×3
RViz
```

RViz를 종료한 후 RTF가 개선되는 것을 확인하였으며, 이후 시스템 자원 사용량을 다시 확인하였다.

또한 Fast DDS transport를 다음과 같이 설정하였다.

```bash
export FASTDDS_BUILTIN_TRANSPORTS=UDPv4
```

최종적으로 3대의 로봇이 SLAM, Map Merge, Nav2를 동시에 실행하는 상태에서 Gazebo RTF가 약 0.99~1.00까지 회복되는 것을 확인하였다.

---

## Result

```text
Gazebo RTF ≈ 1.0
```

Simulation time이 real time을 거의 따라가는 상태가 되었으며, 성능 문제를 NavigateToPose의 직접적인 원인으로 보지 않고 Nav2 동작 검증으로 초점을 전환하였다.

---

## Lab Summary

* Multi-Robot simulation 성능 분석
* RViz가 simulation performance에 미치는 영향 확인
* Fast DDS UDPv4 transport 적용
* 3-Robot 환경에서 RTF ≈ 1.0 확인

---

# Chapter 3. Nav2 NavigateToPose Debugging

## Problem

초기에는 `NavigateToPose` action을 실행하였을 때 목표가 accepted된 이후 정상적으로 주행하지 않고 recovery 동작을 반복한 뒤 `ABORTED`되는 문제가 발생하였다.

주요 로그는 다음과 같았다.

```text
Current robot pose is not available.
Initial checks failed for spin.
Initial checks failed for backup.
spin failed.
backup failed.
[navigate_to_pose] [ActionServer] Aborting handle.
```

또한 costmap clear service timeout과 같은 메시지도 확인하였다.

---

## Investigation

기존에 정상 동작하는 구성요소와 실패 지점을 분리하기 위해 Nav2의 주요 기능을 개별적으로 확인하였다.

이미 정상 동작이 확인된 구성요소:

```text
Gazebo / Diff Drive
LiDAR
TF
SLAM Toolbox
Map Merge
Nav2 Planner
DWB FollowPath
```

특히 DWB `FollowPath` action을 직접 실행하여 로봇이 실제로 이동하는 것을 확인하였으며, Planner의 `ComputePathToPose`도 정상적으로 동작하였다.

따라서 문제를 Gazebo, SLAM, Planner 또는 DWB 전체의 문제로 확대하지 않고 `NavigateToPose`의 Behavior Tree 및 lifecycle 구성으로 범위를 좁혔다.

---

# Chapter 4. Behavior Tree & Lifecycle Debugging

## Investigation

`tb3_0`의 `NavigateToPose`가 동작하는 상태에서 `tb3_1`의 action server가 존재하지 않는 문제를 확인하였다.

```text
/tb3_0/navigate_to_pose
    Action server: /tb3_0/bt_navigator

/tb3_1/navigate_to_pose
    Action server: 없음
```

`tb3_1/bt_navigator`의 lifecycle 상태를 확인한 결과:

```text
bt_navigator: unconfigured
```

상태였다.

`bt_navigator`를 configure한 후 activate를 시도하였으나 activate가 실패하였다.

---

## Behavior Tree XML Investigation

사용 중인 Behavior Tree는 다음 파일이었다.

```text
/opt/ros/humble/share/nav2_bt_navigator/behavior_trees/
navigate_to_pose_w_replanning_and_recovery.xml
```

XML 파일 자체가 존재하는지 확인하였으며, `tb3_0`과 `tb3_1`의 `plugin_lib_names`도 비교하였다.

두 로봇의 plugin 목록은 동일하였다.

따라서 단순한 XML 파일 누락이나 plugin parameter 차이가 원인이 아님을 확인하였다.

---

## Root Cause

`bt_navigator` activate 실패 직후 `/rosout` 로그를 추적하여 다음 오류를 확인하였다.

```text
"spin" action server not available after waiting for 1.00s
```

이후:

```text
Exception when loading BT: Action server spin not available
```

결과적으로:

```text
Error loading XML file:
navigate_to_pose_w_replanning_and_recovery.xml
```

이 발생하였다.

즉, XML 자체가 잘못된 것이 아니라 Behavior Tree 내부의 `<Spin>` recovery node가 요구하는 `/tb3_1/spin` action server가 존재하지 않았기 때문에 BT loading이 실패한 것이었다.

---

## Cause → Effect

```text
behavior_server
       ↓
unconfigured
       ↓
/tb3_1/spin action server 없음
       ↓
BT의 <Spin> node 생성 실패
       ↓
bt_navigator activate 실패
       ↓
/tb3_1/navigate_to_pose action server 생성 실패
```

---

# Chapter 5. Behavior Server Activation

## Solution

먼저 `tb3_1/behavior_server`를 configure하였다.

```bash
ros2 lifecycle set /tb3_1/behavior_server configure
```

configure 이후 `/tb3_1/spin` action server가 생성되는 것을 확인하였다.

```text
Action: /tb3_1/spin

Action servers:
    /tb3_1/behavior_server
```

이후 `behavior_server`를 activate하였다.

```bash
ros2 lifecycle set /tb3_1/behavior_server activate
```

그리고 `bt_navigator`를 다시 activate하였다.

```bash
ros2 lifecycle set /tb3_1/bt_navigator activate
```

두 단계 모두 성공하였다.

---

## Result

이후 다음 action server가 정상적으로 생성되었다.

```text
/tb3_1/navigate_to_pose
    Action server: /tb3_1/bt_navigator
```

따라서 `tb3_1`의 NavigateToPose action이 실행 가능한 상태가 되었다.

---

## Lab Summary

* Behavior Tree loading 실패 원인 추적
* `behavior_server` lifecycle 문제 확인
* `/spin` action server 정상 생성
* `bt_navigator` activation 성공
* `/navigate_to_pose` action server 생성 확인

---

# Chapter 6. Multi-Robot Nav2 Lifecycle Configuration

## Goal | 목표

3대의 로봇 모두에서 NavigateToPose를 실행할 수 있도록 Nav2 lifecycle 상태를 확인하고 필요한 서버를 active 상태로 구성하였다.

---

## tb3_0

`tb3_0`에서는 이미 NavigateToPose가 정상적으로 동작하는 상태를 확인하였다.

```text
NavigateToPose → SUCCEEDED
```

---

## tb3_1

`tb3_1`의 주요 Nav2 lifecycle을 active 상태로 구성하였다.

```text
map_server
amcl
planner_server
controller_server
smoother_server
behavior_server
bt_navigator
velocity_smoother
waypoint_follower
global_costmap
local_costmap
```

모두 active 상태에서 NavigateToPose를 다시 실행하였다.

---

## tb3_2

`tb3_2`에서도 NavigateToPose action server가 존재하는 것을 확인하였다.

```text
/tb3_2/navigate_to_pose
Action server:
    /tb3_2/bt_navigator
```

일부 lifecycle service는 응답이 지연되거나 무응답인 경우가 있었지만, `controller_server`의 activate 요청에서 다음과 같은 결과를 확인하였다.

```text
Unknown transition requested, available ones are:
- deactivate [4]
- shutdown [7]
```

이는 해당 lifecycle node가 이미 active 상태임을 의미하였다.

따라서 action server의 실제 동작을 통해 최종적으로 검증하였다.

---

# Chapter 7. NavigateToPose Verification

## tb3_0

`tb3_0`의 현재 pose를 확인한 후 짧은 거리의 목표를 설정하여 NavigateToPose를 실행하였다.

```text
Goal:
x = -4.0
y = 4.2
```

목표에 정상적으로 접근하였으며:

```text
Goal finished with status: SUCCEEDED
```

를 확인하였다.

이후 추가 목표에서도 다시:

```text
Goal finished with status: SUCCEEDED
```

를 확인하였다.

---

## tb3_1

초기에는 lifecycle이 완전히 구성되지 않은 상태에서 NavigateToPose를 실행하여 다음과 같이 실패하였다.

```text
number_of_recoveries: 37
distance_remaining: 0.0

Goal finished with status: ABORTED
```

이후 `behavior_server` 및 관련 Nav2 lifecycle을 정상적으로 active 상태로 구성한 뒤 다시 테스트하였다.

현재 pose:

```text
x = 4.5
y = 4.2
```

먼저 짧은 거리의 목표:

```text
x = 4.8
y = 4.2
```

를 실행하여:

```text
number_of_recoveries: 0
Goal finished with status: SUCCEEDED
```

를 확인하였다.

이후 더 긴 거리의 목표:

```text
x = 3.3
y = 4.2
```

를 실행하여 정상적으로 주행하고 목표에 도달하는 것을 확인하였다.

---

## tb3_2

`tb3_2`의 NavigateToPose action server가 정상적으로 존재하는 것을 확인하였다.

```text
/tb3_2/navigate_to_pose
Action server:
    /tb3_2/bt_navigator
```

현재 pose는:

```text
x = -6.0
y = -3.3
```

였으며, 짧은 거리의 목표:

```text
x = -5.5
y = -3.3
```

를 설정하였다.

NavigateToPose 실행 결과:

```text
Goal finished with status: SUCCEEDED
```

를 확인하였다.

따라서 3대의 TurtleBot3 모두에서 NavigateToPose 기반 자율주행이 정상적으로 동작함을 확인하였다.

---

# Chapter 8. Final Result

## Multi-Robot Nav2 Verification

최종적으로 다음과 같은 결과를 확인하였다.

```text
tb3_0 → NavigateToPose → SUCCEEDED
tb3_1 → NavigateToPose → SUCCEEDED
tb3_2 → NavigateToPose → SUCCEEDED
```

또한 3대의 로봇이 동시에 실행되는 환경에서:

```text
3 × SLAM Toolbox
        ↓
Map Merge
        ↓
3 × Nav2
        ↓
NavigateToPose
```

구성이 정상적으로 동작하는 것을 확인하였다.

---

## Final Pipeline

현재까지 구현 및 검증된 Multi-Robot Navigation pipeline:

```text
TurtleBot3 ×3
      ↓
Individual SLAM
      ↓
/tb3_0/map
/tb3_1/map
/tb3_2/map
      ↓
TF-based Map Alignment
      ↓
Map Merge
      ↓
/merged_map
      ↓
Nav2 ×3
      ↓
Planner
      ↓
DWB Controller
      ↓
NavigateToPose
      ↓
Autonomous Navigation
```

---

## Lab Summary

* 3대 TurtleBot3의 Nav2 구성
* Nav2 lifecycle 문제 분석 및 해결
* Behavior Tree activation 문제 해결
* `behavior_server`와 `/spin` action server 관계 확인
* `bt_navigator` activation 성공
* 3대 로봇의 `/navigate_to_pose` action server 확인
* 3대 로봇의 NavigateToPose 실제 주행 검증
* Multi-Robot SLAM + Map Merge + Nav2 통합 환경 구축 완료

---

# Next Step

NavigateToPose 기반의 개별 로봇 navigation이 검증되었으므로, 다음 단계에서는 이를 Multi-Robot Cooperative Exploration으로 확장한다.

```text
Merged Map
    ↓
Frontier Detection
    ↓
Frontier Filtering
    ↓
Multi-Robot Frontier Assignment
    ↓
Robot-specific Navigation Goal
    ↓
NavigateToPose ×3
    ↓
Cooperative Exploration
```

최종 목표는 3대의 로봇이 하나의 merged map을 공유하면서 서로 다른 frontier를 할당받고 동시에 탐색하는 것이다.
