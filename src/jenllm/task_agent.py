"""Bounded high-level decision graph; motion remains in the existing mission executor."""

import argparse
import json
import time
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from .config import model_config, navigation_config
from .mission import read_status, request_cancel
from .mission_spec import load_mission
from .model import OllamaModel
from .recording import RunLog
from .skills import validate


class TaskState(TypedDict, total=False):
    request: str
    action: str
    arguments: dict
    result: dict
    error: str
    response: dict


class TaskAgent:
    def __init__(self, model, goals, execute, log, *, goal_labels=None):
        self.model, self.goals, self.execute, self.log = model, goals, execute, log
        self.goal_labels = goal_labels or {}
        empty = {"type": "object", "properties": {}, "additionalProperties": False}
        self.schemas = {
            "navigate": {"type": "object", "additionalProperties": False,
                         "required": ["goals"], "properties": {"goals": {
                             "type": "array", "minItems": 1, "maxItems": 10,
                             "items": {"type": "string", "enum": list(goals)}}}},
            "status": empty, "cancel": empty,
            "clarify": {"type": "object", "additionalProperties": False,
                        "required": ["message"], "properties": {
                            "message": {"type": "string", "minLength": 1, "maxLength": 500}}},
        }
        graph = StateGraph(TaskState)
        for name in ("decide", "validate", "execute", "report"):
            graph.add_node(name, getattr(self, '_' + name))
        graph.add_edge(START, "decide")
        graph.add_edge("decide", "validate")
        graph.add_conditional_edges("validate", lambda s: "report" if s.get("error") else "execute")
        graph.add_edge("execute", "report")
        graph.add_edge("report", END)
        self.graph = graph.compile()

    def _decide(self, state):
        self.log.event("task_graph_node", node="decide", request=state["request"])
        try:
            reply = self.model.chat([
                {"role": "system", "content":
                 "You are the high-level brain of a robot. Select exactly one tool. "
                 "navigate proposes ordered registered destinations; status reads the operator-bound "
                 "mission; cancel requests cancellation of that mission. Never invent run IDs or poses. "
                 "Use clarify for unknown destinations, ambiguity or unsupported requests. "
                 "Never replace an unknown requested destination with an available one. "
                 "You do not control motors or implement path planning. Registered goals: "
                 + json.dumps(list(self.goals))
                 + ". Destination display names (use their IDs in tool arguments): "
                 + json.dumps(self.goal_labels, ensure_ascii=False)},
                {"role": "user", "content": state["request"]},
            ], [{"type": "function", "function": {"name": name,
                 "description": name, "parameters": schema}}
                for name, schema in self.schemas.items()])
            calls = reply.get("tool_calls", [])
            if not isinstance(calls, list) or len(calls) != 1:
                raise ValueError("Exactly one skill selection is required")
            choice = calls[0]["function"]
            return {"action": choice["name"], "arguments": choice["arguments"]}
        except Exception as error:
            return {"error": type(error).__name__}

    def _validate(self, state):
        self.log.event("task_graph_node", node="validate", action=state.get("action"),
                       arguments=state.get("arguments"))
        if state.get("error"):
            return {}
        try:
            if state["action"] not in self.schemas:
                raise ValueError("Unregistered skill")
            validate(state["arguments"], self.schemas[state["action"]])
            if state["action"] == "navigate" and self._has_disjunctive_goals(state["request"]):
                return {
                    "action": "clarify",
                    "arguments": {
                        "message": "請明確指定一個目的地，或用先後順序指定多個目的地。"
                    },
                }
        except Exception as error:
            return {"error": type(error).__name__}
        return {}

    def _has_disjunctive_goals(self, request):
        text = request.casefold()
        mentioned = [goal for goal in self.goals if goal.casefold() in text
                     or (self.goal_labels.get(goal) and self.goal_labels[goal].casefold() in text)]
        markers = ("或", "還是", "二選一", " or ")
        return len(mentioned) > 1 and any(marker in text for marker in markers)

    def _execute(self, state):
        self.log.event("task_graph_node", node="execute", action=state["action"])
        if state["action"] == "clarify":
            return {"result": {"state": "CLARIFICATION_REQUIRED", "goal_sent": False,
                               "message": state["arguments"]["message"]}}
        try:
            return {"result": self.execute(state["action"], state["arguments"])}
        except Exception as error:
            # An execution exception is not evidence that no goal was ever sent.
            return {"error": type(error).__name__, "result": {"state": "EXECUTION_ERROR"}}

    def _report(self, state):
        self.log.event("task_graph_node", node="report")
        response = {"selected_skill": state.get("action"),
                    "arguments": state.get("arguments"), "error": state.get("error"),
                    "observation": state.get("result", {"state": "REJECTED", "goal_sent": False}),
                    "note": "Result is execution evidence; cancellation request is not confirmed stop."}
        self.log.write("task-agent-result.json", response)
        return {"response": response}

    def ask(self, request):
        if not isinstance(request, str) or not request.strip():
            raise ValueError("Nonempty task request required")
        return self.graph.invoke({"request": request}, {"recursion_limit": 8})["response"]


def execute_task(args):
    from .research_cli import execute_research

    started = time.monotonic()
    config, digest = navigation_config(args.config)
    defaults = load_mission(args.text, config["goals"])
    if defaults["max_model_calls"] < 1:
        raise ValueError("Task decision requires one model call")
    log = RunLog(args.runs_dir, {"scope": "high_level_task_graph", "backend": config["backend"],
                               "config": config, "config_sha256": digest})
    print(f"Agent records: {log.path}", flush=True)
    options, model_hash = model_config(args.model_config)
    options = {**options, "timeout_s": min(options["timeout_s"], defaults["deadline_s"])}
    model = OllamaModel(options, log)
    try:
        metadata = model.metadata()
        log.write("model.json", {**metadata, "config_sha256": model_hash, "config": options})
        manifest = json.loads((log.path / "manifest.json").read_text())
        log.write("manifest.json", {**manifest, "model_digest": metadata["digest"]})

        def execute(action, arguments):
            if action == "navigate":
                if args.target_run:
                    raise ValueError("Bound status/cancel requests cannot launch another mission")
                mission_args = argparse.Namespace(**vars(args))
                mission_args.command, mission_args.request = "mission", None
                mission_args._log, mission_args._accepted_at = log, started
                mission_args._planned_goals = arguments["goals"]
                mission_args._planning_calls = 1
                code = execute_research(mission_args)
                return {"mission_exit_code": code, **read_status(log.path)}
            if not args.target_run:
                raise ValueError("status/cancel requires an operator-bound --target-run")
            target = Path(args.target_run).resolve()
            status = read_status(target)
            log.event("task_target", target_run=str(target), observed_run_id=status.get("run_id"))
            if action == "status":
                return status
            return request_cancel(target)

        answer = TaskAgent(model, config["goals"], execute, log,
                           goal_labels=config.get("goal_labels")).ask(args.request)
        print(json.dumps(answer, ensure_ascii=False), flush=True)
        if answer["error"] or answer["observation"].get("state") == "CLARIFICATION_REQUIRED":
            return 2
        return answer["observation"].get("mission_exit_code", 0)
    finally:
        model.close()
