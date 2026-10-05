import json

import httpx
import pytest

from jenllm.config import model_config
from jenllm.model import OllamaModel


class Log:
    def __init__(self):
        self.rows = []

    def usage(self, item):
        self.rows.append(item)


def test_batch_option_reaches_ollama_and_thinking_is_discarded():
    config, _ = model_config("configs/model.toml")
    config["num_batch"] = 128
    log = Log()
    model = OllamaModel(config, log)

    def handler(request):
        body = json.loads(request.content)
        assert body["options"]["num_batch"] == 128
        return httpx.Response(
            200,
            json={
                "message": {"content": "ok", "thinking": "private"},
                "prompt_eval_count": 1499,
                "eval_count": 164,
            },
        )

    model.client.close()
    model.client = httpx.Client(base_url=config["base_url"], transport=httpx.MockTransport(handler))
    assert model.chat([], []) == {"role": "assistant", "content": "ok"}
    assert log.rows[0]["input_tokens"] == 1499
    model.close()


def test_http_failure_records_status_without_server_body_or_retry():
    config, _ = model_config("configs/model.toml")
    log = Log()
    model = OllamaModel(config, log)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(500, json={"error": "sensitive server details"})

    model.client.close()
    model.client = httpx.Client(base_url=config["base_url"], transport=httpx.MockTransport(handler))
    with pytest.raises(httpx.HTTPStatusError):
        model.chat([], [])
    assert len(calls) == 1
    assert log.rows[0]["http_status"] == 500
    assert "sensitive" not in json.dumps(log.rows)
    model.close()


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_batch_configuration_rejects_invalid_value(tmp_path, value):
    from pathlib import Path

    text = Path("configs/model.toml").read_text()
    lines = [line for line in text.splitlines() if not line.startswith("num_batch")]
    path = tmp_path / "model.toml"
    path.write_text("\n".join(lines) + f"\nnum_batch = {str(value).lower()}\n")
    with pytest.raises(ValueError, match="num_batch"):
        model_config(path)


def test_completion_metadata_explains_limit_without_recording_private_output():
    config, _ = model_config("configs/model.toml")
    log = Log()
    model = OllamaModel(config, log)
    model.client.close()
    model.client = httpx.Client(
        base_url=config["base_url"],
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "done": True,
                    "done_reason": "length",
                    "eval_count": config["num_predict"],
                    "message": {"content": "private visible reply", "thinking": "private thinking"},
                },
            )
        ),
    )
    model.chat([], [])
    assert log.rows[0]["done_reason"] == "length"
    assert log.rows[0]["output_at_limit"] and log.rows[0]["response_done"]
    assert log.rows[0]["tool_call_count"] == 0
    assert "private" not in json.dumps(log.rows)
    model.close()
