"""Nav2 simulation transport. Import ROS only when this backend is explicitly selected."""

import fcntl
import json
import math
import threading
import time
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

from .execution import TERMINAL, Observation
from .task_verification import TaskEvidence, VerificationThresholds, verify_task


def wait_for_navigation(node, client, timeout_s=10.0, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + timeout_s
    while node.get_clock().now().nanoseconds <= 0 or not client.server_is_ready():
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        sleep(min(0.02, remaining))
    return True


class Nav2Backend:
    def __init__(self, config, guard_root, log):
        import rclpy
        from nav2_msgs.action import NavigateToPose
        from nav_msgs.msg import Odometry
        from rclpy.action import ActionClient
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import qos_profile_sensor_data
        from tf2_ros import Buffer, TransformListener

        self.config, self.log = config, log
        self.lock = threading.RLock()
        self.state, self.detail = "UNKNOWN", "No goal submitted"
        self.handle, self.goal, self.goal_id = None, None, None
        self.want_cancel, self.cancel_sent = False, False
        self.distance = None
        self.result_status, self.result_time = None, None
        self.odom_time, self.still_since, self.odom_stamp = None, None, None
        self.last_verification_signature = None
        self.last_shadow_verification_signature = None
        self.guard_path = Path(guard_root) / "nav2-unresolved.json"
        self.guard_path.parent.mkdir(parents=True, exist_ok=True)
        self.guard = self.guard_path.with_suffix(".lock").open("a+")
        try:
            fcntl.flock(self.guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self.guard_path.exists():
                raise RuntimeError(
                    f"Unresolved prior navigation: inspect {self.guard_path} before reuse"
                )
        except Exception:
            self.guard.close()
            raise
        self.context = rclpy.context.Context()
        rclpy.init(context=self.context, domain_id=config["domain_id"])
        self.node = rclpy.create_node(
            "jenllm_navigation",
            context=self.context,
            parameter_overrides=[rclpy.parameter.Parameter("use_sim_time", value=True)],
        )
        self.client = ActionClient(self.node, NavigateToPose, config["action"])
        from .path_probe import PathProbe

        self.path_probe = PathProbe(self.node, config, log)
        self.result_error = None
        self.buffer = Buffer()
        self.listener = TransformListener(self.buffer, self.node)
        self.subscription = self.node.create_subscription(
            Odometry, config["odom_topic"], self._odom, qos_profile_sensor_data
        )
        self.executor = SingleThreadedExecutor(context=self.context)
        self.executor.add_node(self.node)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True)
        self.thread.start()
        # Discover before a Navigator task exists. The mission checks its original
        # deadline/cancel request after initialization, before entering dispatch.
        ready = wait_for_navigation(self.node, self.client)
        self.log.event("navigation_transport_initialized", ready=ready, timeout_s=10.0)

    def _reset_stop_hold(self, reason, now):
        self.still_since = None
        self.stop_reset_reason = reason
        self.stop_reset_time = now

    def _odom(self, message):
        with self.lock:
            now = time.monotonic()
            velocity = message.twist.twist
            linear = math.hypot(velocity.linear.x, velocity.linear.y)
            angular = abs(velocity.angular.z)
            stamp = message.header.stamp.sec + message.header.stamp.nanosec / 1e9
            sim_now = self.node.get_clock().now().nanoseconds / 1e9
            fresh = (
                sim_now > 0
                and -self.config.get("clock_skew_tolerance_s", 0.05)
                <= sim_now - stamp
                <= self.config["observation_max_age_s"]
            )
            if (
                not fresh
                or (self.odom_stamp is not None and stamp <= self.odom_stamp)
                or not math.isfinite(linear + angular)
            ):
                reason = (
                    "timestamp_not_fresh"
                    if not fresh
                    else (
                        "non_increasing_stamp"
                        if self.odom_stamp is not None and stamp <= self.odom_stamp
                        else "non_finite_velocity"
                    )
                )
                self._reset_stop_hold(reason, now)
                return
            if (
                self.odom_time is None
                or now - self.odom_time > self.config["observation_max_age_s"]
            ):
                self._reset_stop_hold("receipt_gap", now)
            self.odom_time, self.odom_stamp = now, stamp
            self.last_velocity = {"linear_mps": linear, "angular_rad_s": angular, "stamp": stamp}
            if (
                linear <= self.config["stop_speed_mps"]
                and angular <= self.config["stop_angular_rad_s"]
            ):
                self.still_since = now if self.still_since is None else self.still_since
            else:
                self._reset_stop_hold("velocity_above_limit", now)

    def start(self, goal_id, goal):
        from nav2_msgs.action import NavigateToPose
        from unique_identifier_msgs.msg import UUID as RosUUID

        with self.lock:
            self.handle, self.goal, self.goal_id = None, goal, goal_id
            self.state, self.detail = "ACCEPTED", "Awaiting server acceptance"
            self.want_cancel, self.cancel_sent = False, False
            self.result_status, self.result_time = None, None
            self.result_error = None
            self.distance, self.still_since = None, None
            self.last_verification_signature = None
            self.last_shadow_verification_signature = None
            if self.node.get_clock().now().nanoseconds <= 0 or not self.client.server_is_ready():
                self.state, self.detail = (
                    "REJECTED",
                    "Navigation clock/action discovery timeout; goal not sent",
                )
                return
            request = NavigateToPose.Goal()
            request.pose.header.frame_id = self.config["frame"]
            request.pose.header.stamp = self.node.get_clock().now().to_msg()
            request.pose.pose.position.x, request.pose.pose.position.y = (
                float(goal.x),
                float(goal.y),
            )
            request.pose.pose.orientation.z = math.sin(goal.yaw / 2)
            request.pose.pose.orientation.w = math.cos(goal.yaw / 2)
            # Durable intent precedes dispatch. A crash never triggers automatic replay.
            with self.guard_path.open("x") as stream:
                json.dump(
                    {
                        "goal_id": goal_id,
                        "domain_id": self.config["domain_id"],
                        "action": self.config["action"],
                        "run_id": self.log.run_id,
                    },
                    stream,
                )
                stream.flush()
                import os

                os.fsync(stream.fileno())
            future = self.client.send_goal_async(
                request,
                goal_uuid=RosUUID(uuid=list(UUID(goal_id).bytes)),
                feedback_callback=self._feedback,
            )
            future.add_done_callback(self._accepted)

    def _accepted(self, future):
        with self.lock:
            try:
                self.handle = future.result()
                if not self.handle.accepted:
                    self.state, self.detail = "REJECTED", "Nav2 rejected goal"
                    self.guard_path.unlink(missing_ok=True)
                    return
                self.state, self.detail = "RUNNING", "Nav2 accepted goal"
                self.log.event("ros_goal_accepted", goal_id=self.goal_id)
                self.handle.get_result_async().add_done_callback(self._result)
                if self.want_cancel:
                    self._send_cancel()
            except Exception as error:
                self.state, self.detail = "UNKNOWN", str(error)

    def _feedback(self, message):
        with self.lock:
            value = float(message.feedback.distance_remaining)
            if math.isfinite(value):
                self.distance = value
                self.log.event("ros_feedback", goal_id=self.goal_id, distance_remaining=value)

    def _result(self, future):
        with self.lock:
            try:
                response = future.result()
                self.result_status = response.status
                body = getattr(response, "result", None)
                self.result_error = {
                    "error_code": getattr(body, "error_code", None),
                    "error_msg": str(getattr(body, "error_msg", ""))[:500],
                }
                self.result_time = time.monotonic()
                self._reset_stop_hold("terminal_result", self.result_time)
                self.state = "VERIFYING"
                self.log.event(
                    "ros_result", goal_id=self.goal_id, status=response.status, **self.result_error
                )
            except Exception as error:
                self.state, self.detail = "UNKNOWN", str(error)

    def cancel(self):
        with self.lock:
            self.want_cancel = True
            if self.state not in TERMINAL:
                self.state = "CANCEL_REQUESTED"
                if self.handle is not None and self.handle.accepted:
                    self._send_cancel()

    def _send_cancel(self):
        if not self.cancel_sent:
            self.cancel_sent = True
            self.handle.cancel_goal_async().add_done_callback(self._cancel_response)

    def _cancel_response(self, future):
        with self.lock:
            try:
                response = future.result()
                self.log.event(
                    "ros_cancel_response",
                    goal_id=self.goal_id,
                    return_code=response.return_code,
                    goals_canceling=len(response.goals_canceling),
                )
            except Exception as error:
                self.state, self.detail = "UNKNOWN", str(error)

    def _pose_errors(self):
        from rclpy.time import Time

        transform = self.buffer.lookup_transform(
            self.config["frame"], self.config["base_frame"], Time()
        )
        stamp = transform.header.stamp.sec + transform.header.stamp.nanosec / 1e9
        age = self.node.get_clock().now().nanoseconds / 1e9 - stamp
        if (
            not -self.config.get("clock_skew_tolerance_s", 0.05)
            <= age
            <= self.config["observation_max_age_s"]
        ):
            return None
        pose = transform.transform
        q = pose.rotation
        yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
        yaw_error = abs(math.atan2(math.sin(yaw - self.goal.yaw), math.cos(yaw - self.goal.yaw)))
        distance = math.hypot(pose.translation.x - self.goal.x, pose.translation.y - self.goal.y)
        if not math.isfinite(distance + yaw_error):
            return None
        return {
            "distance_m": distance,
            "yaw_error_rad": yaw_error,
            "stamp": stamp,
            "age_s": age,
        }

    def _verification_thresholds(self):
        return VerificationThresholds(
            position_tolerance_m=self.config["position_tolerance_m"],
            yaw_tolerance_rad=self.config["yaw_tolerance_rad"],
            stop_speed_mps=self.config["stop_speed_mps"],
            stop_angular_rad_s=self.config["stop_angular_rad_s"],
            stop_hold_s=self.config["stop_hold_s"],
            observation_max_age_s=self.config["observation_max_age_s"],
        )

    def _task_evidence(self, now, errors):
        velocity = getattr(self, "last_velocity", {})
        return TaskEvidence(
            lifecycle_state=self.state,
            nav2_status=self.result_status,
            cancel_requested=getattr(self, "want_cancel", False),
            verification_expired=(
                self.result_time is not None
                and now - self.result_time > self.config["verification_timeout_s"]
            ),
            distance_m=errors.get("distance_m") if errors else None,
            yaw_error_rad=errors.get("yaw_error_rad") if errors else None,
            pose_age_s=errors.get("age_s") if errors else None,
            linear_mps=velocity.get("linear_mps"),
            angular_rad_s=velocity.get("angular_rad_s"),
            motion_age_s=None if self.odom_time is None else now - self.odom_time,
            stop_held_s=None if self.still_since is None else now - self.still_since,
        )

    def _record_verification(self, evidence, decision):
        signature = (
            evidence.lifecycle_state,
            evidence.nav2_status,
            decision.state,
            decision.arrival_verified,
            decision.stop_verified,
            decision.reasons,
        )
        if signature == getattr(self, "last_verification_signature", None):
            return
        self.last_verification_signature = signature
        self.log.event(
            "task_verification_observation",
            goal_id=self.goal_id,
            evidence=asdict(evidence),
            decision=decision.to_dict(),
        )

    def _record_shadow_verification(self, evidence, decision):
        signature = (
            evidence.lifecycle_state,
            evidence.nav2_status,
            decision.state,
            decision.arrival_verified,
            decision.reasons,
        )
        if signature == getattr(self, "last_shadow_verification_signature", None):
            return
        self.last_shadow_verification_signature = signature
        self.log.event(
            "task_verification_shadow_observation",
            goal_id=self.goal_id,
            role="fresh_instantaneous_no_hold",
            affects_execution=False,
            evidence=asdict(evidence),
            decision=decision.to_dict(),
        )

    def poll(self):
        with self.lock:
            now = time.monotonic()
            errors = None
            if (
                self.odom_time is not None
                and now - self.odom_time <= self.config["observation_max_age_s"]
            ):
                try:
                    errors = self._pose_errors()
                except Exception:
                    pass
            evidence = self._task_evidence(now, errors)
            decision = verify_task(
                evidence,
                self._verification_thresholds(),
                "execution_grounded",
            )
            shadow = verify_task(
                evidence,
                self._verification_thresholds(),
                "nav2_pose_motion_fresh",
            )
            became_terminal = False
            if self.result_status is not None and self.state not in TERMINAL:
                self.state = decision.state
                became_terminal = self.state in TERMINAL
                self.detail = (
                    "Nav2 terminal result and execution evidence verified"
                    if became_terminal
                    else "Terminal result lacks verified arrival/stop"
                )
            if self.result_status is not None or evidence.cancel_requested:
                self._record_verification(evidence, decision)
                self._record_shadow_verification(evidence, shadow)
            if became_terminal:
                if self.state == "SUCCEEDED" and errors is not None:
                    self.log.event("arrival_evidence", goal_id=self.goal_id, **errors)
                self.log.event(
                    "stop_evidence",
                    goal_id=self.goal_id,
                    velocity=getattr(self, "last_velocity", None),
                    held_s=evidence.stop_held_s,
                    receipt_age_s=evidence.motion_age_s,
                )
                self.guard_path.unlink(missing_ok=True)
            return Observation(
                self.state,
                self.detail,
                self.distance,
                decision.stop_verified,
                goal_distance_m=errors["distance_m"] if errors else None,
                yaw_remaining_rad=errors["yaw_error_rad"] if errors else None,
            )

    def diagnose(self, kind):
        """Read-only evidence, not a diagnosis of the obstacle's underlying cause."""
        from rclpy.time import Time

        if kind == "path":
            with self.lock:
                goal, goal_id = self.goal, self.goal_id
            # Never hold odometry's lock while waiting on ROS callbacks.
            return self.path_probe.query(goal, goal_id)
        with self.lock:
            if kind == "outcome":
                return {
                    "healthy": True if self.result_status in (4, 5, 6) else None,
                    "goal_id": self.goal_id,
                    "status": self.result_status,
                    **(self.result_error or {}),
                    "meaning": "reported Nav2 outcome, not obstacle ground truth",
                }
            now = time.monotonic()
            sim_now = self.node.get_clock().now().nanoseconds / 1e9
            max_age = self.config["observation_max_age_s"]
            skew = self.config.get("clock_skew_tolerance_s", 0.05)
            if kind == "transport":
                received = self.odom_time is not None and now - self.odom_time <= max_age
                return {
                    "healthy": bool(self.client.server_is_ready() and sim_now > 0 and received),
                    "action_ready": self.client.server_is_ready(),
                    "sim_time_s": sim_now,
                    "odom_receipt_age_s": None if self.odom_time is None else now - self.odom_time,
                }
            if kind == "localization":
                try:
                    transform = self.buffer.lookup_transform(
                        self.config["frame"], self.config["base_frame"], Time()
                    )
                    stamp = transform.header.stamp.sec + transform.header.stamp.nanosec / 1e9
                    t = transform.transform.translation
                    return {
                        "healthy": sim_now > 0 and -skew <= sim_now - stamp <= max_age,
                        "stamp": stamp,
                        "sim_time_s": sim_now,
                        "x": t.x,
                        "y": t.y,
                        "meaning": "TF available and fresh; localization accuracy unproven",
                    }
                except Exception as error:
                    return {"healthy": None, "error_type": type(error).__name__}
            if kind == "motion":
                stopped = (
                    self.still_since is not None
                    and self.odom_time is not None
                    and now - self.odom_time <= max_age
                    and now - self.still_since >= self.config["stop_hold_s"]
                )
                return {
                    "healthy": bool(stopped),
                    "held_s": None if self.still_since is None else now - self.still_since,
                    "required_hold_s": self.config["stop_hold_s"],
                    "receipt_age_s": None if self.odom_time is None else now - self.odom_time,
                    "last_reset_reason": getattr(self, "stop_reset_reason", None),
                    "last_reset_age_s": now - getattr(self, "stop_reset_time", now),
                    "velocity": getattr(self, "last_velocity", None),
                    "meaning": "fresh measured stop, not a hardware emergency stop",
                }
            raise ValueError("Unknown evidence kind")

    def close(self):
        self.path_probe.close()
        self.executor.shutdown(timeout_sec=2)
        self.thread.join(timeout=2)
        self.node.destroy_node()
        self.context.shutdown()
        self.guard.close()
