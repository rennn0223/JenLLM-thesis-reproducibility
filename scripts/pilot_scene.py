"""Isaac-only, session-layer obstacle fixture. No ROS or Agent instructions."""

import json
import math
import time
from pathlib import Path


def validate_scene(spec):
    if spec.get("kind") not in {"nominal", "temporary", "persistent"}:
        raise ValueError("Unknown physical scenario")
    if (
        not isinstance(spec.get("release_after_sim_s"), (int, float))
        or not math.isfinite(spec["release_after_sim_s"])
        or not 1 <= spec["release_after_sim_s"] <= 120
    ):
        raise ValueError("Invalid release time")
    return spec


class PhysicsClock:
    """Accumulate actual physics steps; authored animation timeline may wrap."""

    def __init__(self):
        self.elapsed = 0.0

    def step(self, dt):
        if not math.isfinite(dt) or dt < 0:
            raise ValueError("Invalid physics time step")
        self.elapsed += dt


class PilotScene:
    def __init__(self, stage, spec_path, command_path, events_path):
        from pxr import Gf, UsdGeom, UsdPhysics

        robot = stage.GetPrimAtPath("/World/Nova_Carter_ROS")
        transform = UsdGeom.Xformable(robot)
        original = transform.ComputeLocalToWorldTransform(0)
        parent = UsdGeom.Xformable(robot.GetParent()).ComputeLocalToWorldTransform(0)
        if parent != Gf.Matrix4d(1):
            raise ValueError("Pilot assumes identity World parent")
        reset = Gf.Matrix4d(original)
        reset.SetTranslateOnly(Gf.Vec3d(-2.0, -1.0, 0.0))
        transform.MakeMatrixXform().Set(reset)
        self.spec = validate_scene(json.loads(Path(spec_path).read_text()))
        self.command = Path(command_path)
        self.events = Path(events_path)
        self.started = None
        self.last_command = None
        self.closed = self.spec["kind"] != "nominal"
        self.gate = None
        self.truth_view = None
        self.truth_body = None
        self.truth_gate = None
        self.truth_attempts = 0
        self.last_truth = 0.0
        lidar_changes = []
        for prim in stage.Traverse():
            if (
                str(prim.GetAttribute("node:type").Get())
                == "isaacsim.ros2.bridge.ROS2RtxLidarHelper"
            ):
                if str(prim.GetAttribute("inputs:frameId").Get()) == "front_3d_lidar":
                    attr = prim.GetAttribute("inputs:fullScan")
                    if attr:
                        before = attr.Get()
                        attr.Set(True)
                        lidar_changes.append(
                            {"path": str(prim.GetPath()), "before": before, "full_scan": attr.Get()}
                        )
        self.event("lidar_full_scan", changes=lidar_changes)
        boxes = {
            "gate": ((-3.5, -1.0, 0.6), (0.2, 5.2, 1.2)),
            "back": ((-7.0, -1.0, 0.6), (0.2, 5.2, 1.2)),
            "north": ((-5.25, 1.55, 0.6), (3.7, 0.1, 1.2)),
            "south": ((-5.25, -3.55, 0.6), (3.7, 0.1, 1.2)),
        }
        for name, (position, size) in boxes.items():
            cube = UsdGeom.Cube.Define(stage, "/World/JenLLMPilot/" + name)
            cube.CreateSizeAttr(1)
            cube.CreateDisplayColorAttr([Gf.Vec3f(0.8, 0.15, 0.1)])
            move = cube.AddTranslateOp()
            move.Set(Gf.Vec3d(*position))
            cube.AddScaleOp().Set(Gf.Vec3f(*size))
            UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
            if name == "gate":
                body = UsdPhysics.RigidBodyAPI.Apply(cube.GetPrim())
                body.CreateKinematicEnabledAttr(True)
                self.gate = move
                if not self.closed:
                    move.Set(Gf.Vec3d(-3.5, -1.0, -10))
        self.event(
            "fixture_created",
            boxes=boxes,
            closed=self.closed,
            units_m=UsdGeom.GetStageMetersPerUnit(stage),
            session_only=True,
        )
        self.event("robot_reset", original_matrix=str(original), reset_matrix=str(reset))
        self.event(
            "authored_robot_transform",
            matrix=str(UsdGeom.Xformable(robot).ComputeLocalToWorldTransform(0)),
        )

    def event(self, kind, **data):
        with self.events.open("a") as stream:
            stream.write(json.dumps({"kind": kind, "monotonic_s": time.monotonic(), **data}) + "\n")

    def record_physics_pose(self, sim_time):
        """Read PhysX tensor poses; never use authored USD transforms as moving truth."""
        now = time.monotonic()
        if now - self.last_truth < 0.5:
            return
        self.last_truth = now
        try:
            if self.truth_body is None:
                if self.truth_attempts >= 3:
                    return
                self.truth_attempts += 1
                import omni.physics.tensors

                self.truth_view = omni.physics.tensors.create_simulation_view("numpy")
                self.truth_view.set_subspace_roots("/")
                self.truth_body = self.truth_view.create_rigid_body_view(
                    "/World/Nova_Carter_ROS/chassis_link"
                )
                if self.truth_body.count != 1:
                    self.truth_body = None
                    raise ValueError("Expected one physics chassis body")
                self.truth_gate = self.truth_view.create_rigid_body_view("/World/JenLLMPilot/gate")
                if self.truth_gate.count != 1:
                    raise ValueError("Expected one physics gate body")
            pose = self.truth_body.get_transforms()[0].tolist()
            gate_pose = self.truth_gate.get_transforms()[0].tolist()
            self.event(
                "physics_pose",
                sim_time_s=sim_time,
                body="/World/Nova_Carter_ROS/chassis_link",
                position=pose[:3],
                gate_position=gate_pose[:3],
                velocity=self.truth_body.get_velocities()[0].tolist(),
                rotation_xyzw=pose[3:],
                source="PhysX rigid body view; world frame, not ROS map",
            )
        except Exception as error:
            self.truth_body = None
            self.event("physics_pose_unavailable", error_type=type(error).__name__)

    def update(self, sim_time):
        from pxr import Gf

        if self.command.exists():
            command = json.loads(self.command.read_text()).get("command")
            if command != self.last_command:
                self.last_command = command
                if command == "start":
                    self.started = sim_time
                    self.event("mission_clock_started", sim_time_s=sim_time)
                elif command != "release":
                    raise ValueError("Unknown fixture command")
        release = self.last_command == "release" or (
            self.spec["kind"] == "temporary"
            and self.started is not None
            and sim_time - self.started >= self.spec["release_after_sim_s"]
        )
        if self.closed and release:
            self.gate.Set(Gf.Vec3d(-3.5, -1.0, -10))
            self.closed = False
            self.event("gate_removed", sim_time_s=sim_time)
