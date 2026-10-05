import json
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace

from jenllm.nav2 import Nav2Backend, wait_for_navigation
from jenllm.recording import RunLog


def backend(tmp_path):
    # Exercise callback/verification contracts without importing ROS or creating a node.
    item = Nav2Backend.__new__(Nav2Backend)
    item.lock = threading.RLock()
    item.log = RunLog(tmp_path, {"backend": "callback-test"})
    item.goal_id = "test-goal"
    item.state, item.detail, item.distance = "CANCEL_REQUESTED", "", None
    item.result_status = None
    item.result_time = None
    item.still_since, item.odom_time = None, None
    item.guard_path = tmp_path / "unresolved.json"
    item.guard_path.write_text("{}")
    item.config = {
        "observation_max_age_s": 1.0,
        "stop_hold_s": 0.1,
        "verification_timeout_s": 1.0,
        "position_tolerance_m": 0.15,
        "yaw_tolerance_rad": 0.2,
        "stop_speed_mps": 0.02,
        "stop_angular_rad_s": 0.03,
    }
    item.last_velocity = {"linear_mps": 0.0, "angular_rad_s": 0.0, "stamp": 1.0}
    item.last_verification_signature = None
    item.last_shadow_verification_signature = None
    return item


def future(value):
    result = Future()
    result.set_result(value)
    return result


def test_cancel_ack_is_not_stopped_or_terminal(tmp_path):
    item = backend(tmp_path)
    item._cancel_response(future(SimpleNamespace(return_code=0, goals_canceling=[1])))
    assert item.poll().state == "CANCEL_REQUESTED"
    assert item.guard_path.exists()
    item._result(future(SimpleNamespace(status=5)))
    assert item.poll().state == "VERIFYING"
    assert item.guard_path.exists()
    item.still_since, item.odom_time = time.monotonic() - 0.2, time.monotonic()
    assert item.poll().state == "CANCELED"
    assert not item.guard_path.exists()


def test_fresh_instantaneous_shadow_does_not_change_live_state(tmp_path):
    item = backend(tmp_path)
    item._result(future(SimpleNamespace(status=5)))
    item.still_since = item.odom_time = time.monotonic()

    assert item.poll().state == "VERIFYING"

    events = [json.loads(line) for line in (item.log.path / "events.jsonl").read_text().splitlines()]
    shadows = [e for e in events if e["kind"] == "task_verification_shadow_observation"]
    assert shadows[-1]["role"] == "fresh_instantaneous_no_hold"
    assert shadows[-1]["affects_execution"] is False
    assert shadows[-1]["decision"]["method"] == "nav2_pose_motion_fresh"
    assert shadows[-1]["decision"]["state"] == "CANCELED"


def test_success_requires_pose_and_fresh_stop_evidence(tmp_path):
    item = backend(tmp_path)
    item._result(future(SimpleNamespace(status=4)))
    item.still_since, item.odom_time = time.monotonic() - 0.2, time.monotonic()
    item._pose_errors = lambda: {"distance_m": 0.8, "yaw_error_rad": 0.1, "age_s": 0.1}
    assert item.poll().state == "VERIFYING"
    item._pose_errors = lambda: {"distance_m": 0.1, "yaw_error_rad": 0.1, "age_s": 0.1}
    item.odom_time = time.monotonic() - 2
    assert item.poll().state == "VERIFYING"
    item.odom_time = time.monotonic()
    assert item.poll().state == "SUCCEEDED"
    events = [json.loads(line) for line in (item.log.path / "events.jsonl").read_text().splitlines()]
    observations = [e for e in events if e["kind"] == "task_verification_observation"]
    assert observations[-1]["decision"]["method"] == "execution_grounded"
    assert observations[-1]["decision"]["method_version"] == "task-verification-v2"
    assert observations[-1]["decision"]["state"] == "SUCCEEDED"
    assert observations[-1]["evidence"]["distance_m"] == 0.1


def test_missing_stop_evidence_leaves_durable_guard(tmp_path):
    item = backend(tmp_path)
    item._result(future(SimpleNamespace(status=5)))
    item.result_time = time.monotonic() - 2
    assert item.poll().state == "UNKNOWN"
    assert item.guard_path.exists()


def test_cancel_before_acceptance_is_forwarded_once(tmp_path):
    item = backend(tmp_path)
    item.want_cancel, item.cancel_sent = True, False
    calls = []
    handle = SimpleNamespace(
        accepted=True,
        get_result_async=lambda: Future(),
        cancel_goal_async=lambda: calls.append(1) or Future(),
    )
    item._accepted(future(handle))
    item.cancel()
    assert calls == [1]


def test_wait_for_initial_clock_allows_delayed_discovery():
    elapsed = [0.0]
    node = SimpleNamespace(
        get_clock=lambda: SimpleNamespace(
            now=lambda: SimpleNamespace(nanoseconds=1 if elapsed[0] >= 0.06 else 0)
        )
    )
    assert wait_for_navigation(
        node,
        SimpleNamespace(server_is_ready=lambda: True),
        timeout_s=0.2,
        clock=lambda: elapsed[0],
        sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
    )
    assert elapsed[0] >= 0.06


