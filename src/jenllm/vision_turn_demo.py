"""Owned, single-episode Carter visual-turn experiment; never connects to a real robot."""

import argparse
import fcntl
import html
import json
import math
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

from .config import model_config
from .model import OllamaModel
from .motion import StopEvidence
from .recording import RunLog
from .ros_topics import discover
from .vision import capture_ros_frame
from .vision_turn import TurnFeedback, propose

ROOT = Path(__file__).resolve().parents[2]
DOMAIN = 214
TOPIC = "/jenllm_vision_turn/rgb"


class TurnSession:
    def __init__(self, log):
        import rclpy
        from geometry_msgs.msg import Twist
        from nav_msgs.msg import Odometry
        from rclpy.context import Context
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import qos_profile_sensor_data

        self.rclpy, self.Twist, self.log = rclpy, Twist, log
        self.context = Context()
        rclpy.init(context=self.context, domain_id=DOMAIN)
        self.node = rclpy.create_node(
            "jenllm_vision_turn",
            context=self.context,
            enable_rosout=False,
            start_parameter_services=False,
        )
        self.executor = SingleThreadedExecutor(context=self.context)
        self.executor.add_node(self.node)
        self.publisher = self.node.create_publisher(Twist, "/cmd_vel", 10)
        self.latest, self.error = None, None
        self.samples, self.commands = [], []
        self.angular = 0.0
        self.armed = False
        self.ending = threading.Event()

        def receive(message):
            p, q = message.pose.pose.position, message.pose.pose.orientation
            v, w = message.twist.twist.linear, message.twist.twist.angular
            values = (p.x, p.y, q.x, q.y, q.z, q.w, v.x, v.y, w.z)
            if not all(math.isfinite(x) for x in values):
                self.latest = None
                return
            yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
            sample = {
                "received_at": time.monotonic(),
                "stamp_ns": message.header.stamp.sec * 10**9 + message.header.stamp.nanosec,
                "x": p.x,
                "y": p.y,
                "yaw": yaw,
                "speed_mps": math.hypot(v.x, v.y),
                "angular_rps": abs(w.z),
            }
            self.samples.append(sample)
            self.latest = sample

        self.node.create_subscription(Odometry, "/chassis/odom", receive, qos_profile_sensor_data)
        self.thread = threading.Thread(target=self._spin, daemon=True)
        self.thread.start()

    def _spin(self):
        try:
            while not self.ending.is_set():
                self.executor.spin_once(timeout_sec=0.03)
                if self.armed:
                    if self.node.count_publishers("/cmd_vel") != 1:
                        self.angular = 0.0
                        self.error = "Control ownership lost"
                    sample = self.latest
                    if self.angular != 0 and (
                        sample is None or time.monotonic() - sample["received_at"] >= 0.5
                    ):
                        self.angular = 0.0
                        self.error = "Odometry became stale"
                    message = self.Twist()
                    message.angular.z = self.angular
                    self.publisher.publish(message)
                    self.commands.append(
                        {"t": time.monotonic(), "linear_x": 0.0, "angular_z": message.angular.z}
                    )
        except Exception as error:
            self.error = type(error).__name__

    def stopped(self, seconds=20.0):
        start = time.monotonic()
        evidence = StopEvidence(start)
        while time.monotonic() - start < seconds:
            if self.error:
                raise RuntimeError(self.error)
            sample = self.latest
            if evidence.update(sample, time.monotonic()):
                return dict(sample)
            time.sleep(0.03)
        raise TimeoutError("Fresh sustained stationary evidence unavailable")

    def acquire(self):
        initial = self.stopped()
        if (
            self.node.count_publishers("/cmd_vel") != 1
            or self.node.count_subscribers("/cmd_vel") == 0
        ):
            raise RuntimeError("Exclusive simulated chassis control unavailable")
        self.armed = True
        self.log.event("control_acquired", domain_id=DOMAIN, initial=initial)
        return initial

    def execute(self, decision, initial):
        # All accepted decisions execute once; no repeated obstacle trigger.
        current = self.stopped()
        if (
            math.hypot(current["x"] - initial["x"], current["y"] - initial["y"]) > 0.03
            or abs(
                math.atan2(
                    math.sin(current["yaw"] - initial["yaw"]),
                    math.cos(current["yaw"] - initial["yaw"]),
                )
            )
            > 0.03
        ):
            raise RuntimeError("Vehicle moved during visual inference")
        if decision["action"] == "hold":
            return {
                "state": "SUCCEEDED",
                "motion_started": False,
                "turn_verified": False,
                "stop_verified": True,
                "rotation_deg": 0.0,
            }
        feedback = TurnFeedback(current)
        self.log.event("turn_started", decision=decision, initial=current)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.error:
                raise RuntimeError(self.error)
            sample = self.latest
            if sample is None or time.monotonic() - sample["received_at"] >= 0.5:
                raise RuntimeError("Fresh odometry unavailable")
            feedback.update(sample)
            self.angular = feedback.velocity()
            if self.angular == 0 and feedback.stop is None:
                feedback.begin_stop(time.monotonic())
                self.log.event("turn_stop_requested", rotation_rad=feedback.rotation_rad)
            if feedback.verified(sample, time.monotonic()):
                result = {
                    "state": "SUCCEEDED",
                    "motion_started": True,
                    "turn_verified": True,
                    "stop_verified": True,
                    "rotation_deg": math.degrees(feedback.rotation_rad),
                    "final_pose": sample,
                }
                self.log.event("turn_verified", **result)
                return result
            time.sleep(0.03)
        raise TimeoutError("Turn or stop verification timed out")

    def close(self):
        self.angular = 0.0
        # Keep the publisher alive long enough to deliver stop, including failures.
        if self.armed:
            try:
                self.stopped(seconds=5.0)
            except (RuntimeError, TimeoutError):
                self.log.event("cleanup_stop_unverified")
        self.ending.set()
        self.thread.join(timeout=2)
        self.executor.shutdown()
        self.node.destroy_node()
        self.rclpy.shutdown(context=self.context)
        self.log.write("motion-trace.json", {"odom": self.samples, "commands": self.commands})


