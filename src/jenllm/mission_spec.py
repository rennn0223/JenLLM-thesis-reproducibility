"""Versioned mission input shared by execution, planning and offline scoring."""

import json
from pathlib import Path

from .skills import validate

POLICIES = ("rules", "react", "full", "selective")
MISSION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema_version",
        "name",
        "goals",
        "policy",
        "deadline_s",
        "progress_timeout_s",
        "progress_delta_m",
        "poll_s",
        "recovery_wait_s",
        "max_retries",
        "max_reorders",
        "max_diagnostics",
        "max_model_calls",
        "evidence_ttl_s",
        "allow_reorder",
    ],
    "properties": {
        "schema_version": {"const": 1},
        "name": {"type": "string", "minLength": 1, "maxLength": 200},
        "goals": {
            "type": "array",
            "minItems": 1,
            "maxItems": 100,
            "items": {"type": "string", "minLength": 1},
        },
        "policy": {"enum": list(POLICIES)},
        "allow_reorder": {"type": "boolean"},
        **{
            name: {"type": "number", "exclusiveMinimum": 0, "maximum": 86400}
            for name in ("deadline_s", "progress_timeout_s", "recovery_wait_s", "evidence_ttl_s")
        },
        "path_wait_budget_s": {"type": "number", "minimum": 0, "maximum": 300},
        "path_wait_poll_s": {"type": "number", "minimum": 0.1, "maximum": 60},
        "path_ready_samples": {"type": "integer", "minimum": 2, "maximum": 5},
        "progress_delta_m": {"type": "number", "exclusiveMinimum": 0, "maximum": 100},
        "progress_delta_rad": {"type": "number", "exclusiveMinimum": 0, "maximum": 3.141593},
        "poll_s": {"type": "number", "minimum": 0.05, "maximum": 2},
        **{
            name: {"type": "integer", "minimum": 0, "maximum": 1000}
            for name in ("max_retries", "max_reorders", "max_diagnostics", "max_model_calls")
        },
    },
}


def validate_mission(spec, goals):
    spec = {"progress_delta_rad": 0.05, **spec}
    validate(spec, MISSION_SCHEMA)
    if spec.get("path_wait_budget_s", 0) > 0 and spec["allow_reorder"]:
        raise ValueError("Shared path wait currently supports same-goal recovery only")
    unknown = set(spec["goals"]) - set(goals)
    if unknown:
        raise ValueError(f"Unregistered mission goals: {sorted(unknown)}")
    return spec


def load_mission(path, goals):
    return validate_mission(json.loads(Path(path).read_text()), goals)


def plan_request(text, defaults, goals, model, log):
    """One bounded model call; returned names are data and go through the same validator."""
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["goals"],
        "properties": {"goals": MISSION_SCHEMA["properties"]["goals"]},
    }
    response = model.chat(
        [
            {
                "role": "system",
                "content": "Translate the user's navigation request into an ordered "
                "list of registered goals. Use submit_plan exactly once. Do not skip requested visits. "
                "If ambiguous or impossible, respond in text without a tool. No motion is executed here. "
                "Registered goals: " + json.dumps(list(goals)),
            },
            {"role": "user", "content": text},
        ],
        [
            {
                "type": "function",
                "function": {
                    "name": "submit_plan",
                    "description": "Propose visits",
                    "parameters": schema,
                },
            }
        ],
    )
    calls = response.get("tool_calls", [])
    if len(calls) != 1 or calls[0].get("function", {}).get("name") != "submit_plan":
        raise ValueError("Request needs clarification; no valid mission plan supplied")
    arguments = calls[0]["function"]["arguments"]
    validate(arguments, schema)
    spec = validate_mission({**defaults, "goals": arguments["goals"]}, goals)
    log.event("mission_planned", request=text, goals=spec["goals"])
    return spec
