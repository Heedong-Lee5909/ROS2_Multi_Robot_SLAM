import math

import rclpy
from rclpy.node import Node

from nav_msgs.msg import OccupancyGrid

import tf2_ros


class MultiRobotExploration(Node):

    def __init__(self):
        super().__init__('multi_robot_exploration')

        # ============================================================
        # Map
        # ============================================================

        self.latest_map = None

        self.map_sub = self.create_subscription(
            OccupancyGrid,
            '/merged_map',
            self.map_callback,
            10
        )

        # ============================================================
        # TF
        # ============================================================

        self.tf_buffer = tf2_ros.Buffer()
        self.tf_listener = tf2_ros.TransformListener(
            self.tf_buffer,
            self
        )

        self.robot_names = [
            'tb3_0',
            'tb3_1',
            'tb3_2'
        ]

        # ============================================================
        # Timer
        # ============================================================

        self.process_timer = self.create_timer(
            1.0,
            self.process_exploration
        )

        self.processing = False

    # ================================================================
    # Map Callback
    # ================================================================

    def map_callback(self, msg):

        self.latest_map = msg

    # ================================================================
    # Robot Position
    # ================================================================

    def get_robot_positions(self):

        robot_positions = {}

        for robot_name in self.robot_names:

            try:

                transform = self.tf_buffer.lookup_transform(
                    'world',
                    f'{robot_name}/base_footprint',
                    rclpy.time.Time(),
                    timeout=rclpy.duration.Duration(
                        seconds=0.2
                    )
                )

                x = transform.transform.translation.x
                y = transform.transform.translation.y

                robot_positions[robot_name] = (x, y)

            except Exception as e:

                self.get_logger().warn(
                    f'Could not get position of '
                    f'{robot_name}: {e}'
                )

        return robot_positions

    # ================================================================
    # Frontier Detection
    # ================================================================

    def is_frontier(
        self,
        x,
        y,
        width,
        height,
        data
    ):

        index = y * width + x

        # Current cell must be free
        if data[index] != 0:
            return False

        neighbors = [
            (x + 1, y),
            (x - 1, y),
            (x, y + 1),
            (x, y - 1)
        ]

        for nx, ny in neighbors:

            if (
                0 <= nx < width
                and 0 <= ny < height
            ):

                neighbor_index = (
                    ny * width + nx
                )

                if data[neighbor_index] == -1:
                    return True

        return False

    # ================================================================
    # Frontier Clustering
    # ================================================================

    def find_frontier_clusters(
        self,
        width,
        height,
        data
    ):

        frontier_cells = []

        for y in range(height):

            for x in range(width):

                if self.is_frontier(
                    x,
                    y,
                    width,
                    height,
                    data
                ):
                    frontier_cells.append((x, y))

        frontier_set = set(frontier_cells)

        visited = set()
        clusters = []

        for start in frontier_cells:

            if start in visited:
                continue

            queue = [start]
            cluster = []

            visited.add(start)

            while queue:

                current = queue.pop(0)

                cluster.append(current)

                x, y = current

                neighbors = [
                    (x + 1, y),
                    (x - 1, y),
                    (x, y + 1),
                    (x, y - 1)
                ]

                for neighbor in neighbors:

                    if (
                        neighbor in frontier_set
                        and neighbor not in visited
                    ):

                        visited.add(neighbor)
                        queue.append(neighbor)

            clusters.append(cluster)

        return frontier_cells, clusters

    # ================================================================
    # Convert Grid Coordinate -> World Coordinate
    # ================================================================

    def grid_to_world(
        self,
        grid_x,
        grid_y,
        resolution,
        origin
    ):

        world_x = (
            origin.position.x
            + (grid_x + 0.5) * resolution
        )

        world_y = (
            origin.position.y
            + (grid_y + 0.5) * resolution
        )

        return world_x, world_y

    # ================================================================
    # Process Exploration
    # ================================================================

    def process_exploration(self):

        if self.processing:
            return

        if self.latest_map is None:
            return

        self.processing = True

        try:

            msg = self.latest_map

            width = msg.info.width
            height = msg.info.height
            resolution = msg.info.resolution
            origin = msg.info.origin
            data = msg.data

            # --------------------------------------------------------
            # Map information
            # --------------------------------------------------------

            self.get_logger().info(
                '========================================'
            )

            self.get_logger().info(
                f'Merged Map: '
                f'{width} x {height}'
            )

            self.get_logger().info(
                f'Resolution: {resolution:.3f}'
            )

            self.get_logger().info(
                f'Origin: '
                f'({origin.position.x:.3f}, '
                f'{origin.position.y:.3f})'
            )

            # --------------------------------------------------------
            # Robot positions
            # --------------------------------------------------------

            robot_positions = self.get_robot_positions()

            if len(robot_positions) < 3:

                self.get_logger().warn(
                    'Not all robot positions are available'
                )

                return

            self.get_logger().info(
                'Robot Positions:'
            )

            for robot_name in self.robot_names:

                x, y = robot_positions[robot_name]

                self.get_logger().info(
                    f'  {robot_name}: '
                    f'({x:.3f}, {y:.3f})'
                )

            # --------------------------------------------------------
            # Frontier detection
            # --------------------------------------------------------

            frontier_cells, clusters = (
                self.find_frontier_clusters(
                    width,
                    height,
                    data
                )
            )

            self.get_logger().info(
                f'Frontier cells: '
                f'{len(frontier_cells)}'
            )

            self.get_logger().info(
                f'Frontier clusters: '
                f'{len(clusters)}'
            )

            # --------------------------------------------------------
            # Frontier cluster filtering
            # --------------------------------------------------------

            raw_cluster_count = len(clusters)

            MIN_CLUSTER_SIZE = 5

            clusters = [
                cluster
                for cluster in clusters
                if len(cluster) >= MIN_CLUSTER_SIZE
            ]

            self.get_logger().info(
                f'Raw frontier clusters: '
                f'{raw_cluster_count}'
            )

            self.get_logger().info(
                f'Valid frontier clusters: '
                f'{len(clusters)}'
            )

            # --------------------------------------------------------
            # Frontier cluster centers
            # --------------------------------------------------------

            frontier_centers = []

            for cluster_id, cluster in enumerate(
                clusters
            ):

                xs = []
                ys = []

                for x, y in cluster:

                    xs.append(x)
                    ys.append(y)

                center_grid_x = (
                    sum(xs) / len(xs)
                )

                center_grid_y = (
                    sum(ys) / len(ys)
                )

                world_x, world_y = (
                    self.grid_to_world(
                        center_grid_x,
                        center_grid_y,
                        resolution,
                        origin
                    )
                )

                frontier_centers.append(
                    (
                        world_x,
                        world_y,
                        len(cluster)
                    )
                )

            # --------------------------------------------------------
            # Print largest frontier clusters
            # --------------------------------------------------------

            frontier_centers.sort(
                key=lambda item: item[2],
                reverse=True
            )

            self.get_logger().info(
                'Largest Frontier Clusters:'
            )

            for i, (
                x,
                y,
                size
            ) in enumerate(
                frontier_centers[:20]
            ):

                self.get_logger().info(
                    f'  F{i}: '
                    f'({x:.3f}, {y:.3f}), '
                    f'size={size}'
                )

            # --------------------------------------------------------
            # Nearby frontier suppression
            # --------------------------------------------------------

            SUPPRESSION_DISTANCE = 0.50

            filtered_frontiers = []

            for candidate in frontier_centers:

                x, y, size = candidate

                too_close = False

                for selected in filtered_frontiers:

                    selected_x, selected_y, selected_size = selected

                    distance = math.sqrt(
                        (x - selected_x) ** 2
                        + (y - selected_y) ** 2
                    )

                    if distance < SUPPRESSION_DISTANCE:

                        too_close = True
                        break

                if not too_close:
                    filtered_frontiers.append(candidate)


            self.get_logger().info(
                '========================================'
            )

            self.get_logger().info(
                f'Nearby suppression threshold: '
                f'{SUPPRESSION_DISTANCE:.2f} m'
            )

            self.get_logger().info(
                f'Before suppression: '
                f'{len(frontier_centers)}'
            )

            self.get_logger().info(
                f'After suppression: '
                f'{len(filtered_frontiers)}'
            )

            self.get_logger().info(
                'Final Frontier Candidates:'
            )

            for i, (
                x,
                y,
                size
            ) in enumerate(filtered_frontiers):

                self.get_logger().info(
                    f'  G{i}: '
                    f'({x:.3f}, {y:.3f}), '
                    f'size={size}'
                )
            # --------------------------------------------------------
            # Frontier distance matrix
            # --------------------------------------------------------

            self.get_logger().info(
                '========================================'
            )

            self.get_logger().info(
                'Frontier Distance Matrix:'
            )

            # Header
            header = '  '
            for i in range(len(filtered_frontiers)):
                header += f'G{i:<7}'
            self.get_logger().info(header)

            # Distance calculation
            for robot_name in self.robot_names:
                robot_x, robot_y = robot_positions[robot_name]

                row = f'{robot_name:<12}'

                for frontier in filtered_frontiers :
                    frontier_x, frontier_y, _ = frontier

                    distance = math.sqrt(
                        (robot_x - frontier_x) ** 2
                        + (robot_y - frontier_y) ** 2
                    )

                    row += f'{distance:<8.2f}'

                self.get_logger().info(row)

            # --------------------------------------------------------
            # Multi-Robot Frontier Assignment
            # --------------------------------------------------------

            self.get_logger().info(
                '========================================'
            )

            self.get_logger().info(
                'Multi-Robot Frontier Assignment:'
            )

            assignments = {
                robot_name: []
                for robot_name in self.robot_names
            }

            assigned_frontiers = set()

            # --------------------------------------------------------
            # Calculate all robot-frontier distances
            # --------------------------------------------------------

            distance_data = []

            for robot_name in self.robot_names:

                robot_x, robot_y = robot_positions[robot_name]

                for frontier_id, frontier in enumerate(
                    filtered_frontiers
                ):

                    frontier_x, frontier_y, frontier_size = frontier

                    distance = math.sqrt(
                        (robot_x - frontier_x) ** 2
                        + (robot_y - frontier_y) ** 2
                    )

                    distance_data.append(
                        (
                            distance,
                            robot_name,
                            frontier_id
                        )
                    )

            # --------------------------------------------------------
            # Assign closest robot to each frontier
            # --------------------------------------------------------

            distance_data.sort(
                key=lambda item: item[0]
            )

            for distance, robot_name, frontier_id in distance_data:

                if frontier_id in assigned_frontiers:
                    continue

                assignments[robot_name].append(
                    frontier_id
                )

                assigned_frontiers.add(
                    frontier_id
                )

            # --------------------------------------------------------
            # Current Goal Selection
            # --------------------------------------------------------

            self.get_logger().info(
                '========================================'
            )

            self.get_logger().info(
                'Selected Frontier Goals:'
            )

            current_goals = {}

            for robot_name in self.robot_names:

                assigned_frontiers = assignments[robot_name]

                if not assigned_frontiers:

                    self.get_logger().warn(
                        f'{robot_name}: '
                        f'No assigned frontier'
                    )

                    current_goals[robot_name] = None
                    continue

                robot_x, robot_y = robot_positions[robot_name]

                # Find nearest assigned frontier
                nearest_frontier_id = None
                nearest_distance = float('inf')

                for frontier_id in assigned_frontiers:

                    frontier_x, frontier_y, _ = (
                        filtered_frontiers[frontier_id]
                    )

                    distance = math.sqrt(
                        (robot_x - frontier_x) ** 2
                        + (robot_y - frontier_y) ** 2
                    )

                    if distance < nearest_distance:

                        nearest_distance = distance
                        nearest_frontier_id = frontier_id

                # Save current goal
                current_goals[robot_name] = (
                    nearest_frontier_id
                )

                goal_x, goal_y, goal_size = (
                    filtered_frontiers[
                        nearest_frontier_id
                    ]
                )

                self.get_logger().info(
                    f'{robot_name}:'
                )

                self.get_logger().info(
                    f'  G{nearest_frontier_id}'
                )

                self.get_logger().info(
                    f'  Goal: '
                    f'({goal_x:.3f}, {goal_y:.3f})'
                )

                self.get_logger().info(
                    f'  Distance: '
                    f'{nearest_distance:.2f} m'
                )

            # --------------------------------------------------------
            # Print assignments
            # --------------------------------------------------------

            for robot_name in self.robot_names:

                assigned = assignments[robot_name]

                self.get_logger().info(
                    f'{robot_name}: '
                    f'{len(assigned)} frontiers'
                )

                for frontier_id in assigned:

                    x, y, size = filtered_frontiers[frontier_id]

                    self.get_logger().info(
                        f'  G{frontier_id}: '
                        f'({x:.3f}, {y:.3f}), '
                        f'size={size}'
                    )

        finally:

            self.processing = False


def main(args=None):

    rclpy.init(args=args)

    node = MultiRobotExploration()

    try:

        rclpy.spin(node)

    except KeyboardInterrupt:

        pass

    finally:

        node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()