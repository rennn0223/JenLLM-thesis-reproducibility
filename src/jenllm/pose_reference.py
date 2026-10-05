"""Small, dependency-free helpers for calibrated two-dimensional pose references."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

Point2D = tuple[float, float]
RigidTransform2D = tuple[float, float, float]


def wrap_angle(angle: float) -> float:
    """Wrap an angle to [-pi, pi)."""
    return (angle + math.pi) % (2 * math.pi) - math.pi


def yaw_from_quaternion_xyzw(quaternion: Sequence[float]) -> float:
    """Return planar yaw from an xyzw quaternion."""
    if len(quaternion) != 4:
        raise ValueError("Quaternion must contain x, y, z, w")
    x, y, z, w = quaternion
    return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))


def fit_yaw_offset(source: Sequence[float], target: Sequence[float]) -> float:
    """Fit a constant circular offset such that target = source + offset."""
    if len(source) != len(target):
        raise ValueError("Source and target angle counts differ")
    if not source:
        raise ValueError("At least one angle pair is required")
    differences = [
        wrap_angle(target_angle - source_angle)
        for source_angle, target_angle in zip(source, target, strict=True)
    ]
    sine = sum(math.sin(angle) for angle in differences)
    cosine = sum(math.cos(angle) for angle in differences)
    if math.hypot(sine, cosine) <= 1e-12:
        raise ValueError("Angle offsets have no unique circular mean")
    return math.atan2(sine, cosine)


def yaw_errors(
    source: Iterable[float], target: Iterable[float], offset: float
) -> list[float]:
    return [
        abs(wrap_angle(source_angle + offset - target_angle))
        for source_angle, target_angle in zip(source, target, strict=True)
    ]


def fit_rigid_transform_2d(
    source: Sequence[Point2D], target: Sequence[Point2D]
) -> RigidTransform2D:
    """Fit target = rotation(theta) * source + translation by least squares."""
    if len(source) != len(target):
        raise ValueError("Source and target point counts differ")
    if len(source) < 2:
        raise ValueError("At least two point pairs are required")

    source_x = sum(point[0] for point in source) / len(source)
    source_y = sum(point[1] for point in source) / len(source)
    target_x = sum(point[0] for point in target) / len(target)
    target_y = sum(point[1] for point in target) / len(target)
    cosine_term = 0.0
    sine_term = 0.0
    spread = 0.0
    for (sx, sy), (tx, ty) in zip(source, target, strict=True):
        sx -= source_x
        sy -= source_y
        tx -= target_x
        ty -= target_y
        cosine_term += sx * tx + sy * ty
        sine_term += sx * ty - sy * tx
        spread += sx * sx + sy * sy
    if spread <= 1e-12:
        raise ValueError("Source points have no spatial spread")

    theta = math.atan2(sine_term, cosine_term)
    cosine = math.cos(theta)
    sine = math.sin(theta)
    offset_x = target_x - (cosine * source_x - sine * source_y)
    offset_y = target_y - (sine * source_x + cosine * source_y)
    return theta, offset_x, offset_y


def apply_rigid_transform_2d(
    point: Point2D, transform: RigidTransform2D
) -> Point2D:
    theta, offset_x, offset_y = transform
    cosine = math.cos(theta)
    sine = math.sin(theta)
    x, y = point
    return (
        cosine * x - sine * y + offset_x,
        sine * x + cosine * y + offset_y,
    )


def position_errors(
    source: Iterable[Point2D], target: Iterable[Point2D], transform: RigidTransform2D
) -> list[float]:
    errors = []
    for source_point, target_point in zip(source, target, strict=True):
        transformed = apply_rigid_transform_2d(source_point, transform)
        errors.append(math.dist(transformed, target_point))
    return errors


def summarize_errors(errors: Sequence[float]) -> dict[str, float]:
    if not errors:
        raise ValueError("At least one error is required")
    return {
        "mean_m": sum(errors) / len(errors),
        "rmse_m": math.sqrt(sum(error * error for error in errors) / len(errors)),
        "maximum_m": max(errors),
    }
