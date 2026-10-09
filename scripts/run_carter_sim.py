"""Bounded, owned Isaac Sim process. Run with Isaac's python.sh, not the uv interpreter."""

import argparse
import json
import os
import signal
import time
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--scene", default="/home/nvidia/Documents/IsaacData/JenAI.usd")
parser.add_argument("--domain", type=int, default=42)
parser.add_argument("--duration", type=float, default=600)
parser.add_argument("--report", required=True)
parser.add_argument("--pilot-scenario")
parser.add_argument("--pilot-command")
parser.add_argument("--vision-turn-scenario", choices=["obstacle", "clear"])
parser.add_argument("--record-video", action="store_true")
args = parser.parse_args()
if not 0 <= args.domain <= 232 or not 0 < args.duration <= 1800:
    parser.error("domain must be 0..232; duration must be 0..1800 seconds")
scene = Path(args.scene).resolve(strict=True)
report_path = Path(args.report)
report_path.parent.mkdir(parents=True, exist_ok=True)
os.environ["ROS_DOMAIN_ID"] = str(args.domain)
os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
os.environ["ROS_LOCALHOST_ONLY"] = "1"
report = {
    "scene": str(scene),
    "domain_id": args.domain,
    "phase": "starting",
    "original_saved": False,
    "pid": os.getpid(),
}


def save():
    temporary = report_path.with_suffix(report_path.suffix + ".tmp")
    temporary.write_text(json.dumps(report, indent=2) + "\n")
    temporary.replace(report_path)


save()
from isaacsim import SimulationApp  # noqa: E402

app = SimulationApp({"headless": True, "width": 640, "height": 480})
stop = False


def stop_requested(signum, frame):
    global stop
    stop = True


signal.signal(signal.SIGTERM, stop_requested)
signal.signal(signal.SIGINT, stop_requested)
try:
    import omni.timeline
    import omni.usd
    from isaacsim.core.utils.extensions import enable_extension
    from isaacsim.core.utils.stage import is_stage_loading

    if not enable_extension("isaacsim.ros2.bridge"):
        raise RuntimeError("ROS bridge could not be enabled")
    app.update()
    context = omni.usd.get_context()
    if not context.open_stage(str(scene)):
        raise RuntimeError("Unable to open scene")
    deadline = time.monotonic() + 180
    for _ in range(10):
        app.update()
    while is_stage_loading():
        if stop or time.monotonic() > deadline:
            raise TimeoutError("Scene load timeout/interruption")
        app.update()
    stage = context.get_stage()
    if Path(stage.GetRootLayer().realPath) != scene:
        raise RuntimeError("Wrong scene loaded")
    stage.SetEditTarget(stage.GetSessionLayer())
    contexts = []
    for prim in stage.Traverse():
        if str(prim.GetAttribute("node:type").Get()) == "isaacsim.ros2.bridge.ROS2Context":
            prim.GetAttribute("inputs:useDomainIDEnvVar").Set(True)
            prim.GetAttribute("inputs:domain_id").Set(args.domain)
            contexts.append(str(prim.GetPath()))
    vision_fixture = None
    if args.vision_turn_scenario:
        if args.pilot_scenario:
            raise ValueError("Cannot combine two physical fixtures")
        from vision_turn_scene import VisionTurnScene

        vision_fixture = VisionTurnScene(
            stage, args.vision_turn_scenario, report_path.parent, record_video=args.record_video
        )
        report["vision_fixture"] = {"scenario": args.vision_turn_scenario, "topic": vision_fixture.topic}
    fixture = None
    if args.pilot_scenario:
        from pilot_scene import PhysicsClock, PilotScene

        fixture = PilotScene(
            stage,
            args.pilot_scenario,
            args.pilot_command,
            report_path.parent / "scene-events.jsonl",
        )
    report.update(phase="playing", contexts=contexts, started_at_unix=time.time())
    save()
    timeline = omni.timeline.get_timeline_interface()
    if fixture:
        import omni.physx

        physics_clock = PhysicsClock()
        physics_subscription = omni.physx.get_physx_interface().subscribe_physics_step_events(
            physics_clock.step
        )
        fixture.event(
            "clock_source",
            source="accumulated_physics_step_dt",
            authored_end_time_s=stage.GetEndTimeCode() / stage.GetTimeCodesPerSecond(),
        )
    timeline.play()
    end = time.monotonic() + args.duration
    while app.is_running() and not stop and time.monotonic() < end:
        app.update()
        if vision_fixture:
            vision_fixture.update()
        if fixture:
            fixture.update(physics_clock.elapsed)
            fixture.record_physics_pose(physics_clock.elapsed)
    timeline.stop()
    if fixture:
        physics_subscription = None
    report.update(phase="stopped", stopped_at_unix=time.time())
except Exception as error:
    report.update(phase="failed", error_type=type(error).__name__, error=str(error))
    raise
finally:
    save()
    app.close()
