"""Validation adapted from AutoCtrl registry.py; see THIRD_PARTY_NOTICES.md."""

import math
import time

from jsonschema import Draft202012Validator


def validate(arguments, schema):
    # Adapted from AutoCtrl _validate_arguments. Do not permit NaN/Infinity in JSON numbers.
    def finite(value):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                valid = math.isfinite(value)
            except OverflowError:
                valid = False
            if not valid:
                raise ValueError("Numbers must be finite")
        elif isinstance(value, dict):
            for item in value.values():
                finite(item)
        elif isinstance(value, (tuple, list)):
            for item in value:
                finite(item)

    finite(arguments)
    Draft202012Validator(schema).validate(arguments)


class Skills:
    def __init__(self, navigator):
        self.navigator = navigator
        self.log = navigator.log
        self.definitions = {
            "list_goals": ("List registered navigation destinations.", {}, []),
            "navigate_to": (
                "Start navigation to a registered goal. Acceptance is NOT arrival.",
                {"goal": {"type": "string"}},
                ["goal"],
            ),
            "navigation_status": (
                "Query the current task and verified result. Does not wait.",
                {},
                [],
            ),
            "cancel_navigation": (
                "Request cancellation of a task. Query until stopped and canceled.",
                {"task_id": {"type": "string"}},
                ["task_id"],
            ),
            "wait_for_navigation": (
                "Wait briefly for progress, then query task status.",
                {"seconds": {"type": "number", "minimum": 0.05, "maximum": 2}},
                ["seconds"],
            ),
        }

    def tools(self):
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": desc,
                    "parameters": {
                        "type": "object",
                        "properties": props,
                        "required": required,
                        "additionalProperties": False,
                    },
                },
            }
            for name, (desc, props, required) in self.definitions.items()
        ]

    def call(self, name, arguments):
        try:
            tool = next(t for t in self.tools() if t["function"]["name"] == name)
        except StopIteration:
            raise ValueError(f"Unknown skill: {name}") from None
        validate(arguments, tool["function"]["parameters"])
        self.log.event("tool_requested", name=name, arguments=arguments)
        if name == "list_goals":
            result = {"goals": list(self.navigator.config["goals"])}
        elif name == "navigate_to":
            result = self.navigator.navigate(arguments["goal"])
        elif name == "cancel_navigation":
            result = self.navigator.cancel(arguments["task_id"])
        else:
            if name == "wait_for_navigation":
                time.sleep(arguments["seconds"])
            result = self.navigator.status()
        self.log.event("tool_result", name=name, result=result)
        return result
