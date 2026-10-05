"""Calibrate PhysX position and yaw, then evaluate separate validation runs."""

from __future__ import annotations

import argparse
import json
import math
import tomllib
from pathlib import Path

from analyze_physics_position_reference import (
    MAXIMUM_PAIR_OFFSET_S,
    ROOT,
    read_jsonl,
    sha256,
    source_paths,
)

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


def paired_poses(paths: dict[str, Path]) -> list[dict]:
    witness = [
        event
        for event in read_jsonl(paths["witness"])
        if event.get("pose", {}).get("yaw") is not None
    ]
    physics = [
        event
        for event in read_jsonl(paths["physics"])
        if event.get("kind") == "physics_pose"
    ]
    pairs = []
    for ros_event in witness:
        physics_event = min(
            physics,
            key=lambda event: abs(event["monotonic_s"] - ros_event["monotonic_s"]),
        )
        offset = abs(physics_event["monotonic_s"] - ros_event["monotonic_s"])
        if offset <= MAXIMUM_PAIR_OFFSET_S:
            pairs.append(
                {
                    "physics_xy": physics_event["position"][:2],
                    "physics_yaw": yaw_from_quaternion_xyzw(
                        physics_event["rotation_xyzw"]
                    ),
                    "ros_map_xy": [ros_event["pose"]["x"], ros_event["pose"]["y"]],
                    "ros_map_yaw": ros_event["pose"]["yaw"],
                    "sample_offset_s": offset,
                }
            )
    if len(pairs) < 2:
        raise RuntimeError(f"Insufficient synchronized pose pairs: {len(pairs)}")
    return pairs


