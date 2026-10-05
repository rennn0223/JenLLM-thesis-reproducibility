import json
from pathlib import Path

from jenllm.agent import Agent
from jenllm.config import model_config, navigation_config
from jenllm.execution import MockBackend, Navigator
from jenllm.recording import RunLog
from jenllm.skills import Skills


def tool(name, arguments):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
    }


def make_agent(tmp_path, model):
    root = Path(__file__).parents[1]
    config, _ = navigation_config(root / "configs/mock.toml")
    options, _ = model_config(root / "configs/model.toml")
    log = RunLog(tmp_path, {"backend": "mock"})
    nav = Navigator(MockBackend(duration_s=0), config, log)
    return Agent(model, Skills(nav), options), nav


def test_langgraph_roundtrip_uses_tool_observation(tmp_path):
    class Model:
        calls = 0

        def chat(self, messages, tools):
            self.calls += 1
            if self.calls == 1:
                return tool("navigate_to", {"goal": "demo_a"})
            if self.calls == 2:
                assert json.loads(messages[-1]["content"])["state"] == "ACCEPTED"
                return tool("navigation_status", {})
            assert json.loads(messages[-1]["content"])["state"] == "SUCCEEDED"
            return {"role": "assistant", "content": "已到達。"}

    agent, _ = make_agent(tmp_path, Model())
    result = agent.ask("前往 demo_a")
    assert result["task"]["state"] == "SUCCEEDED"
    assert result["model_calls"] == 3


def test_model_cannot_forge_completion(tmp_path):
    class Model:
        def chat(self, messages, tools):
            return {"role": "assistant", "content": "已到達！"}

    agent, _ = make_agent(tmp_path, Model())
    assert agent.ask("前往 demo_a")["task"]["state"] == "IDLE"


def test_tool_loop_budget_stops(tmp_path):
    class Model:
        def chat(self, messages, tools):
            return tool("navigation_status", {})

    agent, _ = make_agent(tmp_path, Model())
    agent.config["max_tool_calls"] = 2
    result = agent.ask("查詢")
    assert result["error"] == "Tool call budget exhausted"
    assert result["tool_calls"] == 2


def test_model_failure_is_visible(tmp_path):
    class Model:
        def chat(self, messages, tools):
            raise TimeoutError("offline")

    agent, _ = make_agent(tmp_path, Model())
    assert agent.ask("導航")["error"] == "Model failed: TimeoutError"