def test_missing_clock_wait_is_bounded():
    elapsed = [0.0]
    node = SimpleNamespace(
        get_clock=lambda: SimpleNamespace(now=lambda: SimpleNamespace(nanoseconds=0))
    )
    assert not wait_for_navigation(
        node,
        SimpleNamespace(server_is_ready=lambda: True),
        timeout_s=0.1,
        clock=lambda: elapsed[0],
        sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
    )
    assert elapsed[0] == 0.1


def test_one_frame_clock_delivery_skew_does_not_reset_stop_window(tmp_path, monkeypatch):
    item = backend(tmp_path)
    item.config.update(stop_speed_mps=0.02, stop_angular_rad_s=0.03, clock_skew_tolerance_s=0.05)
    item.odom_stamp = None
    sim_now = [99.983333333]
    wall_now = [1000.0]
    item.node = SimpleNamespace(
        get_clock=lambda: SimpleNamespace(
            now=lambda: SimpleNamespace(nanoseconds=int(sim_now[0] * 1e9))
        )
    )
    monkeypatch.setattr("jenllm.nav2.time.monotonic", lambda: wall_now[0])

    def message(nanos):
        return SimpleNamespace(
            header=SimpleNamespace(stamp=SimpleNamespace(sec=100, nanosec=nanos)),
            twist=SimpleNamespace(
                twist=SimpleNamespace(
                    linear=SimpleNamespace(x=0.0, y=0.0), angular=SimpleNamespace(z=0.0)
                )
            ),
        )

    item._odom(message(0))
    wall_now[0] += 0.6
    sim_now[0] += 0.1
    item._odom(message(100000000))
    assert item.still_since == 1000.0
    sim_now[0] = (
        90.0  # A real clock reset or large future timestamp must still invalidate evidence.
    )
    item._odom(message(200000000))
    assert item.still_since is None


def test_one_fresh_low_speed_sample_can_complete_hold_without_new_odometry(
    tmp_path, monkeypatch
):
    item = backend(tmp_path)
    item.config.update(
        stop_hold_s=0.5,
        observation_max_age_s=1.0,
        clock_skew_tolerance_s=0.05,
    )
    item.odom_stamp = None
    sim_now = [100.0]
    wall_now = [1000.0]
    item.node = SimpleNamespace(
        get_clock=lambda: SimpleNamespace(
            now=lambda: SimpleNamespace(nanoseconds=int(sim_now[0] * 1e9))
        )
    )
    monkeypatch.setattr("jenllm.nav2.time.monotonic", lambda: wall_now[0])

    item._result(future(SimpleNamespace(status=5)))
    item._odom(
        SimpleNamespace(
            header=SimpleNamespace(stamp=SimpleNamespace(sec=100, nanosec=0)),
            twist=SimpleNamespace(
                twist=SimpleNamespace(
                    linear=SimpleNamespace(x=0.0, y=0.0),
                    angular=SimpleNamespace(z=0.0),
                )
            ),
        )
    )
    assert item.poll().state == "VERIFYING"

    wall_now[0] += 0.6
    observation = item.poll()
    assert observation.state == "CANCELED"
    assert observation.stop_verified is True


def test_navigation_readiness_waits_for_clock_and_late_action():
    from jenllm.nav2 import wait_for_navigation

    elapsed = [0.0]
    node = SimpleNamespace(
        get_clock=lambda: SimpleNamespace(
            now=lambda: SimpleNamespace(nanoseconds=1 if elapsed[0] >= 1 else 0)
        )
    )
    client = SimpleNamespace(server_is_ready=lambda: elapsed[0] >= 4)
    assert wait_for_navigation(
        node,
        client,
        timeout_s=5,
        clock=lambda: elapsed[0],
        sleep=lambda step: elapsed.__setitem__(0, elapsed[0] + step),
    )
    assert 4 <= elapsed[0] <= 5
    elapsed[0] = 0
    assert not wait_for_navigation(
        node,
        client,
        timeout_s=2,
        clock=lambda: elapsed[0],
        sleep=lambda step: elapsed.__setitem__(0, elapsed[0] + step),
    )
    assert elapsed[0] == 2


def test_stale_odometry_cannot_supply_heading_progress(tmp_path):
    item = backend(tmp_path)
    item.state = "RUNNING"
    item._pose_errors = lambda: {"distance_m": 0.02, "yaw_error_rad": 0.4, "stamp": 20.0}
    item.odom_time = time.monotonic()
    observation = item.poll()
    assert observation.goal_distance_m == 0.02
    assert observation.yaw_remaining_rad == 0.4
    item.odom_time = time.monotonic() - 2
    observation = item.poll()
    assert observation.goal_distance_m is None
    assert observation.yaw_remaining_rad is None
    item.odom_time = time.monotonic()
    item._pose_errors = lambda: None
    assert item.poll().yaw_remaining_rad is None