def final_reference(paths: dict[str, Path], transform, yaw_offset: float) -> dict:
    task_events = [
        event
        for event in read_jsonl(paths["task"])
        if event.get("kind") == "task_verification_observation"
    ]
    terminal = [
        event
        for event in task_events
        if event["decision"]["state"] in {"SUCCEEDED", "UNKNOWN", "FAILED", "CANCELED"}
        and not event["evidence"]["cancel_requested"]
    ]
    if not terminal:
        raise RuntimeError("Expected at least one terminal verification event")
    task_event = terminal[0]
    physics = [
        event
        for event in read_jsonl(paths["physics"])
        if event.get("kind") == "physics_pose"
    ]
    physics_event = min(
        physics,
        key=lambda event: abs(event["monotonic_s"] - task_event["monotonic_s"]),
    )
    sample_offset = abs(physics_event["monotonic_s"] - task_event["monotonic_s"])
    if sample_offset > MAXIMUM_PAIR_OFFSET_S:
        raise RuntimeError(f"Final PhysX sample is {sample_offset:.6f}s away")
    navigation = tomllib.loads(paths["navigation"].read_text())
    goal = navigation["goals"]["demo_goal"]
    transformed_xy = apply_rigid_transform_2d(
        tuple(physics_event["position"][:2]), transform
    )
    physics_yaw = yaw_from_quaternion_xyzw(physics_event["rotation_xyzw"])
    transformed_yaw = wrap_angle(physics_yaw + yaw_offset)
    position_error = math.dist(transformed_xy, (goal["x"], goal["y"]))
    yaw_error = abs(wrap_angle(transformed_yaw - goal["yaw"]))
    within_position = position_error <= navigation["position_tolerance_m"]
    within_yaw = yaw_error <= navigation["yaw_tolerance_rad"]
    within_pose = within_position and within_yaw
    return {
        "task_event_monotonic_s": task_event["monotonic_s"],
        "physics_event_monotonic_s": physics_event["monotonic_s"],
        "sample_offset_s": sample_offset,
        "physics_world_xy": physics_event["position"][:2],
        "physics_world_yaw": physics_yaw,
        "calibrated_map_xy": transformed_xy,
        "calibrated_map_yaw": transformed_yaw,
        "goal_map_pose": [goal["x"], goal["y"], goal["yaw"]],
        "position_error_m": position_error,
        "yaw_error_rad": yaw_error,
        "position_tolerance_m": navigation["position_tolerance_m"],
        "yaw_tolerance_rad": navigation["yaw_tolerance_rad"],
        "within_position_tolerance": within_position,
        "within_yaw_tolerance": within_yaw,
        "within_pose_tolerance": within_pose,
        "task_state": task_event["decision"]["state"],
        "task_arrival_verified": task_event["decision"]["arrival_verified"],
        "task_position_error_m": task_event["evidence"]["distance_m"],
        "task_yaw_error_rad": task_event["evidence"]["yaw_error_rad"],
        "agreement_with_task_arrival": (
            within_pose == task_event["decision"]["arrival_verified"]
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calibration", type=Path, required=True)
    parser.add_argument("--validation", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    roots = {"calibration": args.calibration.resolve()}
    roots.update(
        {f"validation-{index}": path.resolve() for index, path in enumerate(args.validation, 1)}
    )
    inputs = {label: source_paths(path) for label, path in roots.items()}
    for paths in inputs.values():
        paths["evaluation"] = paths["task"].parent / "evaluation.json"
        paths["result"] = paths["task"].parents[3] / "demo-result.json"
    calibration_pairs = paired_poses(inputs["calibration"])
    position_transform = fit_rigid_transform_2d(
        [tuple(pair["physics_xy"]) for pair in calibration_pairs],
        [tuple(pair["ros_map_xy"]) for pair in calibration_pairs],
    )
    yaw_offset = fit_yaw_offset(
        [pair["physics_yaw"] for pair in calibration_pairs],
        [pair["ros_map_yaw"] for pair in calibration_pairs],
    )

    runs = {}
    for label, paths in inputs.items():
        pairs = paired_poses(paths)
        position_difference = position_errors(
            [tuple(pair["physics_xy"]) for pair in pairs],
            [tuple(pair["ros_map_xy"]) for pair in pairs],
            position_transform,
        )
        yaw_difference = yaw_errors(
            [pair["physics_yaw"] for pair in pairs],
            [pair["ros_map_yaw"] for pair in pairs],
            yaw_offset,
        )
        yaw_summary = summarize_errors(yaw_difference)
        evaluation = json.loads(paths["result"].read_text())["evaluation"]
        runs[label] = {
            "role": "calibration" if label == "calibration" else "held-out validation",
            "run_id": evaluation["run_id"],
            "comparison_key": evaluation["comparison_key"],
            "mission_state": evaluation["state"],
            "elapsed_s": evaluation["elapsed_s"],
            "pair_count": len(pairs),
            "sample_offset_s": {
                "minimum": min(pair["sample_offset_s"] for pair in pairs),
                "maximum": max(pair["sample_offset_s"] for pair in pairs),
            },
            "trajectory_position_error": summarize_errors(position_difference),
            "trajectory_yaw_error": {
                "mean_rad": yaw_summary["mean_m"],
                "rmse_rad": yaw_summary["rmse_m"],
                "maximum_rad": yaw_summary["maximum_m"],
            },
            "final_pose_reference": final_reference(paths, position_transform, yaw_offset),
            "sources": {key: str(path.relative_to(ROOT)) for key, path in paths.items()},
            "source_sha256": {key: sha256(path) for key, path in paths.items()},
        }

    validation_labels = [label for label in runs if label.startswith("validation-")]
    report = {
        "schema_version": 1,
        "purpose": "Calibrated simulator-side position and yaw reference with held-out runs",
        "pairing": {
            "clock": "host monotonic clock",
            "maximum_sample_offset_s": MAXIMUM_PAIR_OFFSET_S,
            "selection": "nearest PhysX sample for each ROS map witness sample",
        },
        "calibration": {
            "source_run": str(args.calibration.resolve().relative_to(ROOT)),
            "position_model": "two-dimensional least-squares rigid transform",
            "position_rotation_rad": position_transform[0],
            "position_translation_m": [position_transform[1], position_transform[2]],
            "yaw_model": "constant circular offset",
            "yaw_offset_rad": yaw_offset,
        },
        "runs": runs,
        "held_out_pose_checks": {
            "passed": sum(
                runs[label]["final_pose_reference"]["within_pose_tolerance"]
                for label in validation_labels
            ),
            "total": len(validation_labels),
        },
        "held_out_task_arrival_agreement": {
            "passed": sum(
                runs[label]["final_pose_reference"]["agreement_with_task_arrival"]
                for label in validation_labels
            ),
            "total": len(validation_labels),
        },
        "limitations": [
            "ROS map poses calibrate both transforms, so this is not absolute independent ground truth.",
            "Held-out PhysX poses do not pass through ROS TF or odometry after calibration is frozen.",
            "All runs share one scene, start, goal, and configuration; they do not establish general reliability.",
            "Nearest-sample pairing can include motion during the recorded time offset.",
        ],
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    checks = report["held_out_pose_checks"]
    print(f"Wrote {output}: {checks['passed']}/{checks['total']} held-out pose checks")


if __name__ == "__main__":
    main()
