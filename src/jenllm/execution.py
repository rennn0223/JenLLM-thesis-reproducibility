import threading
import time
from dataclasses import asdict, dataclass
from uuid import uuid4

from .config import Goal

TERMINAL = {"SUCCEEDED", "FAILED", "CANCELED", "REJECTED"}


@dataclass
class Observation:
    state: str
    detail: str = ""
    distance_remaining: float | None = None
    stop_verified: bool = False
    goal_distance_m: float | None = None
    yaw_remaining_rad: float | None = None


class Navigator:
    """One outstanding goal; UNKNOWN retains ownership until operator reconciliation."""

    def __init__(self, backend, config, log, clock=time.monotonic):
        self.backend, self.config, self.log, self.clock = backend, config, log, clock
        self.lock = threading.RLock()
        self.task = None
        self.started = 0.0
        self.uncertainty_observed = False

    def navigate(self, goal):
        with self.lock:
            if self.uncertainty_observed:
                raise ValueError(
                    "Execution uncertainty requires operator reconciliation before reuse"
                )
            if goal not in self.config["goals"]:
                raise ValueError(f"Unknown goal: {goal}")
            if self.task and self.status()["state"] not in TERMINAL:
                raise ValueError("A goal remains active or unresolved; cancel/query it first")
            self.task = {
                "task_id": uuid4().hex,
                "goal_id": str(uuid4()),
                "goal": goal,
                "state": "PENDING",
                "cancel_requested": False,
                "stop_verified": False,
                "timed_out": False,
            }
            self.started = self.clock()
            self.log.event("navigation_requested", **self.task)
            try:
                self.backend.start(self.task["goal_id"], Goal(**self.config["goals"][goal]))
                self.task["state"] = "ACCEPTED"
            except Exception as error:
                # Submission might have reached the server. Never retry automatically.
                self.task.update(state="UNKNOWN", detail=str(error))
                self.uncertainty_observed = True
            self.log.event("navigation_submission", **self.task)
            return dict(self.task)

    def status(self):
        with self.lock:
            if not self.task:
                return {"state": "IDLE", "stop_verified": False}
            if self.task["state"] in TERMINAL:
                return dict(self.task)
            before = dict(self.task)
            try:
                observation = self.backend.poll()
                if observation.state not in TERMINAL | {
                    "RUNNING",
                    "ACCEPTED",
                    "VERIFYING",
                    "CANCEL_REQUESTED",
                    "UNKNOWN",
                }:
                    raise ValueError("Invalid backend state")
                if (
                    observation.state in {"SUCCEEDED", "CANCELED", "FAILED"}
                    and not observation.stop_verified
                ):
                    raise ValueError("Terminal motion state lacks stop evidence")
                self.task.update(asdict(observation))
                if observation.state == "UNKNOWN":
                    self.uncertainty_observed = True
                if (
                    self.clock() - self.started > self.config["task_timeout_s"]
                    and not self.task["timed_out"]
                ):
                    self.task["timed_out"] = True
                    if self.task["state"] not in TERMINAL:
                        self.backend.cancel()
                        self.task.update(state="CANCEL_REQUESTED", detail="Task deadline exceeded")
                if self.task["timed_out"] and self.task["state"] == "SUCCEEDED":
                    self.task.update(state="FAILED", detail="Completed after deadline")
            except Exception as error:
                self.task.update(state="UNKNOWN", detail=str(error))
                self.uncertainty_observed = True
            if self.task != before:
                self.log.event("navigation_observed", **self.task)
            return dict(self.task)

    def cancel(self, task_id):
        with self.lock:
            if not self.task or task_id != self.task["task_id"]:
                raise ValueError("Cancellation must identify the current task")
            if self.task["state"] not in TERMINAL and not self.task.get("cancel_requested", False):
                self.task["cancel_requested"] = True
                try:
                    self.backend.cancel()
                    self.task.update(state="CANCEL_REQUESTED")
                except Exception as error:
                    self.task.update(state="UNKNOWN", detail=str(error))
                    self.uncertainty_observed = True
                self.log.event("cancel_requested", **self.task)
            return dict(self.task)

    def close(self):
        # Runs independently of the language model, including after model failure.
        if self.task and self.status()["state"] not in TERMINAL:
            self.cancel(self.task["task_id"])
            until = self.clock() + self.config["verification_timeout_s"]
            while self.clock() < until and self.status()["state"] not in TERMINAL:
                time.sleep(0.05)
        final = self.status()
        try:
            self.log.write(
                "evaluation.json",
                {
                    "scope": "last_navigation_task_only",
                    "backend": self.config["backend"],
                    "task": final,
                    "task_complete": final["state"] == "SUCCEEDED",
                },
            )
        finally:
            self.backend.close()
        return final


class MockBackend:
    """Synthetic elapsed-time navigation. Never imports ROS or touches a robot."""

    def __init__(self, duration_s=0.2, clock=time.monotonic):
        self.duration_s, self.clock = duration_s, clock
        self.started = None
        self.canceled = False

    def start(self, goal_id, goal):
        self.started, self.canceled = self.clock(), False

    def poll(self):
        if self.canceled:
            return Observation("CANCELED", "Synthetic cancel", stop_verified=True)
        if self.started is not None and self.clock() - self.started >= self.duration_s:
            return Observation("SUCCEEDED", "Synthetic arrival", 0.0, True)
        return Observation("RUNNING", "Synthetic progress", 1.0)

    def cancel(self):
        self.canceled = True

    def diagnose(self, kind):
        if kind not in {"transport", "localization", "motion", "outcome", "path"}:
            raise ValueError("Unknown evidence kind")
        return {"healthy": True, "synthetic": True, "kind": kind}

    def close(self):
        pass