def physics_summary(path):
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    poses = [row["transform"] for row in rows if row["kind"] == "physics_pose"]
    if len(poses) < 2:
        return {"available": False}

    def yaw(pose):
        x, y, z, w = pose[3:]
        return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))

    delta = yaw(poses[-1]) - yaw(poses[0])
    return {
        "available": True,
        "samples": len(poses),
        "rotation_deg": math.degrees(math.atan2(math.sin(delta), math.cos(delta))),
        "translation_m": math.hypot(poses[-1][0] - poses[0][0], poses[-1][1] - poses[0][1]),
        "source": "PhysX world-frame rigid-body poses",
    }


def report(log, result):
    # A standalone local review page, with the exact captured images and JSON.
    decision_path = log.path / "decision.json"
    decision = decision_path.read_text() if decision_path.exists() else "尚無有效決策"
    payload = html.escape(json.dumps(result, ensure_ascii=False, indent=2))
    (log.path / "report.html").write_text(
        '<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>視覺觸發轉向 Demo</title>'
        "<style>body{font-family:system-ui;max-width:1100px;margin:40px auto;padding:20px;background:#f4f6f8;color:#17212b}"
        "section{background:white;padding:24px;border-radius:16px;margin:20px 0}img{width:48%;border-radius:12px}pre{white-space:pre-wrap}</style>"
        "<h1>看到障礙物 → 決策 JSON → 右轉</h1><section><h2>動作前／動作後</h2>"
        '<img src="observation.png" alt="辨識輸入影像"><img src="after.png" alt="動作後影像"></section>'
        '<section><h2>近處行駛區域（與完整圖一同送入模型）</h2><img src="decision-input.png" alt="模型裁切輸入"></section>'
        f"<section><h2>決策</h2><pre>{html.escape(decision)}</pre></section>"
        f"<section><h2>回授結果</h2><pre>{payload}</pre></section></html>"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=["obstacle", "clear"], default="obstacle")
    parser.add_argument("--output", type=Path, default=ROOT / "runs/vision-turn")
    parser.add_argument("--model-config", default="configs/model.toml")
    parser.add_argument("--enable-sim-motion", action="store_true")
    parser.add_argument("--record-video", action="store_true")
    args = parser.parse_args(argv)
    if not args.enable_sim_motion:
        parser.error("Owned Isaac episode requires --enable-sim-motion")
    log = RunLog(
        args.output,
        {
            "mode": "vision_triggered_turn",
            "domain_id": DOMAIN,
            "scenario": args.scenario,
            "real_motion_enabled": False,
        },
    )
    print(f"Demo records: {log.path}", flush=True)
    sim, session, model = None, None, None
    result = {"state": "UNKNOWN", "stop_verified": False, "verification_level": "not_executed"}
    (ROOT / "runs").mkdir(exist_ok=True)
    lock = (ROOT / "runs/autoctrl-sim.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        graph = discover(DOMAIN, duration_s=2.5)
        log.write("preflight.json", graph)
        if graph["topics"]:
            raise RuntimeError("Dedicated simulation domain is occupied")
        config, digest = model_config(args.model_config)
        model = OllamaModel(config, log)
        log.write("model.json", {**model.metadata(), "config_sha256": digest})
        model.require_capability("vision")
        with (log.path / "simulator.log").open("w") as stream:
            sim = subprocess.Popen(
                [
                    "/home/nvidia/IsaacSim/_build/linux-aarch64/release/python.sh",
                    str(ROOT / "scripts/run_carter_sim.py"),
                    "--domain",
                    str(DOMAIN),
                    "--duration",
                    "300",
                    "--report",
                    str(log.path / "simulator.json"),
                    "--vision-turn-scenario",
                    args.scenario,
                    *(["--record-video"] if args.record_video else []),
                ],
                stdout=stream,
                stderr=subprocess.STDOUT,
                cwd=ROOT,
                start_new_session=True,
            )
            until = time.monotonic() + 180
            while time.monotonic() < until and sim.poll() is None:
                path = log.path / "simulator.json"
                if path.exists() and json.loads(path.read_text()).get("phase") == "playing":
                    break
                time.sleep(0.2)
            else:
                raise TimeoutError("Isaac startup failed; inspect simulator.log")
            session = TurnSession(log)
            initial = session.acquire()
            frame = capture_ros_frame(TOPIC, domain_id=DOMAIN, use_sim_time=True, timeout_s=30)
            decision = propose(model, frame, log)
            # This owned fixture is static; still require a stationary chassis and bound inference age.
            if time.monotonic() - frame.received_at > 60:
                raise RuntimeError("Decision exceeded static-demo observation lifetime")
            result = session.execute(decision, initial)
            after = capture_ros_frame(TOPIC, domain_id=DOMAIN, use_sim_time=True, timeout_s=10)
            (log.path / "after.png").write_bytes(after.png)
            result.update(
                verification_level="isaac_camera_vlm_ros_odometry",
                decision_matches_fixture=decision["obstacle_ahead"]
                is (args.scenario == "obstacle"),
                episode_scope="static owned Carter fixture; no Nav2 or real robot",
            )
    except Exception as error:
        result.update(state="UNKNOWN", error_type=type(error).__name__, detail=str(error))
        log.event("demo_failed", **result)
    finally:
        if session:
            session.close()
        if model:
            model.close()
        if sim and sim.poll() is None:
            os.killpg(sim.pid, signal.SIGINT)
            try:
                sim.wait(timeout=45)
            except subprocess.TimeoutExpired:
                os.killpg(sim.pid, signal.SIGKILL)
                sim.wait(timeout=10)
                result.update(
                    state="UNKNOWN", detail="Simulator cleanup required forced termination"
                )
        lock.close()
        if sim:
            result["simulator_exit_code"] = sim.returncode
        result["physics_crosscheck"] = physics_summary(log.path / "scene-events.jsonl")
        result["demo_success"] = (
            result["state"] == "SUCCEEDED"
            and result.get("decision_matches_fixture") is True
            and result.get("simulator_exit_code") == 0
        )
        log.write("result.json", result)
        report(log, result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result["demo_success"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
