import asyncio
import io
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from jenllm.config import model_config
from jenllm.knowledge import DEFAULT_CORPUS, KnowledgeAgent, KnowledgeStore
from jenllm.knowledge_mcp import search_over_mcp
from jenllm.model import OllamaModel
from jenllm.recording import RunLog
from jenllm.support import main as support_main
from jenllm.vision import Frame, VisionAgent, file_frame, raw_image_png


def test_retrieval_filters_distro_and_declines_unknown():
    store = KnowledgeStore()
    result = store.search("best effort reliable QoS收不到資料")
    assert result["sources"][0]["id"] == "ros2-qos"
    assert all("humble" in c["distros"] for c in result["sources"])
    assert [s["id"] for s in store.search("topic", "jazzy")["sources"]] == ["ros2-topics-jazzy"]
    assert KnowledgeAgent(store.search).ask("量子火箭引擎燃料")["state"] == "INSUFFICIENT_EVIDENCE"
    assert KnowledgeAgent(store.search).ask("cancelTask", "jazzy")["state"] == "INSUFFICIENT_EVIDENCE"


def test_support_entry_freezes_corpus_without_model(tmp_path, capsys):
    assert support_main(["search", "QoS", "--runs-dir", str(tmp_path)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["state"] == "RETRIEVED" and not result["motion_published"]
    assert next(tmp_path.glob("*/knowledge-corpus.json")).read_bytes() == DEFAULT_CORPUS.read_bytes()


def test_unknown_citation_is_rejected():
    model = SimpleNamespace(chat=lambda *_: {"tool_calls": [{"function": {
        "name": "answer_from_sources", "arguments": {
            "answer": "wrong citation", "citation_ids": ["fabricated"]}}}]})
    with pytest.raises(Exception):
        KnowledgeAgent(KnowledgeStore().search, model).ask("QoS")


@pytest.mark.parametrize("supported", [False, True])
def test_vision_capability_is_checked(supported):
    config, _ = model_config("configs/model.toml")
    model = OllamaModel(config, SimpleNamespace(usage=lambda _: None))
    model.client.close()
    model.client = httpx.Client(base_url=config["base_url"], transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"capabilities": ["vision"] if supported else []})))
    try:
        if supported:
            assert model.require_capability("vision") == ["vision"]
        else:
            with pytest.raises(ValueError, match="vision"):
                model.require_capability("vision")
    finally:
        model.close()


def test_real_mcp_stdio_round_trip():
    result = asyncio.run(search_over_mcp("QoS reliable", corpus=DEFAULT_CORPUS))
    assert result["transport"] == "mcp_stdio"
    assert result["protocol_version"]
    assert result["sources"][0]["id"] == "ros2-qos"
    assert all("humble" in c["distros"] for c in result["sources"])


def test_bgr_padded_rows_and_invalid_encoding():
    message = SimpleNamespace(width=1, height=2, encoding="bgr8", step=4,
                              data=bytes([0, 0, 255, 99, 255, 0, 0, 99]))
    png = raw_image_png(message)
    with Image.open(io.BytesIO(png)) as image:
        assert image.getpixel((0, 0)) == (255, 0, 0)
        assert image.getpixel((0, 1)) == (0, 0, 255)
    message.encoding = "16UC1"
    with pytest.raises(ValueError, match="encoding"):
        raw_image_png(message)


def test_vision_transmits_image_and_retains_provenance(tmp_path):
    path = tmp_path / "input.png"
    Image.new("RGB", (2, 2), (255, 0, 0)).save(path)
    config, _ = model_config("configs/model.toml")
    log = RunLog(tmp_path / "runs", {})
    model = OllamaModel(config, log)
    model.client.close()

    def response(request):
        payload = json.loads(request.content)
        assert payload["messages"][1]["images"]
        assert payload["tools"] == []
        return httpx.Response(200, json={"message": {"content": "紅色畫面", "thinking": "private"}})

    model.client = httpx.Client(base_url=config["base_url"], transport=httpx.MockTransport(response))
    try:
        result = VisionAgent(model, log).describe(file_frame(path))
        assert result["description"] == "紅色畫面"
        assert result["input_freshness"] == "recorded_file_unverified"
        assert not result["current_scene_verified"] and not result["stop_verified"]
        assert "private" not in (log.path / "events.jsonl").read_text()
        assert (log.path / "observation.png").exists()
    finally:
        model.close()


def test_stale_frame_is_rejected_before_model_call(tmp_path):
    model = SimpleNamespace(chat=lambda *_: pytest.fail("must not call model"))
    log = RunLog(tmp_path, {})
    frame = Frame(b"irrelevant", "/camera", stamp_s=1,
                  received_at=time.monotonic() - 3, captured_age_s=0, max_age_s=2)
    with pytest.raises(ValueError, match="stale"):
        VisionAgent(model, log).describe(frame)
