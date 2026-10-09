"""Bounded AutoCtrl execution. Both simulators cross the same execution interface."""

import argparse
import fcntl
import hashlib
import json
import math
import os
import signal
import subprocess
import time
from pathlib import Path

from .autoctrl_core.domain import LinearDirection, MotionIntent, MotionKind, TurnDirection
from .autoctrl_core.motion import MotionConfig, MotionController, Pose2D

ROOT = Path(__file__).resolve().parents[2]
SIM_DOMAIN = 213


def validate_motion(direction, duration_s, speed_mps):
    if direction not in {"forward", "backward", "left", "right"}:
        raise ValueError("請選擇前進、後退、左彎或右彎")
    for value, low, high, label in [(duration_s, .2, 3., "時間"),
                                     (speed_mps, .04, .15, "速度")]:
        if type(value) not in {int, float} or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{label}超出有限動作範圍")
    return {"direction": direction, "duration_s": float(duration_s), "speed_mps": float(speed_mps)}


def controller_for(request, clock):
    request = validate_motion(**request)
    speed = request["speed_mps"]
    direction = request["direction"]
    intent = MotionIntent(
        kind=MotionKind.MOVE_LINEAR if direction in {"forward", "backward"} else MotionKind.ROTATE,
        linear_direction=LinearDirection(direction) if direction in {"forward", "backward"} else None,
        turn_direction=TurnDirection(direction) if direction in {"left", "right"} else None,
        duration_s=request["duration_s"], speed_mps=speed, angular_speed_rps=speed,
        source="jenllm_structured_motion",
    )
    return MotionController(MotionConfig(turn_linear_speed_mps=speed), clock=clock), intent


