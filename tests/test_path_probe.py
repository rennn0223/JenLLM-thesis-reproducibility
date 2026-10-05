import sys
import threading
from concurrent.futures import Future
from types import SimpleNamespace as NS

import pytest

from jenllm.config import Goal
from jenllm.path_probe import PathProbe
from jenllm.recording import RunLog


def future(value):
    item = Future()
    item.set_result(value)
    return item


def probe(tmp_path, monkeypatch, client):
    def pose():
        return NS(
            header=NS(frame_id="", stamp=None),
            pose=NS(position=NS(x=0, y=0), orientation=NS(z=0, w=1)),
        )

    monkeypatch.setitem(
        sys.modules, "nav2_msgs.action", NS(ComputePathToPose=NS(Goal=lambda: NS(goal=pose())))
    )
    item = PathProbe.__new__(PathProbe)
    item.config = {
        "frame": "map",
        "path_action": "/compute_path_to_pose",
        "diagnostic_timeout_s": 0.01,
        "position_tolerance_m": 0.15,
        "observation_max_age_s": 1,
    }
    item.node = NS(
        get_clock=lambda: NS(now=lambda: NS(nanoseconds=100_000_000_000, to_msg=lambda: None))
    )
    item.log = RunLog(tmp_path, {"backend": "fake-ros"})
    item.client, item.lock, item.pending, item.active = client, threading.RLock(), False, None
    return item


@pytest.mark.parametrize(
    "status,code,points,healthy",
    [(4, 0, True, True), (6, 208, False, False), (6, 202, False, None)],
)
def test_path_probe_distinguishes_route_failure_from_infrastructure(
    tmp_path, monkeypatch, status, code, points, healthy
):
    response = NS(
        status=status,
        result=NS(
            error_code=code,
            error_msg="",
            path=NS(
                header=NS(frame_id="map", stamp=NS(sec=100, nanosec=0)),
                poses=[NS(pose=NS(position=NS(x=1.0, y=2.0)))] if points else [],
            ),
        ),
    )
    handle = NS(accepted=True, get_result_async=lambda: future(response))
    client = NS(server_is_ready=lambda: True, send_goal_async=lambda _: future(handle))
    item = probe(tmp_path, monkeypatch, client)
    result = item.query(Goal(1, 2, 0), "navigation-id")
    assert result["healthy"] is healthy
    assert not item.pending


def test_late_acceptance_is_canceled_and_unresolved_probe_is_recorded(tmp_path, monkeypatch):
    acceptance, completion = Future(), Future()
    calls = []
    client = NS(server_is_ready=lambda: True, send_goal_async=lambda _: acceptance)
    item = probe(tmp_path, monkeypatch, client)
    assert item.query(Goal(1, 2, 0), "navigation-id")["healthy"] is None
    handle = NS(
        accepted=True,
        get_result_async=lambda: completion,
        cancel_goal_async=lambda: calls.append("cancel") or Future(),
    )
    acceptance.set_result(handle)
    assert calls == ["cancel"]
    item.close()
    assert (item.log.path / "planner-shutdown.json").exists()
    assert (
        item.query(Goal(1, 2, 0), "navigation-id")["reason"]
        == "previous planner request unresolved"
    )
