"""Owned camera-only Isaac fixture; no vehicle, saved scene or motion commands."""

import argparse
import json
import os
import signal
import time
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--output", required=True)
parser.add_argument("--domain", type=int, default=202)
parser.add_argument("--duration", type=float, default=45)
args = parser.parse_args()
if not 0 <= args.domain <= 232 or not 0 < args.duration <= 120:
    parser.error("Invalid domain or bounded duration")
output = Path(args.output)
output.mkdir(parents=True, exist_ok=True)
os.environ["ROS_DOMAIN_ID"] = str(args.domain)
os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
os.environ["ROS_LOCALHOST_ONLY"] = "1"
report = {"phase": "starting", "domain_id": args.domain, "pid": os.getpid(),
          "fixture": "camera_only_red_blue_cubes", "topic": "/jenllm_test/rgb",
          "motion_published": False}


def save():
    (output / "sim-report.json").write_text(json.dumps(report, indent=2) + "\n")


save()
from isaacsim import SimulationApp  # noqa: E402

app = SimulationApp({"headless": True, "width": 640, "height": 480})
stop = False


def interrupt(signum, frame):
    global stop
    stop = True


signal.signal(signal.SIGTERM, interrupt)
signal.signal(signal.SIGINT, interrupt)
try:
    import isaacsim.core.utils.numpy.rotations as rotations
    import numpy as np
    import omni.graph.core as og
    from isaacsim.core.api import World
    from isaacsim.core.api.objects import VisualCuboid
    from isaacsim.core.utils.extensions import enable_extension
    from isaacsim.sensors.camera import Camera
    from PIL import Image
    from pxr import UsdLux

    if not enable_extension("isaacsim.ros2.bridge"):
        raise RuntimeError("ROS bridge unavailable")
    app.update()
    world = World(stage_units_in_meters=1)
    world.scene.add_default_ground_plane()
    for name, x, color in [("red", -.7, [1., 0., 0.]), ("blue", .7, [0., 0., 1.])]:
        world.scene.add(VisualCuboid(prim_path=f"/World/{name}", name=name,
                                    position=np.array([x, 0., .35]), size=.7,
                                    color=np.array(color)))
    light = UsdLux.DomeLight.Define(world.stage, "/World/Light")
    light.CreateIntensityAttr(1000)
    camera = Camera(prim_path="/World/Camera", position=np.array([0., 0., 4.]),
                    frequency=20, resolution=(640, 480),
                    orientation=rotations.euler_angles_to_quats(np.array([0, 90, 0]), degrees=True))
    world.reset()
    camera.initialize()
    keys = og.Controller.Keys
    og.Controller.edit({"graph_path": "/CameraGraph", "evaluator_name": "execution"}, {
        keys.CREATE_NODES: [("Tick", "omni.graph.action.OnPlaybackTick"),
                            ("Context", "isaacsim.ros2.bridge.ROS2Context"),
                            ("Time", "isaacsim.core.nodes.IsaacReadSimulationTime"),
                            ("Clock", "isaacsim.ros2.bridge.ROS2PublishClock"),
                            ("RGB", "isaacsim.ros2.bridge.ROS2CameraHelper")],
        keys.SET_VALUES: [("Context.inputs:useDomainIDEnvVar", True),
                          ("RGB.inputs:renderProductPath", camera.get_render_product_path()),
                          ("RGB.inputs:topicName", "/jenllm_test/rgb"),
                          ("RGB.inputs:frameId", "test_camera_optical"),
                          ("RGB.inputs:type", "rgb")],
        keys.CONNECT: [("Tick.outputs:tick", "RGB.inputs:execIn"),
                       ("Tick.outputs:tick", "Clock.inputs:execIn"),
                       ("Time.outputs:simulationTime", "Clock.inputs:timeStamp"),
                       ("Context.outputs:context", "Clock.inputs:context"),
                       ("Context.outputs:context", "RGB.inputs:context")],
    })
    report.update(phase="playing", started_at_unix=time.time())
    save()
    deadline = time.monotonic() + args.duration
    saved = False
    while app.is_running() and not stop and time.monotonic() < deadline:
        world.step(render=True)
        rgba = camera.get_rgba()
        if not saved and rgba.size:
            Image.fromarray(rgba[:, :, :3]).save(output / "camera.png")
            saved = True
    report.update(phase="finished", frame_saved=saved)
except Exception as error:
    report.update(phase="error", error_type=type(error).__name__, detail=str(error))
    raise
finally:
    save()
    app.close()
