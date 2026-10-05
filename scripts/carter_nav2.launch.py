"""Carter navigation using existing local parameters, without the unused docking server."""

from pathlib import Path

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description(pilot=False):
    carter = Path("/home/nvidia/IsaacSim-ros_workspaces/jazzy_ws/src/navigation/carter_navigation")
    params = str(carter / "params/carter_navigation_params.yaml")
    servers = [
        ("nav2_map_server", "map_server"),
        ("nav2_amcl", "amcl"),
        ("nav2_controller", "controller_server"),
        ("nav2_smoother", "smoother_server"),
        ("nav2_planner", "planner_server"),
        ("nav2_route", "route_server"),
        ("nav2_behaviors", "behavior_server"),
        ("nav2_bt_navigator", "bt_navigator"),
        ("nav2_waypoint_follower", "waypoint_follower"),
        ("nav2_velocity_smoother", "velocity_smoother"),
        ("nav2_collision_monitor", "collision_monitor"),
    ]
    root = Path(__file__).resolve().parents[1]
    goal_checker_overrides = LaunchConfiguration("goal_checker_overrides")
    nodes = []
    for package, name in servers:
        parameters = [params, {"use_sim_time": True}]
        if name in {"controller_server", "bt_navigator", "planner_server"}:
            parameters.append(str(root / "configs/carter_controller_overrides.yaml"))
        if name == "controller_server":
            parameters.append(goal_checker_overrides)
        if pilot:
            parameters.append(str(root / "configs/pilot_nav2.yaml"))
        if name == "map_server":
            parameters.append(
                {
                    "yaml_filename": str(
                        root / "configs/maps/pilot.yaml"
                    )
                    if pilot
                    else str(carter / "maps/carter_warehouse_navigation.yaml")
                }
            )
        remappings = (
            [("cmd_vel", "cmd_vel_nav")]
            if name in {"controller_server", "behavior_server", "velocity_smoother"}
            else []
        )
        nodes.append(
            Node(
                package=package,
                executable=name,
                name=name,
                parameters=parameters,
                remappings=remappings,
                output="screen",
            )
        )
    nodes.append(
        Node(
            package="pointcloud_to_laserscan",
            executable="pointcloud_to_laserscan_node",
            name="pointcloud_to_laserscan",
            output="screen",
            remappings=[("cloud_in", "/front_3d_lidar/lidar_points"), ("scan", "/scan")],
            parameters=[
                {
                    "use_sim_time": True,
                    "target_frame": "front_3d_lidar",
                    "transform_tolerance": 0.01,
                    "min_height": -0.4,
                    "max_height": 1.5,
                    "angle_min": -1.5708,
                    "angle_max": 1.5708,
                    "angle_increment": 0.0087,
                    "scan_time": 0.1,
                    "range_min": 0.05,
                    "range_max": 100.0,
                    "use_inf": True,
                    "inf_epsilon": 1.0,
                }
            ],
        )
    )
    nodes.append(
        Node(
            package="laser_filters",
            executable="scan_to_scan_filter_chain",
            name="scan_to_scan_filter_chain",
            output="screen",
            parameters=[str(root / "configs/carter_scan_filter.yaml")],
            remappings=[("scan", "/scan"), ("scan_filtered", "/scan_external")],
        )
    )
    nodes.append(
        Node(
            package="nav2_lifecycle_manager",
            executable="lifecycle_manager",
            name="jenllm_navigation_lifecycle",
            output="screen",
            parameters=[
                {
                    "use_sim_time": True,
                    "autostart": True,
                    "node_names": [name for _, name in servers],
                }
            ],
        )
    )
    return LaunchDescription(
        [
            DeclareLaunchArgument(
                "goal_checker_overrides",
                default_value=str(root / "configs/carter_goal_checker_simple.yaml"),
                description="Recorded Carter goal-checker profile",
            ),
            *nodes,
        ]
    )
