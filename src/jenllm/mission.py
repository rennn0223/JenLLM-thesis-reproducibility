"""Persistent multi-visit executive; model prose never determines mission success."""

import json
import math
import threading
import time
from pathlib import Path

from .diagnosis import METHOD_VERSION, classify
from .evidence import EvidenceStore
from .execution import TERMINAL
from .path_wait import wait_for_path
from .policies import RecoveryPolicy, eligible_actions


class MissionRunner:
    def __init__(
        self,
        navigator,
        spec,
        model=None,
        *,
        clock=time.monotonic,
        sleep=time.sleep,
        started=None,
        planning_calls=0,
    ):
        self.nav, self.spec, self.log = navigator, spec, navigator.log
        self.clock, self.sleep = clock, sleep
        self.started = clock() if started is None else started
        self.planning_calls = planning_calls
        self.cancel_event, self.finished = threading.Event(), threading.Event()
        self.guard = threading.RLock()
        self.store = EvidenceStore(
            navigator.backend, self.log, spec["evidence_ttl_s"], spec["max_diagnostics"], clock
        )
        self.policy = RecoveryPolicy(
            spec["policy"],
            self.store,
            model,
            self.log,
            max(0, spec["max_model_calls"] - planning_calls),
        )
        self.visits = [
            {"visit_id": i, "goal": goal, "state": "PENDING", "attempts": []}
            for i, goal in enumerate(spec["goals"])
        ]
        self.retries = {i: 0 for i in range(len(self.visits))}
        self.reorders = 0
        self.wait_spent_s = 0.0
        self.monitor_error = None
        self.state, self.reason = "RUNNING", ""
        self.log.write("mission.json", spec)

    def request_cancel(self):
        self.cancel_event.set()

    def halt_reason(self):
        if self.nav.uncertainty_observed:
            return "execution_uncertain"
        if self.monitor_error:
            return "monitor_failure"
        if self.cancel_event.is_set() or (self.log.path / "cancel.request").exists():
            return "operator_cancel"
        if self.clock() - self.started >= self.spec["deadline_s"]:
            return "mission_deadline"
        return None

    def checkpoint(self):
        result = {
            "schema_version": 1,
            "run_id": self.log.run_id,
            "backend": self.nav.config["backend"],
            "state": self.state,
            "reason": self.reason,
            "elapsed_s": self.clock() - self.started,
            "policy": self.spec["policy"],
            "visits": self.visits,
            "current_task": self.nav.status(),
            "diagnostic_calls": self.store.calls,
            "recovery_model_calls": self.policy.model_calls,
            "planning_model_calls": self.planning_calls,
            "reorders": self.reorders,
            "recovery_wait_elapsed_s": self.wait_spent_s,
        }
        self.log.write("mission-state.json", result)
        return result

    def supervise(self):
        """Keeps cancellation and task deadlines alive while a model call blocks."""
        try:
            while not self.finished.wait(0.1):
                with self.guard:
                    task = self.nav.status()
                    if self.halt_reason() and task["state"] not in TERMINAL | {"IDLE"}:
                        if task["state"] != "CANCEL_REQUESTED":
                            self.nav.cancel(task["task_id"])
        except Exception as error:
            self.monitor_error = type(error).__name__
            self.cancel_event.set()
            self.log.event("supervision_error", error_type=self.monitor_error)

    def settle(self):
        task = self.nav.status()
        if task["state"] in TERMINAL | {"IDLE"}:
            return task
        self.nav.cancel(task["task_id"])
        deadline = self.clock() + self.nav.config["verification_timeout_s"]
        while self.clock() < deadline:
            task = self.nav.status()
            if task["state"] in TERMINAL:
                return task
            self.sleep(self.spec["poll_s"])
        return self.nav.status()

    def attempt(self, visit):
        with self.guard:
            if self.halt_reason():
                return None, self.halt_reason()
            self.nav.navigate(visit["goal"])
        last_progress, best, best_yaw = self.clock(), None, None
        reason = "terminal"
        while True:
            task = self.nav.status()
            if task["state"] in TERMINAL:
                break
            if self.halt_reason():
                reason = self.halt_reason()
                task = self.settle()
                break
            if task["state"] == "UNKNOWN":
                reason = "unknown_execution"
                task = self.settle()
                break
            distance = task.get("distance_remaining")
            if isinstance(distance, (float, int)) and math.isfinite(distance):
                if best is None or best - distance >= self.spec["progress_delta_m"]:
                    best, last_progress = distance, self.clock()
            # Count final alignment only near the registered goal. Improvement
            # is relative to the best angle this attempt, so oscillation cannot
            # repeatedly renew the timer. Missing/stale pose yields no credit.
            pose_distance, yaw = task.get("goal_distance_m"), task.get("yaw_remaining_rad")
            if (
                type(pose_distance) in (float, int)
                and type(yaw) in (float, int)
                and math.isfinite(pose_distance + yaw)
                and 0 <= pose_distance <= self.nav.config["position_tolerance_m"]
                and 0 <= yaw <= math.pi
            ):
                if best_yaw is None:
                    best_yaw = yaw
                elif best_yaw - yaw >= self.spec.get("progress_delta_rad", 0.05):
                    best_yaw, last_progress = yaw, self.clock()
                    self.log.event("heading_progress", visit_id=visit["visit_id"], task=task)
            if self.clock() - last_progress >= self.spec["progress_timeout_s"]:
                reason = "no_progress"
                self.log.event("progress_timeout", visit_id=visit["visit_id"], task=task)
                task = self.settle()
                break
            if task.get("timed_out"):
                reason = "task_deadline"
                task = self.settle()
                break
            self.checkpoint()
            self.sleep(self.spec["poll_s"])
        visit["attempts"].append({"task": task, "trigger": reason})
        self.log.event("mission_attempt", visit_id=visit["visit_id"], task=task, trigger=reason)
        self.checkpoint()
        return task, reason

    def recover(self, visit, remaining, task, trigger):
        # UNKNOWN is never authority to restart. Even a later stop needs operator reconciliation.
        if trigger == "unknown_execution" or task["state"] not in TERMINAL:
            return "help"
        self.store.clear()
        waited = False
        if self.spec.get("path_wait_budget_s", 0) > 0:
            if (
                not task.get("stop_verified")
                or self.retries[visit["visit_id"]] >= self.spec["max_retries"]
            ):
                self.log.event(
                    "recovery_finalized", action="help", reason="stop_unverified_or_retry_exhausted"
                )
                return "help"
            budget = max(
                0,
                min(
                    self.spec["path_wait_budget_s"] - self.wait_spent_s,
                    self.started + self.spec["deadline_s"] - self.clock(),
                ),
            )
            result, elapsed = wait_for_path(
                self.store,
                self.log,
                clock=self.clock,
                sleep=self.sleep,
                halt=self.halt_reason,
                budget_s=budget,
                poll_s=self.spec.get("path_wait_poll_s", 5),
                samples=self.spec.get("path_ready_samples", 2),
            )
            self.wait_spent_s += elapsed
            self.checkpoint()
            if result != "ready":
                return "help"
            waited = True  # Same shared wait budget for every policy; no extra model-only wait.
        # Queries plus one wait plus one terminal action: no policy can loop indefinitely.
        for _ in range(self.spec["max_diagnostics"] + 3):
            if self.halt_reason():
                return "help"
            context = {
                "goal": visit["goal"],
                "trigger": trigger,
                "symptom": classify(trigger, task),
                "task": task,
                "stopped": task.get("stop_verified", False),
                "wait_available": not waited,
                "retry_available": self.retries[visit["visit_id"]] < self.spec["max_retries"],
                "reorder_available": self.spec["allow_reorder"]
                and len(remaining) > 1
                and self.reorders < self.spec["max_reorders"],
            }
            try:
                decision = self.policy.decide(context)
            except Exception as error:
                self.log.event("recovery_error", error_type=type(error).__name__)
                return "help"
            self.log.event(
                "recovery_decision",
                visit_id=visit["visit_id"],
                decision=decision,
                evidence=self.store.snapshot(),
                context=context,
            )
            if self.halt_reason():
                return "help"
            action = decision["action"]
            if action == "query":
                try:
                    self.store.acquire(decision["evidence"])
                except RuntimeError:
                    return "help"
                continue
            # A slow model may outlive evidence TTL. Recheck using the same diagnostic budget.
            if action in {"retry", "reorder"}:
                for kind, item in self.store.snapshot().items():
                    if item["status"] == "stale":
                        try:
                            self.store.acquire(kind)
                        except RuntimeError:
                            return "help"
                if self.halt_reason():
                    return "help"
            if action not in eligible_actions(context, self.store.snapshot()):
                self.log.event(
                    "recovery_rejected", reason="missing prerequisite", decision=decision
                )
                return "help"
            if action == "wait":
                waited = True
                until = self.clock() + self.spec["recovery_wait_s"]
                while self.clock() < until and not self.halt_reason():
                    self.sleep(min(self.spec["poll_s"], max(0, until - self.clock())))
                self.store.clear()
                continue
            return action
        return "help"

    def run(self):
        self.log.event("mission_started", spec=self.spec, method_version=METHOD_VERSION)
        monitor = threading.Thread(target=self.supervise, daemon=True)
        monitor.start()
        remaining = list(range(len(self.visits)))
        try:
            while remaining and not self.halt_reason():
                visit = self.visits[remaining[0]]
                visit["state"] = "RUNNING"
                task, trigger = self.attempt(visit)
                if task is None:
                    break
                if task["state"] == "SUCCEEDED" and not self.halt_reason():
                    visit["state"] = "SUCCEEDED"
                    remaining.pop(0)
                    continue
                if self.halt_reason():
                    break
                action = self.recover(visit, remaining, task, trigger)
                if action == "retry":
                    self.retries[visit["visit_id"]] += 1
                    self.log.event("recovery_executed", action=action, visit_id=visit["visit_id"])
                elif action == "reorder":
                    self.reorders += 1
                    visit["state"] = "PENDING"
                    remaining.append(remaining.pop(0))
                    self.log.event("recovery_executed", action=action, visit_id=visit["visit_id"])
                else:
                    self.state, self.reason = "NEEDS_HELP", trigger
                    break
            if not remaining:
                self.state, self.reason = "SUCCEEDED", "all required visits verified"
            elif self.halt_reason():
                self.state = "CANCELED" if self.halt_reason() == "operator_cancel" else "FAILED"
                self.reason = self.halt_reason()
                if self.reason == "execution_uncertain":
                    self.state = "NEEDS_HELP"
        except Exception as error:
            self.state, self.reason = "FAILED", type(error).__name__
            self.log.event("mission_error", error_type=type(error).__name__)
        finally:
            # The final decision is never saved until cancellation/stop has been checked.
            final = self.settle()
            if final["state"] not in TERMINAL | {"IDLE"}:
                self.state, self.reason = "UNKNOWN", "unresolved navigation; do not replay"
            for visit in self.visits:
                if visit["state"] == "RUNNING":
                    visit["state"] = self.state if self.state != "SUCCEEDED" else "FAILED"
            self.finished.set()
            monitor.join(timeout=2)
            result = self.checkpoint()
            self.log.event("mission_finished", result=result)
        return result


def read_status(run_path):
    path = Path(run_path)
    result = json.loads((path / "mission-state.json").read_text())
    result["snapshot_age_s"] = max(0, time.time() - (path / "mission-state.json").stat().st_mtime)
    result["note"] = "Saved snapshot, not proof the process is alive. Never automatically resume."
    return result


def request_cancel(run_path):
    path = Path(run_path)
    if not (path / "mission.json").is_file():
        raise ValueError("Not a mission run")
    (path / "cancel.request").touch(exist_ok=True)
    return {"cancel_requested": True, "stopped": None, "run": str(path)}
