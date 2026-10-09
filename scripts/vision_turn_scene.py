"""Session-only camera and static obstacle for the owned Carter turn demo."""

import json
import math
import time
from pathlib import Path


class VisionTurnScene:
    topic = "/jenllm_vision_turn/rgb"

    def __init__(self, stage, scenario, output, record_video=False):
        import numpy as np
        import omni.graph.core as og
        from isaacsim.sensors.camera import Camera
        from pxr import Gf, UsdGeom, UsdPhysics

        self.output = Path(output)
        self.stage = stage
        self.truth = None
        self.view = None
        self.last_truth = 0.0
        self.attempts = 0
        self.observer = None
        self.frame_number = 0
        self.last_video = 0.0
        robot = stage.GetPrimAtPath("/World/Nova_Carter_ROS")
        if not robot.IsValid():
            raise ValueError("Expected the Carter robot")
        transform = UsdGeom.Xformable(robot)
        original = transform.ComputeLocalToWorldTransform(0)
        matrix = Gf.Matrix4d(1)
        matrix.SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, 1), 180))
        matrix.SetTranslateOnly(Gf.Vec3d(-2.0, -1.0, original.ExtractTranslation()[2]))
        transform.MakeMatrixXform().Set(matrix)
        if scenario == "obstacle":
            cube = UsdGeom.Cube.Define(stage, "/World/VisionTurnObstacle")
            cube.CreateSizeAttr(1.0)
            cube.AddTranslateOp().Set(Gf.Vec3d(-3.6, -1.0, 0.5))
            cube.AddScaleOp().Set(Gf.Vec3d(0.8, 0.8, 1.0))
            cube.CreateDisplayColorAttr([Gf.Vec3f(0.85, 0.08, 0.04)])
            UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
        self.camera = Camera(
            prim_path="/World/Nova_Carter_ROS/chassis_link/VisionTurnCamera",
            frequency=15,
            resolution=(640, 480),
        )
        self.camera.set_local_pose(
            translation=np.array([0.45, 0.0, 0.75]),
            orientation=np.array([1.0, 0.0, 0.0, 0.0]),
            camera_axes="world",
        )
        self.camera.initialize()
        self.camera.prim.GetAttribute("focalLength").Set(12.0)
        self.camera.set_clipping_range(0.05, 100.0)
        if record_video:
            from isaacsim.core.utils.rotations import rot_matrix_to_quat

            position = np.array([-0.2, -4.0, 3.2])
            forward = np.array([-2.7, -1.0, 0.4]) - position
            forward /= np.linalg.norm(forward)
            left = np.cross(np.array([0.0, 0.0, 1.0]), forward)
            left /= np.linalg.norm(left)
            up = np.cross(forward, left)
            self.observer = Camera(
                prim_path="/World/VisionTurnObserver", frequency=5, resolution=(320, 240)
            )
            self.observer.set_world_pose(
                position=position,
                orientation=rot_matrix_to_quat(np.column_stack([forward, left, up])),
                camera_axes="world",
            )
            self.observer.initialize()
            self.observer.prim.GetAttribute("focalLength").Set(18.0)
            self.observer.set_clipping_range(0.05, 100.0)
            (self.output / "video-frames").mkdir()
        keys = og.Controller.Keys
        og.Controller.edit(
            {"graph_path": "/VisionTurnCameraGraph", "evaluator_name": "execution"},
            {
                keys.CREATE_NODES: [
                    ("Tick", "omni.graph.action.OnPlaybackTick"),
                    ("Context", "isaacsim.ros2.bridge.ROS2Context"),
                    ("RGB", "isaacsim.ros2.bridge.ROS2CameraHelper"),
                ],
                keys.SET_VALUES: [
                    ("Context.inputs:useDomainIDEnvVar", True),
                    ("RGB.inputs:renderProductPath", self.camera.get_render_product_path()),
                    ("RGB.inputs:topicName", self.topic),
                    ("RGB.inputs:frameId", "vision_turn_camera"),
                    ("RGB.inputs:type", "rgb"),
                ],
                keys.CONNECT: [
                    ("Tick.outputs:tick", "RGB.inputs:execIn"),
                    ("Context.outputs:context", "RGB.inputs:context"),
                ],
            },
        )
        self.event(
            "fixture_created",
            scenario=scenario,
            topic=self.topic,
            session_only=True,
            robot_start=[-2.0, -1.0, math.pi],
            obstacle_center=[-3.6, -1.0, 0.5] if scenario == "obstacle" else None,
        )

    def event(self, kind, **values):
        with (self.output / "scene-events.jsonl").open("a") as stream:
            stream.write(
                json.dumps({"kind": kind, "monotonic_s": time.monotonic(), **values}) + "\n"
            )

    def update(self):
        if time.monotonic() - self.last_truth < 0.2:
            return
        self.last_truth = time.monotonic()
        if self.observer is not None and self.last_truth - self.last_video >= 0.5:
            self.last_video = self.last_truth
            self.record_frame()
        try:
            if self.truth is None:
                if self.attempts >= 3:
                    return
                self.attempts += 1
                import omni.physics.tensors

                self.view = omni.physics.tensors.create_simulation_view("numpy")
                self.view.set_subspace_roots("/")
                self.truth = self.view.create_rigid_body_view("/World/Nova_Carter_ROS/chassis_link")
                if self.truth.count != 1:
                    self.truth = None
                    raise ValueError("Expected one chassis body")
            self.event(
                "physics_pose",
                transform=self.truth.get_transforms()[0].tolist(),
                velocity=self.truth.get_velocities()[0].tolist(),
            )
        except Exception as error:
            self.truth = None
            self.event("physics_pose_unavailable", error_type=type(error).__name__)

    def record_frame(self):
        """Capture actual renderer frames; timestamps retain real episode timing."""
        import numpy as np
        from PIL import Image

        frames = [camera.get_rgba() for camera in (self.observer, self.camera)]
        if any(frame is None or len(frame.shape) != 3 or frame.shape[2] != 4 for frame in frames):
            return
        if any(not np.any(frame[:, :, :3]) for frame in frames):
            return
        timestamp = time.monotonic()
        filenames = []
        for label, frame in zip(("observer", "ego"), frames, strict=True):
            filename = f"video-frames/{self.frame_number:06d}-{label}.jpg"
            Image.fromarray(frame.astype(np.uint8)).convert("RGB").save(
                self.output / filename, quality=90
            )
            filenames.append(filename)
        self.event("video_frame", files=filenames, captured_monotonic_s=timestamp)
        self.frame_number += 1
