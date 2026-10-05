"""Synthetic developer fixtures. They never represent sensed Isaac Sim obstacles."""

from .execution import MockBackend, Observation

SCENARIOS = ("nominal", "temporary_block", "persistent_block", "localization_unknown")


class SyntheticBackend(MockBackend):
    def __init__(self, scenario="nominal", **kwargs):
        super().__init__(**kwargs)
        if scenario not in SCENARIOS:
            raise ValueError("Unknown synthetic scenario")
        self.scenario, self.attempts = scenario, 0

    def start(self, goal_id, goal):
        self.attempts += 1
        super().start(goal_id, goal)

    def poll(self):
        blocked = self.scenario in {"persistent_block", "localization_unknown"} or (
            self.scenario == "temporary_block" and self.attempts == 1
        )
        if blocked and not self.canceled:
            return Observation("RUNNING", "Synthetic stalled progress", 1.0, False)
        return super().poll()

    def diagnose(self, kind):
        result = super().diagnose(kind)
        if self.scenario == "localization_unknown" and kind == "localization":
            result["healthy"] = None
        return result
