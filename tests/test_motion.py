import json
import threading

import pytest

from jenllm.autoctrl_core.motion import Pose2D
from jenllm.motion import StopEvidence, controller_for, validate_motion
from jenllm.workbench import BusyError, Workbench


@pytest.mark.parametrize('value', [float('nan'), float('inf'), True, -1, 0, 4, '1'])
def test_motion_rejects_unbounded_or_nonfinite_duration(value):
    with pytest.raises(ValueError):
        validate_motion('forward', value, .1)


@pytest.mark.parametrize('value', [float('nan'), float('inf'), True, .01, .2, '0.1'])
def test_motion_rejects_unsafe_speed(value):
    with pytest.raises(ValueError):
        validate_motion('left', 1, value)


def test_arc_turn_keeps_forward_velocity_and_duration_stops():
    now = [0.]
    controller, intent = controller_for({'direction': 'left', 'duration_s': 1., 'speed_mps': .1},
                                        lambda: now[0])
    controller.start(intent, Pose2D(0, 0, 0))
    velocity = controller.tick(Pose2D(0, 0, 0))
    assert velocity.linear_x == .1
    assert velocity.angular_z == .1
    now[0] = 1.01
    assert controller.tick(Pose2D(0, 0, 0)).stopped
    assert controller.active_intent is None


def test_shared_control_lane_and_cancel_do_not_call_model(tmp_path, monkeypatch):
    board = Workbench(tmp_path / 'session')
    gate = threading.Event()
    monkeypatch.setattr(board, '_execute', lambda *args: gate.wait(3))
    try:
        motion = board.start_motion('backward', 1., .1)
        with pytest.raises(BusyError):
            board.start_motion('forward', 1., .1)
        with pytest.raises(BusyError):
            board.start_navigation('demo_a')
        support = board.submit('knowledge', 'QoS')
        assert support['id'] != motion['id']
        assert board.snapshot()['motion_busy']
        assert board.cancel_motion()['task_id'] == motion['id']
        assert (board.root / 'jobs' / motion['id'] / 'motion/cancel.json').exists()
        assert board.navigation()['state'] == 'NO_TASK'
    finally:
        gate.set()
        board.close()


def test_unknown_motion_blocks_new_navigation_and_motion(tmp_path, monkeypatch):
    board = Workbench(tmp_path / 'session')
    gate = threading.Event()
    monkeypatch.setattr(board, '_execute', lambda *args: gate.wait(3))
    try:
        motion = board.start_motion('forward', 1., .1)
        path = board.root / 'jobs' / motion['id'] / 'motion'
        path.mkdir()
        (path / 'state.json').write_text(json.dumps({'state': 'UNKNOWN', 'stop_verified': False}))
        board.lanes.clear()
        with pytest.raises(BusyError, match='未確認'):
            board.start_navigation('demo_a')
        with pytest.raises(BusyError, match='未確認'):
            board.start_motion('forward', 1., .1)
    finally:
        gate.set()
        board.close()


def test_stop_requires_post_command_fresh_advancing_odometry_and_hold():
    evidence = StopEvidence(10.)

    def sample(t, stamp, speed=0.):
        return {"received_at": t, "stamp_ns": stamp, "speed_mps": speed, "angular_rps": 0.}

    assert not evidence.update(sample(9.9, 1), 10.)
    assert not evidence.update(sample(10., 2), 10.)
    assert not evidence.update(sample(10.3, 2), 10.3)  # Frozen simulator stamp.
    assert not evidence.update(sample(10.4, 3, .1), 10.4)  # Still moving resets hold.
    assert not evidence.update(sample(10.5, 4), 10.5)
    assert not evidence.update(sample(10.8, 5), 10.8)
    assert evidence.update(sample(11.1, 6), 11.1)
    assert not evidence.update(sample(11.1, 6), 11.7)  # Stale receipt cannot prove stop.
