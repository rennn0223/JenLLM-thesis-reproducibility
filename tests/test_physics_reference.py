import importlib.util
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "scripts/analyze_physics_reference.py"
SPEC = importlib.util.spec_from_file_location("analyze_physics_reference", SOURCE)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
sampled_stop_hold = MODULE.sampled_stop_hold


THRESHOLDS = {
    "stop_speed_mps": 0.02,
    "stop_angular_rad_s": 0.03,
    "stop_hold_s": 0.5,
}


def event(at, linear=0.0, angular=0.0):
    return {
        "monotonic_s": at,
        "velocity": [linear, 0.0, 0.0, 0.0, 0.0, angular],
    }


def test_sampled_hold_uses_low_speed_samples_on_both_sides():
    events = [event(0.0, linear=0.2), event(1.0), event(1.3), event(1.6), event(2.0, linear=0.2)]

    hold = sampled_stop_hold(events, events[2], THRESHOLDS)

    assert hold == {
        "sample_count": 3,
        "duration_s": 0.6000000000000001,
        "maximum_gap_s": 0.30000000000000004,
        "brackets_task_event": True,
        "verified": True,
    }


def test_sampled_hold_rejects_motion_and_large_sampling_gaps():
    moving = [event(0.0), event(0.3, linear=0.2), event(0.6)]
    sparse = [event(0.0), event(1.0)]

    assert not sampled_stop_hold(moving, moving[1], THRESHOLDS)["verified"]
    assert not sampled_stop_hold(sparse, sparse[0], THRESHOLDS)["verified"]
