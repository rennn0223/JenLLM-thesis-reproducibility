"""Bounded Nav2 planning probe. It plans only, never follows a path or sends velocity."""

import math
import threading
from uuid import uuid4


class PathProbe:
    def __init__(self, node, config, log):
        from nav2_msgs.action import ComputePathToPose
        from rclpy.action import ActionClient

        self.node, self.config, self.log = node, config, log
        self.client = ActionClient(node, ComputePathToPose, config["path_action"])
        self.lock = threading.RLock()
        self.pending = False
        self.active = None

    def query(self, goal, navigation_goal_id):
        from nav2_msgs.action import ComputePathToPose

        with self.lock:
            if self.pending:
                return {"healthy": None, "reason": "previous planner request unresolved"}
            if goal is None or not self.client.server_is_ready():
                return {"healthy": None, "reason": "goal or planner unavailable"}
            self.pending = True
        done = threading.Event()
        record = {
            "healthy": None,
            "probe_id": uuid4().hex,
            "navigation_goal_id": navigation_goal_id,
        }
        state = {"abandoned": False, "handle": None}
        self.active = (state, done, record)
        request = ComputePathToPose.Goal()
        request.goal.header.frame_id = self.config["frame"]
        request.goal.header.stamp = self.node.get_clock().now().to_msg()
        request.goal.pose.position.x, request.goal.pose.position.y = float(goal.x), float(goal.y)
        request.goal.pose.orientation.z = math.sin(goal.yaw / 2)
        request.goal.pose.orientation.w = math.cos(goal.yaw / 2)
        request.use_start = False

        def terminal(future):
            with self.lock:
                try:
                    response = future.result()
                    result = response.result
                    points = result.path.poses
                    finite = all(
                        math.isfinite(p.pose.position.x + p.pose.position.y) for p in points
                    )
                    endpoint_error = (
                        math.hypot(
                            points[-1].pose.position.x - goal.x, points[-1].pose.position.y - goal.y
                        )
                        if points and finite
                        else None
                    )
                    stamp = result.path.header.stamp.sec + result.path.header.stamp.nanosec / 1e9
                    age = self.node.get_clock().now().nanoseconds / 1e9 - stamp
                    valid = (
                        response.status == 4
                        and result.error_code == 0
                        and bool(points)
                        and finite
                        and result.path.header.frame_id == self.config["frame"]
                        and -self.config.get("clock_skew_tolerance_s", 0.05)
                        <= age
                        <= self.config["observation_max_age_s"]
                        and endpoint_error <= self.config["position_tolerance_m"]
                    )
                    # Explicit route failures are known negative; infra/TF/timeouts stay unknown.
                    negative = response.status == 6 and result.error_code in (
                        203,
                        204,
                        205,
                        206,
                        208,
                    )
                    record.update(
                        healthy=True if valid else False if negative else None,
                        status=response.status,
                        error_code=result.error_code,
                        error_msg=result.error_msg[:500],
                        points=len(points),
                        endpoint_error_m=endpoint_error,
                        path_stamp=stamp,
                        source_age_s=age,
                        length_m=sum(
                            math.hypot(
                                b.pose.position.x - a.pose.position.x,
                                b.pose.position.y - a.pose.position.y,
                            )
                            for a, b in zip(points, points[1:])
                        )
                        if finite
                        else None,
                    )
                    self.pending = False
                except Exception as error:
                    record.update(healthy=None, error_type=type(error).__name__)
                    # Ambiguous planner completion blocks further probes in this process.
                self.log.event("path_probe_result", **record, abandoned=state["abandoned"])
                done.set()

        def accepted(future):
            with self.lock:
                try:
                    handle = future.result()
                    state["handle"] = handle
                    if not handle.accepted:
                        record.update(reason="planner rejected goal")
                        self.pending = False
                        self.log.event("path_probe_rejected", **record)
                        done.set()
                        return
                    handle.get_result_async().add_done_callback(terminal)
                    if state["abandoned"]:
                        handle.cancel_goal_async()
                except Exception as error:
                    record.update(error_type=type(error).__name__)
                    self.log.event("path_probe_error", **record, phase="acceptance")
                    done.set()

        self.log.event(
            "path_probe_requested",
            probe_id=record["probe_id"],
            navigation_goal_id=navigation_goal_id,
        )
        try:
            self.client.send_goal_async(request).add_done_callback(accepted)
        except Exception as error:
            record.update(error_type=type(error).__name__)
            self.log.event("path_probe_error", **record, phase="dispatch")
            return record
        if not done.wait(self.config["diagnostic_timeout_s"]):
            with self.lock:
                state["abandoned"] = True
                if state["handle"] is not None and state["handle"].accepted:
                    state["handle"].cancel_goal_async()
                self.log.event("path_probe_timeout", probe_id=record["probe_id"])
                return {
                    "healthy": None,
                    "probe_id": record["probe_id"],
                    "reason": "planner timeout",
                }
        with self.lock:
            return dict(record)

    def close(self):
        # Executor remains alive while waiting for late acceptance/cancellation/result.
        with self.lock:
            if not self.pending or self.active is None:
                return
            state, done, record = self.active
            state["abandoned"] = True
            try:
                if state["handle"] is not None and state["handle"].accepted:
                    state["handle"].cancel_goal_async()
            except Exception as error:
                self.log.event("path_probe_cancel_error", error_type=type(error).__name__)
        done.wait(self.config["diagnostic_timeout_s"])
        with self.lock:
            report = {
                "probe_id": record["probe_id"],
                "unresolved": self.pending,
                "scope": "planning_only_no_motion",
            }
            self.log.event("path_probe_shutdown", **report)
            self.log.write("planner-shutdown.json", report)
