import rclpy
from rclpy.node import Node
from nav_msgs.msg import OccupancyGrid
import tf2_ros
from rclpy.duration import Duration
import math
from visualization_msgs.msg import Marker
from geometry_msgs.msg import PoseStamped
from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionClient
from rosgraph_msgs.msg import Clock
from rclpy.qos import qos_profile_sensor_data
from collections import deque

class FrontierDetect(Node):
    def __init__(self):
        super().__init__('frontier_detect')

        self.navigation_active = {
            'tb3_0': False,
            'tb3_1': False,
            'tb3_2': False
        }
        self.visited_goals = []

        self.latest_map = None

        self.exploration_complete = False

        self.next_goal_timer = self.create_timer(
            0.5,
            self.process_next_goal
        )
        self.next_goal_timer.cancel()

        self.map_sub = self.create_subscription(
            OccupancyGrid,
            '/merged_map',
            self.map_callback,
            10
        )
        self.map_received = False

        self.tf_buffer = tf2_ros.Buffer()
        self.tf_listener = tf2_ros.TransformListener(
            self.tf_buffer,
            self
        )

        self.goal_marker_pub = self.create_publisher(
            Marker,
            '/frontier_goal',
            10
        )

        self.goal_pose_pub = self.create_publisher(
            PoseStamped,
            '/frontier_goal_pose',
            10
        )

        self.robots = ['tb3_0', 'tb3_1', 'tb3_2']

        self.MAX_ASSIGNMENT_DISTANCE = 3.0

        self.nav_clients = {
            robot: ActionClient(
                self,
                NavigateToPose,
                f'/{robot}/navigate_to_pose'
            )
            for robot in self.robots
        }

        # --- progress watchdog (1117) ---
        self.PROGRESS_TIMEOUT = 30.0   # sim 초 동안
        self.PROGRESS_DIST = 0.3       # 이만큼(m) 못 움직이면 goal cancel
        self.sim_now = 0.0
        self.goal_handles = {}
        self.progress = {}
        self.create_subscription(Clock, '/clock', self._clock_cb, qos_profile_sensor_data)
        self.watchdog_timer = self.create_timer(2.0, self._watchdog)

        # --- 1125: 탐색 완료 확인 + 탐색 경계 ---
        self.COMPLETE_CONFIRM = 3      # 전원 idle + 후보 없음이 서로 다른 새 맵에서 연속 3번이면 완료
        self._confirm_count = 0
        self._confirm_last_map = None
        # world 좌표 사각형 (xmin, ymin, xmax, ymax): 이 안의 frontier는 버림 (house world 집 밖 마당)
        self.EXPLORE_EXCLUDE = [(-4.9, -20.0, 4.75, -0.2)]

    def _try_complete(self, msg, reason):
        # 1125: 후보가 없을 때 바로 완료하지 않는다.
        if any(self.navigation_active.values()):
            self.get_logger().info(f'{reason}; waiting for moving robots')
            self._confirm_count = 0
            return
        if self._confirm_last_map is not msg:
            self._confirm_last_map = msg
            self._confirm_count += 1
        if self._confirm_count >= self.COMPLETE_CONFIRM:
            self.exploration_complete = True
            self.get_logger().info(f'{reason}; confirm {self._confirm_count}/{self.COMPLETE_CONFIRM}')
            self.get_logger().info('========== EXPLORATION COMPLETE ==========')
            return
        self.get_logger().info(
            f'{reason}; confirm {self._confirm_count}/{self.COMPLETE_CONFIRM}, waiting for fresh map')

    def _clock_cb(self, msg):
        self.sim_now = msg.clock.sec + msg.clock.nanosec * 1e-9

    def _robot_xy(self, robot):
        try:
            t = self.tf_buffer.lookup_transform(
                'world', f'{robot}/base_footprint', rclpy.time.Time())
            return (t.transform.translation.x, t.transform.translation.y)
        except Exception:
            return None

    def _watchdog(self):
        for robot, gh in list(self.goal_handles.items()):
            if gh is None or not self.navigation_active.get(robot):
                continue
            p = self._robot_xy(robot)
            if p is None:
                continue
            pr = self.progress.get(robot)
            if pr is None or math.hypot(p[0] - pr[0][0], p[1] - pr[0][1]) >= self.PROGRESS_DIST:
                self.progress[robot] = (p, self.sim_now)
                continue
            stuck = self.sim_now - pr[1]
            if stuck > self.PROGRESS_TIMEOUT:
                self.get_logger().warn(
                    f'{robot} no progress for {stuck:.0f} s (sim) -> cancel goal')
                self.goal_handles[robot] = None
                self.progress.pop(robot, None)
                gh.cancel_goal_async()

    def get_robot_positions(self):
        robot_positions = {}

        for robot in self.robots:
            try:
                transform = self.tf_buffer.lookup_transform(
                    'world',
                    f'{robot}/base_footprint',
                    rclpy.time.Time()
                )

                robot_positions[robot] = (
                    transform.transform.translation.x,
                    transform.transform.translation.y
                )

            except (
                tf2_ros.LookupException,
                tf2_ros.ConnectivityException,
                tf2_ros.ExtrapolationException
            ) as e:
                self.get_logger().warn(
                    f'TF not available for {robot}: {e}'
                )
                return None

        return robot_positions


    def is_safe_goal(self, x, y, width, height, data, clearance_cells):
        for dy in range(-clearance_cells, clearance_cells + 1):
            for dx in range(-clearance_cells, clearance_cells + 1):
                nx = x + dx
                ny = y + dy

                if nx <0 or nx >= width or ny < 0 or ny >= height :
                    return False

                index = ny * width + nx

                # 1125: unknown(-1)은 허용, occupied만 막는다
                if data[index] > 50:
                    return False
        return True
    
    def publish_goal_marker(self, x, y) :
        marker = Marker()
        marker.header.frame_id = 'world'
        marker.header.stamp = self.get_clock().now().to_msg()

        marker.ns = 'frontier_goal'
        marker.id = 0

        marker.type = Marker.SPHERE
        marker.action = Marker.ADD

        marker.pose.position.x = x
        marker.pose.position.y = y
        marker.pose.position.z = 0.15

        marker.pose.orientation.x = 0.0
        marker.pose.orientation.y = 0.0
        marker.pose.orientation.z = 0.0
        marker.pose.orientation.w = 1.0

        marker.scale.x = 0.3
        marker.scale.y = 0.3
        marker.scale.z = 0.3

        marker.color.a = 1.0
        marker.color.r = 1.0
        marker.color.g = 0.0
        marker.color.b = 0.0

        self.goal_marker_pub.publish(marker)

    def send_navigation_goal(self, robot, goal_pose):

        nav_client = self.nav_clients[robot]

        if not nav_client.wait_for_server(timeout_sec=2.0):
            self.get_logger().error(
                f'{robot} NavigateToPose action server not available'
            )
            return False

        self.navigation_active[robot] = True

        goal_msg = NavigateToPose.Goal()
        goal_msg.pose = goal_pose

        self.get_logger().info(
            f'Sending navigation goal to {robot}: '
            f'({goal_pose.pose.position.x:.3f}, '
            f'{goal_pose.pose.position.y:.3f})'
        )

        send_goal_future = nav_client.send_goal_async(
            goal_msg
        )

        send_goal_future.add_done_callback(
            lambda future: self.goal_response_callback(
                future,
                robot
            )
        )

        return True

    def goal_response_callback(self, future, robot):

        goal_handle = future.result()

        if not goal_handle.accepted:
            self.get_logger().warn(
                'Navigation goal rejected'
            )
            self.navigation_active[robot] = False

            if True:  # async
                self.next_goal_timer.reset()

            return

        self.get_logger().info(
            f'{robot} navigation goal accepted'
        )

        self.goal_handles[robot] = goal_handle
        self.progress.pop(robot, None)

        result_future = goal_handle.get_result_async()

        result_future.add_done_callback(
            lambda future: self.navigation_result_callback(
                future,
                robot
            )
        )

    def navigation_result_callback(self, future, robot):

        result = future.result()

        status = result.status

        if status == 4:
            self.get_logger().info(
                f'{robot} Navigation goal SUCCEEDED'
            )

        else:
            self.get_logger().warn(
                f'{robot} Navigation goal finished with status: {status}'
            )

        self.navigation_active[robot] = False
        self.goal_handles.pop(robot, None)

        # 모든 로봇의 navigation이 끝난 경우에만
        # 다음 frontier assignment 실행
        if True:  # async: 도착한 로봇은 바로 재할당 요청
            self.get_logger().info(
                f'{robot} idle -> request next assignment'
            )
            self.next_goal_timer.reset()

    def is_frontier(self, x, y, width, height, data) :
        index = y * width + x

        #Current cell must be free
        if data[index] != 0:
            return False

        neighbors =[
            (x+1, y),
            (x-1, y),
            (x, y+1),
            (x, y-1)
        ]

        for nx, ny in neighbors:
            if 0 <= nx < width and 0 <= ny < height :
                neighbor_index = ny * width + nx

                if data[neighbor_index] == -1:
                    return True
        return False

    def process_next_goal(self):

        # Timer는 한 번만 실행
        self.next_goal_timer.cancel()

        if all(self.navigation_active.values()):
            return

        if self.latest_map is None:
            self.get_logger().warn(
                'No map available for next frontier'
            )
            return

        if getattr(self, '_planned_map', None) is self.latest_map:
            self.get_logger().info('Waiting for fresh merged map before next assignment')
            return

        self.get_logger().info(
            'Processing next frontier goal...'
        )

        self.map_callback(self.latest_map)

    def _fill_ray_gaps(self, msg):
        # 라이다 광선 사이 unknown 틈을 free로 메움 (8이웃 중 free>=5, occupied 0), 2회 반복
        import numpy as np
        w, h = msg.info.width, msg.info.height
        g = np.array(msg.data, dtype=np.int16).reshape(h, w)
        filled = 0
        for _ in range(2):
            p = np.pad(g, 1, constant_values=-1)
            free = np.zeros(g.shape, dtype=np.int16)
            occ = np.zeros(g.shape, dtype=np.int16)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nb = p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
                    free += (nb == 0)
                    occ += (nb > 50)
            fill = (g == -1) & (free >= 5) & (occ == 0)
            filled += int(fill.sum())
            g[fill] = 0
        # --- 1117b: 맵 가장자리에 닿지 않는 작은 unknown 덩어리 = 구멍(가구 밑 등) -> occupied 처리
        from collections import deque
        HOLE_AREA_M2 = 4.0
        hole_max = int(HOLE_AREA_M2 / (msg.info.resolution ** 2))
        unk = (g == -1)
        seen = np.zeros(g.shape, dtype=bool)
        holes = hole_cells = 0
        uy, ux = np.nonzero(unk)
        for sy, sx in zip(uy.tolist(), ux.tolist()):
            if seen[sy, sx]:
                continue
            seen[sy, sx] = True
            comp = [(sy, sx)]
            q = deque(comp)
            border = False
            while q:
                y, x = q.popleft()
                if y == 0 or x == 0 or y == h - 1 or x == w - 1:
                    border = True
                for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= ny < h and 0 <= nx < w and unk[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
                        comp.append((ny, nx))
            if not border and len(comp) < hole_max:
                for y, x in comp:
                    g[y, x] = 100
                holes += 1
                hole_cells += len(comp)
        self.get_logger().info(f'removed unknown holes: {holes} ({hole_cells} cells)')
        self.get_logger().info(f'ray-gap filled cells: {filled}')
        return g.flatten().tolist()

    def map_callback(self, msg):
        self.map_received = True

        # 항상 최신 map 저장
        self.latest_map = msg

        if self.exploration_complete:
            return

        # 현재 Navigation 진행 중이면
        # 새로운 frontier goal을 계산/전송하지 않음
        if all(self.navigation_active.values()):
            return
        self._planned_map = msg  # 이 맵으로 할당 진행

        data = self._fill_ray_gaps(msg)

        width = msg.info.width
        height = msg.info.height

        resolution = msg.info.resolution
        origin = msg.info.origin

        self.get_logger().info(
            f'resolution: {resolution}'
        )
        self.get_logger().info(
            f'origin: {origin.position.x}, {origin.position.y}'
        )

        self.get_logger().info(
            f'origin orientation: '
            f'({origin.orientation.x}, '
            f'{origin.orientation.y}, '
            f'{origin.orientation.z}, '
            f'{origin.orientation.w})'
        )

        frontier_cells = []

        for y in range(height):
            for x in range(width):
                if self.is_frontier(x, y, width, height, data):
                    frontier_cells.append((x, y))

        # 1125: 탐색 경계 밖(집 밖) frontier 제거
        ox_e = msg.info.origin.position.x
        oy_e = msg.info.origin.position.y
        res_e = msg.info.resolution
        def _excluded(cx, cy):
            wx = ox_e + cx * res_e
            wy = oy_e + cy * res_e
            return any(x0 <= wx <= x1 and y0 <= wy <= y1 for x0, y0, x1, y1 in self.EXPLORE_EXCLUDE)
        n_before = len(frontier_cells)
        frontier_cells = [c for c in frontier_cells if not _excluded(*c)]
        if n_before != len(frontier_cells):
            self.get_logger().info(
                f'outside-house frontier cells ignored: {n_before - len(frontier_cells)}')

        frontier_set = set(frontier_cells)

        if frontier_cells:
            test_cell = frontier_cells[0]

            self.get_logger().info(
                f'test cell: {test_cell}'
            )

            self.get_logger().info(
                f'is frontier: {test_cell in frontier_set}'
            )

        visited = set()
        clusters = []

        for start in frontier_cells:
            if start in visited:
                continue

            queue = []
            cluster = []
            
            visited.add(start)
            queue.append(start)
    
            while queue:
                current = queue.pop(0)
    
                x, y = current
    
                neighbors = [
                    (x + 1, y),
                    (x - 1, y),
                    (x, y + 1),
                    (x, y - 1)
                ]
    
                for neighbor in neighbors :
                    # self.get_logger().info(
                    #     f'neighbor: {neighbor}, '
                    #     f'is frontier: {neighbor in frontier_set}, '
                    #     f'is visited: {neighbor in visited}'
                    # )
    
                    if neighbor in frontier_set and neighbor not in visited:
                        visited.add(neighbor)
                        queue.append(neighbor)
    
                        # self.get_logger().info(
                        #     f'added: {neighbor}'
                        # )
    
                # self.get_logger().info(
                #     f'queue after neighbors: {queue}'
                # )
    
                # self.get_logger().info(
                #     f'visited after neighbors: {visited}'
                # )
    
                cluster.append(current)

            clusters.append(cluster)

        min_cluster_size = 5

        filtered_clusters = [
            cluster
            for cluster in clusters
            if len(cluster) >= min_cluster_size
        ]

        self.get_logger().info(
            f'Filtered clusters: {len(filtered_clusters)} '
            f'/ {len(clusters)}'
        )

        clusters = filtered_clusters

        goal_candidates = []

        # TurtleBot3가 들어갈 수 있도록 주변 약 20 cm를 Free로 요구
        clearance_cells = max(1, round(0.20 / resolution))

        # Centroid 주변에서 Safe Goal을 찾을 탐색 범위
        search_radius_cells = max(1, round(1.0 / resolution))

        for cluster in clusters:

            xs = []
            ys = []

            for x, y in cluster:
                xs.append(x)
                ys.append(y)

            center_x = sum(xs) / len(xs)
            center_y = sum(ys) / len(ys)

            # 1125: 중심에 가장 가까운 frontier 셀(anchor)에서 free 셀만 따라 BFS.
            # 처음 만나는 safe 셀이 후보 -> 벽 너머 셀이 뽑히지 않는다.
            anchor = min(cluster, key=lambda c: (c[0] - center_x) ** 2 + (c[1] - center_y) ** 2)
            best_goal = None
            seen_c = {anchor}
            q = deque([(anchor, 0)])
            while q:
                (cx, cy), steps = q.popleft()
                if self.is_safe_goal(cx, cy, width, height, data, clearance_cells):
                    best_goal = (cx, cy)
                    break
                if steps >= search_radius_cells:
                    continue
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < width and 0 <= ny < height and (nx, ny) not in seen_c \
                            and data[ny * width + nx] == 0:
                        seen_c.add((nx, ny))
                        q.append(((nx, ny), steps + 1))

            # Safe Goal을 찾은 경우
            if best_goal is not None:

                goal_x, goal_y = best_goal

                map_x = (
                    origin.position.x +
                    goal_x * resolution
                )

                map_y = (
                    origin.position.y +
                    goal_y * resolution
                )

                goal_candidates.append(
                    (map_x, map_y)
                )


        print('Valid goal candidates:', len(goal_candidates))

        if not goal_candidates:
            self._try_complete(msg, 'No valid frontier goals available')
            return

        if goal_candidates:

            robot_positions = self.get_robot_positions()

            if robot_positions is None:
                return

            for robot, (x, y) in robot_positions.items():
                self.get_logger().info(
                    f'{robot} Position: ({x:.3f}, {y:.3f})'
                )

            # 방문한 goal 주변은 제외
            unvisited_goals = []

            for goal_x, goal_y in goal_candidates:

                already_visited = False

                for visited_x, visited_y in self.visited_goals:

                    visited_distance = math.sqrt(
                        (goal_x - visited_x) ** 2 +
                        (goal_y - visited_y) ** 2
                    )

                    if visited_distance < 0.8:
                        already_visited = True
                        break

                if not already_visited:
                    unvisited_goals.append(
                        (goal_x, goal_y)
                    )

            self.get_logger().info(
                f'Unvisited goal candidates: '
                f'{len(unvisited_goals)}'
            )

            if not unvisited_goals:
                self._try_complete(msg, 'No unvisited frontier goal available')
                return

            # -------------------------------------------------
            # Utility 기반 할당 (정보량 - 거리), 비동기: idle 로봇만
            # -------------------------------------------------
            W_INFO = 10.0   # unknown 비율 1.0 = 10 m 이동 가치
            INFO_R = 1.5    # 정보량 추정 반경 (m)
            SEP = 2.5       # 다른 로봇 goal과 최소 간격 (m)
            MIN_D = 0.4     # 너무 가까운 goal 제외 (m) (1118: 0.8 -> 0.4)
            NEAR_MARGIN = 3.0  # 1118: 다른 로봇이 이만큼(m) 더 가까운 후보는 그 로봇 몫

            def other_nearer(r, g, d):
                # 다른 로봇(이동 중 포함)이 g에 NEAR_MARGIN 이상 더 가까우면 그 로봇 몫 (그 로봇 바로 옆이어도 뺏지 않음)
                for o, p in robot_positions.items():
                    if o == r:
                        continue
                    do = math.hypot(g[0] - p[0], g[1] - p[1])
                    if do < d - NEAR_MARGIN:
                        return True
                return False
            res = msg.info.resolution
            ox0 = msg.info.origin.position.x
            oy0 = msg.info.origin.position.y
            rc = int(INFO_R / res)

            def info_gain(gx, gy):
                cx = int((gx - ox0) / res)
                cy = int((gy - oy0) / res)
                unk = tot = 0
                for yy in range(max(0, cy - rc), min(height, cy + rc + 1)):
                    for xx in range(max(0, cx - rc), min(width, cx + rc + 1)):
                        if (xx - cx) ** 2 + (yy - cy) ** 2 <= rc * rc:
                            tot += 1
                            if data[yy * width + xx] == -1:
                                unk += 1
                return unk / tot if tot else 0.0

            if not hasattr(self, 'current_goals'):
                self.current_goals = {}
            busy = [g for r, g in self.current_goals.items() if self.navigation_active[r]]
            idle = {r: pos for r, pos in robot_positions.items() if not self.navigation_active[r]}
            remaining_goals = [g for g in unvisited_goals
                               if all(math.hypot(g[0] - b[0], g[1] - b[1]) >= SEP for b in busy)]
            gain = {g: info_gain(*g) for g in remaining_goals}
            # 1118c: idle 로봇이 이미 서 있는 후보는 소비(visited), 정보량 낮은 후보 제외
            INFO_MIN = 0.10
            consumed = [g for g in remaining_goals
                        if any(math.hypot(g[0] - p[0], g[1] - p[1]) < MIN_D for p in idle.values())]
            self.visited_goals.extend(consumed)
            low = [g for g in remaining_goals if g not in consumed and gain[g] < INFO_MIN]
            remaining_goals = [g for g in remaining_goals if g not in consumed and g not in low]
            if consumed or low:
                self.get_logger().info(
                    f'consumed (robot already there): {len(consumed)}, low info dropped: {len(low)}, '
                    f'remaining: {len(remaining_goals)}')
            assignments = {}
            while idle and remaining_goals:
                best = None
                for r, (rx, ry) in idle.items():
                    for g in remaining_goals:
                        d = math.hypot(g[0] - rx, g[1] - ry)
                        if d < MIN_D:
                            continue
                        if other_nearer(r, g, d):
                            continue
                        sc = W_INFO * gain[g] - d
                        if best is None or sc > best[0]:
                            best = (sc, r, g, d)
                if best is None:
                    break
                sc, r, g, d = best
                self.get_logger().info(
                    f'{r}: score {sc:.2f} (info {gain[g]:.2f}, dist {d:.2f} m)')
                assignments[r] = (g, d)
                self.current_goals[r] = g
                del idle[r]
                remaining_goals = [q for q in remaining_goals
                                   if math.hypot(q[0] - g[0], q[1] - g[1]) >= SEP]

            # 1118b: 규칙 때문에 못 받은 idle 로봇 -> 다른 로봇 위치/목표에서 FREE_R 이상 떨어진 후보 중 최고점
            FREE_R = 3.0
            for r, (rx, ry) in list(idle.items()):
                others = [p for o, p in robot_positions.items() if o != r]
                others += busy + [a[0] for a in assignments.values()]
                fb = None
                for g in remaining_goals:
                    d = math.hypot(g[0] - rx, g[1] - ry)
                    if d < MIN_D:
                        continue
                    if any(math.hypot(g[0] - p[0], g[1] - p[1]) < FREE_R for p in others):
                        continue
                    sc = W_INFO * gain[g] - d
                    if fb is None or sc > fb[0]:
                        fb = (sc, g, d)
                if fb is None:
                    continue
                sc, g, d = fb
                self.get_logger().info(
                    f'{r}: fallback score {sc:.2f} (info {gain[g]:.2f}, dist {d:.2f} m)')
                assignments[r] = (g, d)
                self.current_goals[r] = g
                del idle[r]
                remaining_goals = [q for q in remaining_goals
                                   if math.hypot(q[0] - g[0], q[1] - g[1]) >= SEP]

            for r, (rx, ry) in idle.items():
                ds = [(g, math.hypot(g[0] - rx, g[1] - ry)) for g in remaining_goals]
                self.get_logger().info(
                    f'{r}: no goal (remaining {len(ds)}, too close {sum(1 for g, d in ds if d < MIN_D)}, '
                    f'other robot nearer {sum(1 for g, d in ds if d >= MIN_D and other_nearer(r, g, d))})')

            # 1118: 후보가 남아 있는데 규칙 때문에 못 준 경우엔 탐색 완료로 판정하지 않고 새 맵 대기
            if not assignments and (any(self.navigation_active.values()) or remaining_goals):
                self.get_logger().info(
                    'No assignment for idle robots now; waiting for fresh map')
                return

            # -------------------------------------------------
            # Assignment 결과 출력
            # -------------------------------------------------

            for robot, (goal, distance) in assignments.items():

                self.get_logger().info(
                    f'Assignment: {robot} -> '
                    f'({goal[0]:.3f}, {goal[1]:.3f}), '
                    f'distance: {distance:.3f} m'
                )

            if not assignments:
                self._try_complete(msg, 'No valid robot-goal assignments')
                return

            self._confirm_count = 0

            # -------------------------------------------------
            # 현재는 assignment 검증 단계
            # 각 로봇에게 실제 NavigateToPose 전송
            # -------------------------------------------------

            for robot, (closest_goal, distance) in assignments.items():

                goal_x = closest_goal[0]
                goal_y = closest_goal[1]

                robot_x, robot_y = robot_positions[robot]

                yaw = math.atan2(
                    goal_y - robot_y,
                    goal_x - robot_x
                )

                goal_pose = PoseStamped()

                goal_pose.header.stamp = (
                    self.get_clock().now().to_msg()
                )

                goal_pose.header.frame_id = 'world'

                goal_pose.pose.position.x = goal_x
                goal_pose.pose.position.y = goal_y
                goal_pose.pose.position.z = 0.0

                goal_pose.pose.orientation.x = 0.0
                goal_pose.pose.orientation.y = 0.0
                goal_pose.pose.orientation.z = math.sin(
                    yaw / 2.0
                )
                goal_pose.pose.orientation.w = math.cos(
                    yaw / 2.0
                )

                self.get_logger().info(
                    f'{robot} Goal: '
                    f'({goal_x:.3f}, {goal_y:.3f}), '
                    f'yaw: {yaw:.3f} rad'
                )

                if self.send_navigation_goal(
                    robot,
                    goal_pose
                ):
                    self.visited_goals.append(
                        closest_goal
                    )
                else:
                    self.get_logger().warn(
                        f'{robot} failed to send navigation goal'
                    )

            self.get_logger().info(
                f'Visited goals: '
                f'{len(self.visited_goals)}'
            )

        cluster_sizes = [len(c) for c in clusters]

        if cluster_sizes:
            self.get_logger().info(
                f'cluster count: {len(cluster_sizes)}, '
                f'min: {min(cluster_sizes)}, '
                f'max: {max(cluster_sizes)}, '
                f'avg: {sum(cluster_sizes) / len(cluster_sizes):.2f}'
            )

            sorted_sizes = sorted(cluster_sizes)
            mid = len(sorted_sizes) // 2

            if len(sorted_sizes) % 2 == 0:
                median = (
                    sorted_sizes[mid - 1] +
                    sorted_sizes[mid]
                ) / 2
            else:
                median = sorted_sizes[mid]

            self.get_logger().info(
                f'cluster median size: {median}'
            )
        self.get_logger().info(
            f'frontier cells: {len(frontier_cells)}'
        )

        self.get_logger().info(
            f'number of clusters: {len(clusters)}'
            )

def main(args=None):
    rclpy.init(args=args)

    node = FrontierDetect()

    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()

        if rclpy.ok() : 
            rclpy.shutdown()

if __name__ == '__main__':
    main()