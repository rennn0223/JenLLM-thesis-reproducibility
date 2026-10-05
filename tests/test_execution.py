import json
from pathlib import Path

import pytest

from jenllm.config import navigation_config
from jenllm.execution import MockBackend, Navigator, Observation
from jenllm.recording import RunLog
from jenllm.skills import Skills


@pytest.fixture
def rig(tmp_path):
    config, _ = navigation_config(Path(__file__).parents[1] / "configs/mock.toml")
    clock = [0.0]
    backend = MockBackend(duration_s=2, clock=lambda: clock[0])
    log = RunLog(tmp_path, {"backend": "mock"})
    nav = Navigator(backend, config, log, clock=lambda: clock[0])
    return nav, backend, clock, log


def test_navigation_requires_evidence_and_prevents_overlap(rig):
    nav, _, clock, log = rig
    first = nav.navigate("demo_a")
    assert first["state"] == "ACCEPTED"
    with pytest.raises(ValueError, match="active"):
        nav.navigate("demo_b")
    clock[0] = 3
    assert nav.status()["state"] == "SUCCEEDED"
    assert nav.status()["stop_verified"]
    events = [json.loads(line) for line in (log.path / "events.jsonl").read_text().splitlines()]
    assert all(event["task_id"] == first["task_id"] for event in events)


def test_wrong_cancel_id_rejected_and_cancel_is_idempotent(rig):
    nav, _, _, _ = rig
    task = nav.navigate("demo_a")
    with pytest.raises(ValueError):
        nav.cancel("other-task")
    assert nav.cancel(task["task_id"])["state"] == "CANCEL_REQUESTED"
    assert nav.status()["state"] == "CANCELED"
    assert nav.cancel(task["task_id"])["state"] == "CANCELED"


def test_repeated_cancel_does_not_regress_verification_or_duplicate_events(rig):
    nav, backend, _, log = rig
    task = nav.navigate("demo_a")
    calls = []
    backend.cancel = lambda: calls.append("cancel")

    assert nav.cancel(task["task_id"])["state"] == "CANCEL_REQUESTED"
    backend.poll = lambda: Observation("VERIFYING", "terminal received; still moving")
    assert nav.status()["state"] == "VERIFYING"
    assert nav.cancel(task["task_id"])["state"] == "VERIFYING"

    events = [json.loads(line) for line in (log.path / "events.jsonl").read_text().splitlines()]
    assert calls == ["cancel"]
    assert sum(event["kind"] == "cancel_requested" for event in events) == 1


def test_unknown_submission_blocks_resend(rig):
    nav, backend, _, _ = rig
    backend.start = lambda *args: (_ for _ in ()).throw(TimeoutError("response lost"))
    backend.poll = lambda: Observation("UNKNOWN", "response lost")
    assert nav.navigate("demo_a")["state"] == "UNKNOWN"
    with pytest.raises(ValueError):
        nav.navigate("demo_a")


def test_deadline_cancels_without_model(rig):
    nav, backend, clock, _ = rig
    backend.duration_s = 100
    nav.navigate("demo_a")
    clock[0] = 31
    assert nav.status()["state"] == "CANCEL_REQUESTED"
    assert backend.canceled
    assert nav.status()["timed_out"]


@pytest.mark.parametrize(
    "name,args",
    [
        ("unknown", {}),
        ("navigate_to", {"goal": "missing"}),
        ("navigate_to", {"goal": "demo_a", "environment": "real"}),
        ("wait_for_navigation", {"seconds": float("nan")}),
        ("wait_for_navigation", {"seconds": float("inf")}),
        ("wait_for_navigation", {"seconds": True}),
        ("wait_for_navigation", {"seconds": 10}),
    ],
)
def test_invalid_calls_cannot_start_motion(rig, name, args):
    nav, backend, _, _ = rig
    with pytest.raises(Exception):
        Skills(nav).call(name, args)
    assert backend.started is None


def test_reject_real_profile(tmp_path):
    content = (Path(__file__).parents[1] / "configs/mock.toml").read_text()
    path = tmp_path / "real.toml"
    path.write_text(content.replace('environment = "sim"', 'environment = "real"'))
    with pytest.raises(ValueError, match="simulation"):
        navigation_config(path)


def test_late_completion_not_counted_as_success(rig):
    nav, _, clock, _ = rig
    nav.navigate("demo_a")
    clock[0] = 31
    assert nav.status()["state"] == "FAILED"
    assert nav.status()["timed_out"]


def test_unverified_backend_terminal_retains_ownership(rig):
    nav, backend, _, _ = rig
    nav.navigate("demo_a")
    backend.poll = lambda: Observation("SUCCEEDED", stop_verified=False)
    assert nav.status()["state"] == "UNKNOWN"
    with pytest.raises(ValueError):
        nav.navigate("demo_b")
