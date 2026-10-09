import base64
import io
import json
import subprocess
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from jenllm.web import handler_for
from jenllm.workbench import BusyError, Workbench


def test_navigation_binding_survives_support_jobs_and_cancel_bypasses_model(tmp_path, monkeypatch):
    board = Workbench(tmp_path / "session")
    gate = threading.Event()
    monkeypatch.setattr(board, "_execute", lambda *args: gate.wait(3))
    try:
        nav = board.submit("navigation", "前往 demo_a")
        run = board.root / "jobs" / nav["id"] / "navigation" / "run-one"
        run.mkdir(parents=True)
        (run / "mission-state.json").write_text(json.dumps({"state": "RUNNING"}))
        (run / "mission.json").write_text("{}")
        support = board.submit("knowledge", "QoS")
        assert support["id"] != nav["id"]
        with pytest.raises(BusyError):
            board.submit("knowledge", "TF")
        with pytest.raises(BusyError):
            board.submit("navigation", "前往 demo_b")
        assert board.navigation()["state"] == "RUNNING"
        assert board.navigation(cancel=True)["stopped"] is None
        assert (run / "cancel.request").exists()
        assert board.nav_run == run
        assert board.snapshot()["navigation_busy"]
    finally:
        gate.set()
        board.close()


def test_unknown_capability_and_unconfigured_camera_are_rejected(tmp_path):
    board = Workbench(tmp_path / "session")
    with pytest.raises(ValueError):
        board.submit("autoctrl", "前進")
    with pytest.raises(ValueError, match="ROS"):
        board.submit("vision")
    with pytest.raises(ValueError, match="Carter"):
        Workbench(tmp_path / "carter", mode="carter")


def test_upload_is_normalized_and_does_not_expose_arbitrary_paths(tmp_path):
    board = Workbench(tmp_path / "session")
    raw = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(raw, format="JPEG")
    board.upload(base64.b64encode(raw.getvalue()).decode())
    assert board.image.is_relative_to(board.root / "uploads")
    assert Image.open(board.image).format == "PNG"
    with pytest.raises(ValueError):
        board.upload("../../etc/passwd")
    with pytest.raises(ValueError):
        board.observation("../../etc/passwd")


def test_http_requires_session_origin_and_local_host(tmp_path, monkeypatch):
    board = Workbench(tmp_path / "session")
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(board))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            assert client.get("/").status_code == 200
            assert client.get("/api/state").json()["navigation"]["state"] == "NO_TASK"
            assert client.get("/api/state", headers={"Host": "evil.invalid"}).status_code == 403
            assert client.post("/api/cancel", json={}).status_code == 403
            headers = {"X-JenLLM-Token": board.token, "Origin": "https://evil.invalid"}
            assert client.post("/api/cancel", json={}, headers=headers).status_code == 403
            headers["Origin"] = url
            result = client.post("/api/cancel", json={}, headers=headers)
            assert result.status_code == 200
            assert result.json()["state"] == "NO_TASK"
            camera = client.post("/api/camera", json={"topic": "/front/rgb", "domain_id": 202,
                                 "sim_time": True, "compressed": False}, headers=headers)
            assert camera.status_code == 200
            assert client.get("/api/state").json()["camera_config"]["domain_id"] == 202
            invalid = client.post("/api/camera", json={"topic": "/front/rgb", "domain_id": 233},
                                  headers=headers)
            assert invalid.status_code == 400
            assert client.get("/api/state").json()["camera_config"]["domain_id"] == 202
            assert client.get("/topics").status_code == 200
            assert client.get("/topics.js").status_code == 200
            assert client.post("/api/topics", json={"domain_id": 211}).status_code == 403
            assert client.post("/api/topics", json={"domain_id": True},
                               headers=headers).status_code == 400
            monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(
                returncode=0, stdout=json.dumps({"domain_id": 211, "topics": [],
                                               "state": "DISCOVERED"}), stderr=""))
            assert client.post("/api/topics", json={"domain_id": 211},
                               headers=headers).json()["state"] == "DISCOVERED"
            assert client.post("/api/topics", json={"domain_id": 211, "command": "echo"},
                               headers=headers).status_code == 400
            assert client.post("/api/submit", json={"capability": "shell"},
                               headers=headers).status_code == 400
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)
        board.close()