def save(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def kinematic(request, output):
    """Synthetic plant: explicitly not ROS or Isaac evidence."""
    controller, intent = controller_for(request, time.monotonic)
    pose = Pose2D(0., 0., 0.)
    controller.start(intent, pose)
    trace = []
    deadline = time.monotonic() + 6
    canceled = False
    while time.monotonic() < deadline:
        canceled = (output / "cancel.json").exists()
        if canceled:
            controller.stop()
        velocity = controller.tick(pose)
        trace.append({"t": time.monotonic(), "x": pose.x, "y": pose.y, "yaw": pose.yaw,
                      "linear_x": velocity.linear_x, "angular_z": velocity.angular_z})
        if controller.active_intent is None:
            break
        dt = .02
        pose = Pose2D(pose.x + velocity.linear_x * math.cos(pose.yaw) * dt,
                      pose.y + velocity.linear_x * math.sin(pose.yaw) * dt,
                      pose.yaw + velocity.angular_z * dt)
        time.sleep(dt)
    (output / "trace.json").write_text(json.dumps(trace, indent=2))
    return {"state": "CANCELED" if canceled else "SUCCEEDED", "stop_verified": True,
            "verification_level": "kinematic_simulation", "physical_stop_verified": False,
            "detail": "合成運動模型已停止；不是 Isaac Sim 或實車驗證。", "final_pose": pose.__dict__
            if hasattr(pose, "__dict__") else {"x": pose.x, "y": pose.y, "yaw": pose.yaw}}


class StopEvidence:
    """Require fresh post-stop odometry with advancing stamps for a sustained hold."""

    def __init__(self, started_at):
        self.started_at = started_at
        self.hold_start = None
        self.last_stamp = None
        self.count = 0

    def update(self, sample, now):
        if (sample is None or now - sample["received_at"] >= .5
                or sample["received_at"] < self.started_at or sample["speed_mps"] > .02
                or sample["angular_rps"] > .03):
            self.hold_start, self.last_stamp, self.count = None, None, 0
            return False
        stamp = sample["stamp_ns"]
        if self.last_stamp is not None and stamp <= self.last_stamp:
            if stamp < self.last_stamp:
                self.hold_start, self.last_stamp, self.count = None, None, 0
            return False
        self.last_stamp = stamp
        self.hold_start = sample["received_at"] if self.hold_start is None else self.hold_start
        self.count += 1
        return self.count >= 3 and sample["received_at"] - self.hold_start >= .5


def ros_execute(request, output, canceled):
    import rclpy
    from geometry_msgs.msg import Twist
    from nav_msgs.msg import Odometry
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.qos import qos_profile_sensor_data

    context = Context()
    rclpy.init(context=context, domain_id=SIM_DOMAIN)
    node = rclpy.create_node("jenllm_autoctrl_motion", context=context,
                             enable_rosout=False, start_parameter_services=False)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    publisher = node.create_publisher(Twist, "/cmd_vel", 10)
    samples = []
    latest = None
    controller, intent = controller_for(request, time.monotonic)

    def receive(message):
        nonlocal latest
        p, q = message.pose.pose.position, message.pose.pose.orientation
        yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
        v, w = message.twist.twist.linear, message.twist.twist.angular
        values = (p.x, p.y, yaw, v.x, v.y, w.z)
        if not all(math.isfinite(x) for x in values):
            latest = None
            return
        latest = {"received_at": time.monotonic(), "x": p.x, "y": p.y, "yaw": yaw,
                  "speed_mps": math.hypot(v.x, v.y), "angular_rps": abs(w.z),
                  "stamp_ns": message.header.stamp.sec * 10**9 + message.header.stamp.nanosec}
        samples.append(dict(latest))

    subscription = node.create_subscription(Odometry, "/chassis/odom", receive,
                                             qos_profile_sensor_data)
    outcome, reason, stop_verified = "FAILED", "啟動逾時", False
    commands = []
    control_acquired = False

    def publish(v=0., w=0.):
        if not control_acquired:
            return
        message = Twist()
        message.linear.x, message.angular.z = float(v), float(w)
        publisher.publish(message)
        commands.append({"t": time.monotonic(), "linear_x": v, "angular_z": w})

    def fresh():
        return latest is not None and time.monotonic() - latest["received_at"] < .5

    def exclusive():
        return node.count_publishers("/cmd_vel") == 1

    try:
        ready_until = time.monotonic() + 20
        while time.monotonic() < ready_until and not canceled():
            executor.spin_once(timeout_sec=.05)
            if fresh() and node.count_subscribers("/cmd_vel") > 0:
                break
        if canceled():
            outcome, reason = "CANCELED", "動作開始前取消"
        elif not fresh() or node.count_subscribers("/cmd_vel") == 0:
            reason = "缺少新鮮 odom 或底盤訂閱者"
        elif not exclusive():
            reason = "發現其他速度發布者，拒絕致動"
        elif latest["speed_mps"] > .02 or latest["angular_rps"] > .03:
            reason = "起始底盤尚未停止，拒絕致動"
        else:
            control_acquired = True
            controller.start(intent, Pose2D(latest["x"], latest["y"], latest["yaw"]))
            save(output / "state.json", {"state": "RUNNING", "stop_verified": None})
            deadline = time.monotonic() + request["duration_s"] + 2
            outcome, reason = "SUCCEEDED", "有限時間動作完成"
            while controller.active_intent is not None:
                executor.spin_once(timeout_sec=.02)
                if canceled():
                    outcome, reason = "CANCELED", "使用者取消"
                    controller.stop()
                elif not fresh() or not exclusive() or time.monotonic() > deadline:
                    outcome, reason = "FAILED", "回授逾時、控制衝突或期限超過"
                    controller.stop()
                velocity = controller.tick(Pose2D(latest["x"], latest["y"], latest["yaw"]) if fresh() else None)
                publish(velocity.linear_x, velocity.angular_z)
        controller.stop()
        save(output / "state.json", {"state": "VERIFYING", "stop_verified": None})
        verify_start = time.monotonic()
        evidence = StopEvidence(verify_start)
        while time.monotonic() - verify_start < 5:
            publish()
            executor.spin_once(timeout_sec=.05)
            if evidence.update(latest, time.monotonic()):
                stop_verified = True
                break
        return {"state": outcome if stop_verified else "UNKNOWN", "stop_verified": stop_verified,
                "verification_level": "ros_odometry", "detail": reason,
                "domain_id": SIM_DOMAIN, "final_pose": latest, "odom_samples": len(samples)}
    finally:
        controller.stop()
        for _ in range(3):
            publish()
        (output / "trace.json").write_text(json.dumps({"odom": samples, "commands": commands}, indent=2))
        node.destroy_subscription(subscription)
        executor.shutdown()
        node.destroy_node()
        rclpy.shutdown(context=context)


def isaac(request, output):
    # Serialize all JenLLM motion previews, including separate workbench instances.
    lock_path = ROOT / "runs/autoctrl-sim.lock"
    lock_path.parent.mkdir(exist_ok=True)
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("已有 AutoCtrl 模擬執行器，拒絕重複啟動") from error
        return _isaac(request, output)


def _isaac(request, output):
    from .ros_topics import discover

    graph = discover(SIM_DOMAIN, duration_s=2.5)
    save(output / "preflight.json", graph)
    if graph["topics"]:
        raise RuntimeError("模擬 Domain 213 已使用，拒絕啟動第二個控制端")
    unresolved = Path.home() / ".local/state/jenllm/nav2-unresolved.json"
    if unresolved.exists():
        raise RuntimeError("仍有未確認的 Nav2 任務，請先處理紀錄")
    stopped = False

    def interrupt(*_):
        nonlocal stopped
        stopped = True

    prior = {sig: signal.signal(sig, interrupt) for sig in (signal.SIGINT, signal.SIGTERM)}
    sim = None
    result = None
    try:
        with (output / "simulator.log").open("w") as log:
            sim = subprocess.Popen([
                "/home/nvidia/IsaacSim/_build/linux-aarch64/release/python.sh",
                str(ROOT / "scripts/run_carter_sim.py"), "--domain", str(SIM_DOMAIN),
                "--duration", "300", "--report", str(output / "simulator.json")],
                cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            until = time.monotonic() + 180
            while time.monotonic() < until and sim.poll() is None:
                if stopped or (output / "cancel.json").exists():
                    result = {"state": "CANCELED", "stop_verified": None,
                              "detail": "取消模擬啟動；尚未發布動作指令"}
                    break
                report = output / "simulator.json"
                if report.exists() and json.loads(report.read_text()).get("phase") == "playing":
                    result = ros_execute(request, output, lambda: stopped or (output / "cancel.json").exists())
                    result["verification_level"] = "isaac_ros_odometry"
                    break
                time.sleep(.2)
            if result is None:
                raise RuntimeError("Isaac Sim 啟動失敗或逾時；請查 simulator.log")
    finally:
        if sim and sim.poll() is None:
            os.killpg(sim.pid, signal.SIGINT)
            try:
                sim.wait(timeout=45)
            except subprocess.TimeoutExpired:
                os.killpg(sim.pid, signal.SIGKILL)
                sim.wait(timeout=10)
                if result:
                    result.update(state="UNKNOWN", stop_verified=False,
                                  detail="模擬清理逾時；保留未確認狀態")
        if result:
            result["simulator_exit_code"] = sim.returncode
        for sig, callback in prior.items():
            signal.signal(sig, callback)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="有限 AutoCtrl 模擬動作，沒有實車入口")
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--backend", choices=["kinematic", "isaac"], required=True)
    parser.add_argument("--enable-sim-motion", action="store_true")
    args = parser.parse_args(argv)
    if args.backend == "isaac" and not args.enable_sim_motion:
        parser.error("Isaac 模擬動作需要 --enable-sim-motion")
    args.output.mkdir(parents=True, exist_ok=True)
    save(args.output / "metadata.json", {
        "backend": args.backend, "recorded_at": time.time(),
        "request_sha256": hashlib.sha256(args.request.read_bytes()).hexdigest(),
        "source_sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in [Path(__file__), ROOT / "src/jenllm/autoctrl_core/motion.py",
                                    ROOT / "src/jenllm/autoctrl_core/domain.py",
                                    ROOT / "scripts/run_carter_sim.py"]},
        "origin": json.loads((ROOT / "src/jenllm/autoctrl_core/ORIGIN.json").read_text()),
        "scene": "/home/nvidia/Documents/IsaacData/JenAI.usd" if args.backend == "isaac" else None,
        "real_motion_enabled": False,
    })
    save(args.output / "state.json", {"state": "PREPARING", "stop_verified": None})
    try:
        request = validate_motion(**json.loads(args.request.read_text()))
        result = isaac(request, args.output) if args.backend == "isaac" else kinematic(request, args.output)
    except Exception as error:
        result = {"state": "UNKNOWN", "stop_verified": False, "error_type": type(error).__name__,
                  "detail": str(error)}
    save(args.output / "state.json", result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result["state"] in {"SUCCEEDED", "CANCELED"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
