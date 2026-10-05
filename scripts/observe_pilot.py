"""Read-only sensor/costmap witness; its outputs are never passed to the Agent."""

import argparse
import json
import math
import time
from pathlib import Path


def gate_cell_count(grid):
    """Lethal cells overlapping the known gate footprint in an axis-aligned map."""
    info = grid.info
    if info.origin.orientation.x or info.origin.orientation.y or info.origin.orientation.z:
        raise ValueError("Rotated costmap unsupported")
    x0 = max(0, math.floor((-3.75 - info.origin.position.x) / info.resolution))
    x1 = min(info.width, math.ceil((-3.15 - info.origin.position.x) / info.resolution))
    y0 = max(0, math.floor((-1.8 - info.origin.position.y) / info.resolution))
    y1 = min(info.height, math.ceil((-0.2 - info.origin.position.y) / info.resolution))
    if x0 >= x1 or y0 >= y1:
        return None
    return sum(grid.data[y * info.width + x] == 100 for y in range(y0, y1) for x in range(x0, x1))


def main():
    import numpy as np
    import rclpy
    from geometry_msgs.msg import PolygonStamped
    from nav2_msgs.msg import CollisionMonitorState
    from nav_msgs.msg import OccupancyGrid
    from nav_msgs.msg import Path as RosPath
    from rclpy.parameter import Parameter
    from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
    from rclpy.time import Time
    from sensor_msgs.msg import LaserScan
    from tf2_ros import Buffer, TransformListener

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", required=True)
    p.add_argument("--duration", type=float, default=600)
    args = p.parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    rclpy.init(domain_id=42)
    node = rclpy.create_node(
        "jenllm_pilot_witness", parameter_overrides=[Parameter("use_sim_time", value=True)]
    )
    buffer = Buffer()
    listener = TransformListener(buffer, node)
    state = {}
    detail = {}

    def scan(msg):
        try:
            tf = buffer.lookup_transform("map", msg.header.frame_id, Time())
            stamp = tf.header.stamp.sec + tf.header.stamp.nanosec / 1e9
            scan_stamp = msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9
            if abs(stamp - scan_stamp) > 1:
                raise ValueError("stale transform")
            q, t = tf.transform.rotation, tf.transform.translation
            ranges = np.asarray(msg.ranges)
            angles = msg.angle_min + np.arange(len(ranges)) * msg.angle_increment
            valid = np.isfinite(ranges) & (ranges >= msg.range_min) & (ranges <= msg.range_max)
            lx = ranges[valid] * np.cos(angles[valid])
            ly = ranges[valid] * np.sin(angles[valid])
            x = t.x + (1 - 2 * (q.y * q.y + q.z * q.z)) * lx + 2 * (q.x * q.y - q.w * q.z) * ly
            y = t.y + 2 * (q.x * q.y + q.w * q.z) * lx + (1 - 2 * (q.x * q.x + q.z * q.z)) * ly
            hits = int(np.sum((x >= -3.75) & (x <= -3.15) & (y >= -1.8) & (y <= -0.2)))
            detail["laser"] = {
                "stamp": scan_stamp,
                "tf_stamp": stamp,
                "frame": msg.header.frame_id,
                "range_min": msg.range_min,
                "range_max": msg.range_max,
                "angle_min": msg.angle_min,
                "angle_increment": msg.angle_increment,
                "ranges": [float(v) if math.isfinite(v) else None for v in ranges],
                "map_xy": np.column_stack((x, y)).tolist(),
                "map_translation": [t.x, t.y, t.z],
                "map_rotation_xyzw": [q.x, q.y, q.z, q.w],
            }
            state.pop("scan_error", None)
            state["scan"] = {"gate_hits": hits, "stamp": scan_stamp, "received": time.monotonic()}
        except Exception as e:
            state["scan_error"] = type(e).__name__

    def grid(msg, key):
        # Bounded pilot arena crop, for offline diagnosis only; not an Agent input.
        r = msg.info.resolution
        ox, oy = msg.info.origin.position.x, msg.info.origin.position.y
        x0, x1 = max(0, int((-8 - ox) / r)), min(msg.info.width, int((0 - ox) / r))
        y0, y1 = max(0, int((-5 - oy) / r)), min(msg.info.height, int((3 - oy) / r))
        if x0 < x1 and y0 < y1:
            data = np.asarray(msg.data).reshape(msg.info.height, msg.info.width)[y0:y1, x0:x1]
            detail[key] = {
                "frame": msg.header.frame_id,
                "stamp": msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9,
                "received": time.monotonic(),
                "resolution": r,
                "origin": [ox + x0 * r, oy + y0 * r],
                "data": data.tolist(),
            }
        state[key] = {
            "gate_lethal_cells": gate_cell_count(msg),
            "stamp": msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9,
            "received": time.monotonic(),
            "frame": msg.header.frame_id,
        }

    def path(msg, key):
        if not msg.poses:
            return
        end = msg.poses[-1].pose.position
        state[key] = {
            "frame": msg.header.frame_id,
            "stamp": msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9,
            "received": time.monotonic(),
            "points": len(msg.poses),
            "end_x": end.x,
            "end_y": end.y,
        }
        # Read-only debugging evidence, never consumed by the mission or its policy.
        with output.with_name("paths.jsonl").open("a") as stream:
            stream.write(
                json.dumps(
                    {
                        "kind": key,
                        "monotonic_s": time.monotonic(),
                        **state[key],
                        "xy": [[p.pose.position.x, p.pose.position.y] for p in msg.poses],
                    }
                )
                + "\n"
            )

    for key, topic in [("planner_path", "/plan"), ("controller_path", "/received_global_plan")]:
        node.create_subscription(RosPath, topic, lambda m, k=key: path(m, k), 10)

    node.create_subscription(LaserScan, "/scan", scan, qos_profile_sensor_data)
    qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    for key, topic in [("local", "/local_costmap/costmap"), ("global", "/global_costmap/costmap")]:
        node.create_subscription(OccupancyGrid, topic, lambda m, k=key: grid(m, k), qos)

    def footprint(msg, key):
        detail[key + "_footprint"] = {
            "frame": msg.header.frame_id,
            "stamp": msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9,
            "xy": [[p.x, p.y] for p in msg.polygon.points],
        }

    for key in ["local", "global"]:
        node.create_subscription(
            PolygonStamped,
            f"/{key}_costmap/published_footprint",
            lambda m, k=key: footprint(m, k),
            10,
        )

    node.create_subscription(
        CollisionMonitorState,
        "/collision_monitor_state",
        lambda m: state.update(collision_action=m.action_type),
        10,
    )
    end = time.monotonic() + args.duration
    last = 0
    try:
        while rclpy.ok() and time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=0.1)
            now = time.monotonic()
            if now - last >= 0.5:
                last = now
                sample = {
                    "monotonic_s": now,
                    "sim_time_s": node.get_clock().now().nanoseconds / 1e9,
                    **state,
                }
                try:
                    tf = buffer.lookup_transform("map", "base_link", Time())
                    t = tf.transform.translation
                    q = tf.transform.rotation
                    yaw = math.atan2(
                        2 * (q.w * q.z + q.x * q.y),
                        1 - 2 * (q.y * q.y + q.z * q.z),
                    )
                    sample["pose"] = {
                        "x": t.x,
                        "y": t.y,
                        "yaw": yaw,
                        "rotation_xyzw": [q.x, q.y, q.z, q.w],
                    }
                except Exception:
                    pass
                with output.with_name("sensor-detail.jsonl").open("a") as stream:
                    stream.write(
                        json.dumps(
                            {
                                "monotonic_s": now,
                                "sim_time_s": sample["sim_time_s"],
                                **detail,
                            }
                        )
                        + "\n"
                    )
                with output.open("a") as f:
                    f.write(json.dumps(sample) + "\n")
    finally:
        del listener
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
