"""Read-only ROS observations. Never send a goal or publish motion commands."""

import math
import time
from datetime import UTC, datetime


def motion_path_ready(observation):
    publishers = observation.get("motion_publishers", [])
    active_monitor = {
        "name": "collision_monitor",
        "namespace": "/",
        "type": "geometry_msgs/msg/Twist",
    }
    inactive_docking = {
        "name": "docking_server",
        "namespace": "/",
        "type": "geometry_msgs/msg/Twist",
    }
    states = observation.get("lifecycle_states", {})
    return (
        publishers.count(active_monitor) == 1
        and states.get("collision_monitor") == "active"
        and all(
            item == active_monitor
            or (item == inactive_docking and states.get("docking_server") == "inactive")
            for item in publishers
        )
    )


def assess(config, observation):
    """Evaluate a bounded observation window, not a permission to move."""
    clock = observation.get("clock", {})
    odom = observation.get("odom", {})
    tf = observation.get("transform", {})
    max_age = config["observation_max_age_s"]
    sim_now = clock.get("last")
    advancing = clock.get("samples", 0) >= 2 and clock.get("last", 0) > clock.get("first", 0)
    clock_ready = advancing and (
        config["environment"] == "real" or clock.get("receipt_age_s", math.inf) <= max_age
    )

    def fresh(sample):
        stamp, age = sample.get("stamp"), sample.get("receipt_age_s")
        return (
            type(sim_now) in (int, float)
            and type(stamp) in (int, float)
            and type(age) in (int, float)
            and math.isfinite(sim_now + stamp + age)
            and sim_now > 0
            and -config.get("clock_skew_tolerance_s", 0.05) <= sim_now - stamp <= max_age
            and 0 <= age <= max_age
        )

    checks = {
        "action_available": observation.get("actions", {}).get(config["action"])
        == ["nav2_msgs/action/NavigateToPose"],
        "clock_advancing": clock_ready,
        "odometry_fresh": odom.get("samples", 0) >= 2 and fresh(odom),
        "transform_fresh": fresh(tf),
        "odometry_body_frame": odom.get("child_frame") == config["base_frame"],
    }
    return {
        "schema_version": 1,
        "recorded_at": datetime.now(UTC).isoformat(),
        "scope": "read_only_ros_preflight",
        "environment": config["environment"],
        "domain_id": config["domain_id"],
        "clock_source": "simulation" if config["environment"] == "sim" else "system",
        "motion_command_topic": config.get("cmd_vel_topic", "/cmd_vel"),
        "checks": checks,
        "transport_ready": all(checks.values()),
        "registered_goals": list(config.get("goals", {})),
        "goal_sent": False,
        "observations": observation,
        "operator_checks_required": [
            "scene_identity",
            "map_localization_alignment",
            "exclusive_motion_control",
            "reachable_goal_and_limits",
            *(
                ["physical_emergency_stop", "clear_test_area", "onsite_operator"]
                if config["environment"] == "real"
                else []
            ),
        ],
    }


def inspect_ros(config, duration_s=5.0):
    import rclpy
    from lifecycle_msgs.srv import GetState
    from nav_msgs.msg import Odometry
    from rclpy.action import get_action_names_and_types
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.parameter import Parameter
    from rclpy.qos import qos_profile_sensor_data
    from rclpy.time import Time
    from rosgraph_msgs.msg import Clock
    from tf2_ros import Buffer, TransformListener

    if not math.isfinite(duration_s) or not 2 <= duration_s <= 30:
        raise ValueError("Preflight observation window must be between 2 and 30 seconds")
    context = rclpy.context.Context()
    rclpy.init(context=context, domain_id=config["domain_id"])
    use_sim_time = config["environment"] == "sim"
    node = rclpy.create_node(
        "jenllm_preflight",
        context=context,
        enable_rosout=False,
        start_parameter_services=False,
        parameter_overrides=[Parameter("use_sim_time", value=use_sim_time)],
    )
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    buffer = Buffer()
    listener = TransformListener(buffer, node)
    state = {"clock": {}, "odom": {}}

    def seconds(stamp):
        return stamp.sec + stamp.nanosec / 1e9

    def clock_received(message):
        sample = state["clock"]
        value = seconds(message.clock)
        sample.setdefault("first", value)
        sample.update(last=value, received=time.monotonic(), samples=sample.get("samples", 0) + 1)

    def odom_received(message):
        sample = state["odom"]
        sample.update(
            stamp=seconds(message.header.stamp),
            received=time.monotonic(),
            samples=sample.get("samples", 0) + 1,
            frame=message.header.frame_id,
            child_frame=message.child_frame_id,
        )

    clock_sub = (
        node.create_subscription(Clock, "/clock", clock_received, qos_profile_sensor_data)
        if use_sim_time
        else None
    )
    odom_sub = node.create_subscription(
        Odometry, config["odom_topic"], odom_received, qos_profile_sensor_data
    )
    try:
        deadline = time.monotonic() + duration_s
        while time.monotonic() < deadline:
            executor.spin_once(timeout_sec=min(0.1, max(0, deadline - time.monotonic())))
            if not use_sim_time:
                sample = state["clock"]
                value = node.get_clock().now().nanoseconds / 1e9
                sample.setdefault("first", value)
                sample.update(
                    last=value,
                    received=time.monotonic(),
                    samples=sample.get("samples", 0) + 1,
                )
        state["lifecycle_states"] = {}
        for name in ("collision_monitor", "docking_server"):
            client = node.create_client(GetState, f"/{name}/get_state")
            try:
                if client.wait_for_service(timeout_sec=0.5):
                    future = client.call_async(GetState.Request())
                    executor.spin_until_future_complete(future, timeout_sec=1.0)
                    if future.done() and future.exception() is None:
                        state["lifecycle_states"][name] = future.result().current_state.label
            finally:
                node.destroy_client(client)
        state["actions"] = dict(get_action_names_and_types(node))
        state["topics"] = dict(node.get_topic_names_and_types())
        state["motion_publishers"] = [
            {
                "name": endpoint.node_name,
                "namespace": endpoint.node_namespace,
                "type": endpoint.topic_type,
            }
            for endpoint in node.get_publishers_info_by_topic(
                config.get("cmd_vel_topic", "/cmd_vel")
            )
        ]
        state["nodes"] = [
            {"name": name, "namespace": namespace}
            for name, namespace in node.get_node_names_and_namespaces()
            if name != node.get_name()
        ]
        now = time.monotonic()
        for sample in (state["clock"], state["odom"]):
            if "received" in sample:
                sample["receipt_age_s"] = now - sample.pop("received")
        try:
            transform = buffer.lookup_transform(config["frame"], config["base_frame"], Time())
            state["transform"] = {
                "stamp": seconds(transform.header.stamp),
                "receipt_age_s": 0,
                "frame": transform.header.frame_id,
                "child_frame": transform.child_frame_id,
                "x": transform.transform.translation.x,
                "y": transform.transform.translation.y,
            }
        except Exception as error:
            state["transform"] = {"error_type": type(error).__name__}
        return assess(config, state)
    finally:
        if clock_sub is not None:
            node.destroy_subscription(clock_sub)
        node.destroy_subscription(odom_sub)
        listener.unregister()
        executor.shutdown()
        node.destroy_node()
        context.shutdown()
