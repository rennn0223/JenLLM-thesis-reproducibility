import math

import pytest

from jenllm.pose_reference import (
    apply_rigid_transform_2d,
    fit_rigid_transform_2d,
    fit_yaw_offset,
    position_errors,
    summarize_errors,
    wrap_angle,
    yaw_errors,
    yaw_from_quaternion_xyzw,
)


def test_fit_rigid_transform_recovers_known_transform():
    source = [(0.0, 0.0), (1.0, 0.0), (0.0, 2.0), (-1.0, 1.0)]
    expected = (math.radians(32.0), 1.25, -0.75)
    target = [apply_rigid_transform_2d(point, expected) for point in source]

    actual = fit_rigid_transform_2d(source, target)

    assert actual == pytest.approx(expected)
    assert position_errors(source, target, actual) == pytest.approx([0.0] * len(source), abs=1e-12)


def test_fit_rigid_transform_rejects_unusable_inputs():
    with pytest.raises(ValueError, match="counts differ"):
        fit_rigid_transform_2d([(0.0, 0.0), (1.0, 0.0)], [(0.0, 0.0)])
    with pytest.raises(ValueError, match="At least two"):
        fit_rigid_transform_2d([(0.0, 0.0)], [(1.0, 1.0)])
    with pytest.raises(ValueError, match="no spatial spread"):
        fit_rigid_transform_2d([(0.0, 0.0), (0.0, 0.0)], [(1.0, 1.0), (1.0, 1.0)])


def test_summarize_errors_reports_mean_rmse_and_maximum():
    assert summarize_errors([0.0, 3.0, 4.0]) == pytest.approx(
        {"mean_m": 7 / 3, "rmse_m": math.sqrt(25 / 3), "maximum_m": 4.0}
    )


def test_yaw_helpers_handle_angle_wraparound():
    source = [math.radians(179), math.radians(-179), math.radians(90)]
    expected_offset = math.radians(5)
    target = [wrap_angle(angle + expected_offset) for angle in source]

    actual_offset = fit_yaw_offset(source, target)

    assert actual_offset == pytest.approx(expected_offset)
    assert yaw_errors(source, target, actual_offset) == pytest.approx([0.0] * 3, abs=1e-12)
    assert yaw_from_quaternion_xyzw((0.0, 0.0, math.sin(0.4), math.cos(0.4))) == pytest.approx(
        0.8
    )


def test_yaw_helpers_reject_unusable_inputs():
    with pytest.raises(ValueError, match="counts differ"):
        fit_yaw_offset([0.0], [0.0, 1.0])
    with pytest.raises(ValueError, match="At least one"):
        fit_yaw_offset([], [])
    with pytest.raises(ValueError, match="no unique circular mean"):
        fit_yaw_offset([0.0, 0.0], [0.0, math.pi])
    with pytest.raises(ValueError, match="must contain"):
        yaw_from_quaternion_xyzw((0.0, 0.0, 1.0))
