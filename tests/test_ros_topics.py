import json
import subprocess
from types import SimpleNamespace

import pytest

from jenllm.ros_topics import graph_snapshot
from jenllm.workbench import BusyError, Workbench


def endpoint(node):
    qos = SimpleNamespace(reliability=SimpleNamespace(name="BEST_EFFORT"),
                          durability=SimpleNamespace(name="VOLATILE"),
                          history=SimpleNamespace(name="KEEP_LAST"), depth=5,
                          deadline=SimpleNamespace(nanoseconds=0),
                          lifespan=SimpleNamespace(nanoseconds=0))
    return SimpleNamespace(node_namespace="/", node_name=node,
                           topic_type="sensor_msgs/msg/Image", qos_profile=qos)


def test_graph_snapshot_excludes_own_endpoints_and_keeps_external_qos():
    node = SimpleNamespace(
        get_name=lambda: "inspector",
        get_topic_names_and_types=lambda: [("/camera", ["sensor_msgs/msg/Image"]),
                                          ("/parameter_events", ["rcl_interfaces/msg/ParameterEvent"])],
        get_publishers_info_by_topic=lambda name: [endpoint("camera_node" if name == "/camera"
                                                               else "inspector")],
        get_subscriptions_info_by_topic=lambda _: [],
    )
    result = graph_snapshot(node, 211, 2.5)
    assert [t["name"] for t in result["topics"]] == ["/camera"]
    assert result["topics"][0]["publishers"][0]["qos"]["reliability"] == "BEST_EFFORT"
    assert not result["motion_published"] and not result["payload_subscribed"]


def test_scan_is_bounded_recorded_and_does_not_bind_navigation(tmp_path, monkeypatch):
    board = Workbench(tmp_path / "session")
    board.nav_run = tmp_path / "navigation"
    board.lanes["support"] = "other"
    seen = []

    def execute(command, **kwargs):
        seen.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout=json.dumps({"domain_id": 211, "topics": []}),
                               stderr="")

    monkeypatch.setattr(subprocess, "run", execute)
    result = board.scan_topics(211)
    assert seen[0][0][-2:] == ["--domain-id", "211"]
    assert seen[0][1]["timeout"] == 12
    assert board.nav_run == tmp_path / "navigation" and board.lanes == {"support": "other"}
    assert result["domain_id"] == 211
    assert next((board.root / "topic-scans").glob("*/result.json")).exists()
    board.topics_lock.acquire()
    try:
        with pytest.raises(BusyError):
            board.scan_topics(211)
    finally:
        board.topics_lock.release()


@pytest.mark.parametrize("domain", [-1, 233, True, 2.5, "42", None])
def test_invalid_domain_does_not_start_scan(tmp_path, domain):
    board = Workbench(tmp_path / "session")
    with pytest.raises(ValueError):
        board.scan_topics(domain)
    assert not (board.root / "topic-scans").exists()


def test_scan_timeout_is_recorded_and_releases_gate(tmp_path, monkeypatch):
    board = Workbench(tmp_path / "session")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 12)

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(ValueError, match="Topics"):
        board.scan_topics(211)
    raw = json.loads(next((board.root / "topic-scans").glob("*/result.json")).read_text())
    assert raw["error_type"] == "TimeoutExpired"
    assert board.topics_lock.acquire(blocking=False)
    board.topics_lock.release()


def test_discovery_uses_owned_context_executor_and_cleans_up(monkeypatch):
    import sys

    from jenllm import ros_topics

    calls = []
    context = object()
    node = SimpleNamespace(get_topic_names_and_types=lambda: [], destroy_node=lambda: calls.append("destroy"))

    class Executor:
        def __init__(self, *, context):
            calls.append(("executor_context", context))

        def add_node(self, value):
            assert value is node

        def spin_once(self, *, timeout_sec):
            calls.append(("spin", timeout_sec))

        def shutdown(self):
            calls.append("executor_shutdown")

    fake = SimpleNamespace(context=SimpleNamespace(Context=lambda: context),
                           init=lambda **kwargs: calls.append(("init", kwargs)),
                           create_node=lambda *args, **kwargs: node,
                           shutdown=lambda **kwargs: calls.append(("shutdown", kwargs)))
    monkeypatch.setitem(sys.modules, "rclpy", fake)
    monkeypatch.setitem(sys.modules, "rclpy.executors", SimpleNamespace(SingleThreadedExecutor=Executor))
    timestamps = iter([0, 0, 1, 1])
    monkeypatch.setattr(ros_topics.time, "monotonic", lambda: next(timestamps))
    result = ros_topics.discover(211, duration_s=.5)
    assert result["topics"] == []
    assert ("executor_context", context) in calls
    assert ("spin", .1) in calls
    assert calls[-3:] == ["executor_shutdown", "destroy", ("shutdown", {"context": context})]