def test_subprocess_keeps_project_virtualenv(tmp_path):
    board = Workbench(tmp_path / "session")
    command = board._command("knowledge", "QoS", board.root)
    result = subprocess.run([command[0], "-c", "import jenllm, mcp, PIL; print(\"ready\")"],
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "ready"


def test_traditional_display_preserves_original_model_evidence(tmp_path):
    board = Workbench(tmp_path / "session")
    raw = {"description": "颜色从浅蓝过渡到深蓝", "source": "/raw/image"}
    board.jobs["one"] = {"result": raw}
    shown = board.snapshot()["jobs"][0]
    assert shown["display_result"]["description"] == "顏色從淺藍過渡到深藍"
    assert shown["result"] == raw
    assert board.jobs["one"]["result"]["description"] == "颜色从浅蓝过渡到深蓝"


def test_camera_domain_switch_is_isolated_from_navigation_and_recorded(tmp_path):
    board = Workbench(tmp_path / "session", mode="carter", enable_sim_motion=True)
    nav_command = board._command("navigation", "前往 demo_goal", board.root)
    board.nav_run = tmp_path / "bound-navigation"
    config = board.configure_camera("/camera/rgb", 202, True, True)
    assert config["connection_verified"] is False
    assert board.nav_run == tmp_path / "bound-navigation"
    assert board._command("navigation", "前往 demo_goal", board.root) == nav_command
    camera_command = board._command("vision", "", board.root)
    assert camera_command[camera_command.index("--domain-id") + 1] == "202"
    assert "--sim-time" in camera_command and "--compressed" in camera_command
    board.configure_camera("/front/image", 2, False, False)
    command = board._command("vision", "", board.root)
    assert "--sim-time" not in command and "--compressed" not in command
    assert command[command.index("--domain-id") + 1] == "2"
    records = [json.loads(line) for line in (board.root / "camera-settings.jsonl").read_text().splitlines()]
    assert [r["domain_id"] for r in records] == [202, 2]


@pytest.mark.parametrize("topic,domain,sim_time", [
    ("camera", 2, False), ("/camera//rgb", 2, False), ("/camera;bad", 2, False),
    ("/camera", -1, False), ("/camera", 233, False), ("/camera", True, False),
    ("/camera", 2.5, False), ("/camera", 2, "false"),
])
def test_invalid_camera_settings_do_not_replace_current_source(tmp_path, topic, domain, sim_time):
    board = Workbench(tmp_path / "session")
    board.configure_camera("/valid/rgb", 202, True)
    before = board.camera_config()
    with pytest.raises(ValueError):
        board.configure_camera(topic, domain, sim_time)
    assert board.camera_config() == before


def test_camera_change_during_vision_is_rejected(tmp_path):
    board = Workbench(tmp_path / "session")
    board.configure_camera("/valid/rgb", 202, True)
    board.jobs["active"] = {"capability": "vision"}
    board.lanes["support"] = "active"
    with pytest.raises(BusyError):
        board.configure_camera("/other/image", 2)
    assert board.camera_config()["domain_id"] == 202


def test_destination_entry_validates_registry_and_preserves_navigation_lane(tmp_path, monkeypatch):
    board = Workbench(tmp_path / "session")
    gate = threading.Event()
    monkeypatch.setattr(board, "_execute", lambda *args: gate.wait(3))
    try:
        catalog = board.snapshot()["navigation_goals"]
        assert {g["id"] for g in catalog} == {"demo_a", "demo_b"}
        for invalid in (None, {}, "missing", "demo_a; forward"):
            with pytest.raises(ValueError, match="目的地"):
                board.start_navigation(invalid)
        assert not board.jobs
        job = board.start_navigation("demo_a")
        assert job["requested_goal"] == "demo_a"
        assert job["text"] == "請前往 demo_a，一次就好。"
        with pytest.raises(BusyError):
            board.start_navigation("demo_b")
        board.submit("knowledge", "QoS")
        assert board.nav_job == job["id"]
    finally:
        gate.set()
        board.close()
