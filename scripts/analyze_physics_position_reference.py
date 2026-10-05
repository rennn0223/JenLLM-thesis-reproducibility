"""Calibrate a PhysX-to-map position reference and test it on held-out runs."""

from __future__ import annotations

import hashlib
import json
import math
import tomllib
from pathlib import Path

from jenllm.pose_reference import (
    apply_rigid_transform_2d,
    fit_rigid_transform_2d,
    position_errors,
    summarize_errors,
)

ROOT = Path(__file__).resolve().parents[1]
RUNS = {
    "calibration": ROOT / "runs/task-verification-v2-repeat-20261001-1",
    "validation-1": ROOT / "runs/task-verification-v2-repeat-20261001-2",
    "validation-2": ROOT / "runs/task-verification-v2-repeat-20261001-3",
}
OUTPUT = ROOT / "docs/evidence/task-verification-v2-repeats/physics-position-reference.json"
MAXIMUM_PAIR_OFFSET_S = 0.35


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_paths(run_root: Path) -> dict[str, Path]:
    task_paths = list((run_root / "batch/runs").glob("*/events.jsonl"))
    if len(task_paths) != 1:
        raise RuntimeError(f"Expected one task event log under {run_root}")
    return {
        "witness": run_root / "batch/episode-0000/witness.jsonl",
        "physics": run_root / "batch/episode-0000/scene-events.jsonl",
        "task": task_paths[0],
        "navigation": run_root / "batch/inputs/navigation.toml",
    }


def paired_positions(paths: dict[str, Path]) -> list[dict]:
    witness = [event for event in read_jsonl(paths["witness"]) if "pose" in event]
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
                    "ros_map_xy": [ros_event["pose"]["x"], ros_event["pose"]["y"]],
                    "sample_offset_s": offset,
                }
            )
    if len(pairs) < 2:
        raise RuntimeError(f"Insufficient synchronized pairs: {len(pairs)}")
    return pairs


def final_reference(paths: dict[str, Path], transform) -> dict:
    task_events = [
        event
        for event in read_jsonl(paths["task"])
        if event.get("kind") == "task_verification_observation"
    ]
    successful = [event for event in task_events if event["decision"]["state"] == "SUCCEEDED"]
    if len(successful) != 1:
        raise RuntimeError(f"Expected one successful verification event, found {len(successful)}")
    task_event = successful[0]
    physics = [
        event
        for event in read_jsonl(paths["physics"])
        if event.get("kind") == "physics_pose"
    ]
    physics_event = min(
        physics,
        key=lambda event: abs(event["monotonic_s"] - task_event["monotonic_s"]),
    )
    offset = abs(physics_event["monotonic_s"] - task_event["monotonic_s"])
    if offset > MAXIMUM_PAIR_OFFSET_S:
        raise RuntimeError(f"Final PhysX sample is {offset:.6f}s away")
    navigation = tomllib.loads(paths["navigation"].read_text())
    goal = navigation["goals"]["demo_goal"]
    transformed = apply_rigid_transform_2d(tuple(physics_event["position"][:2]), transform)
    return {
        "task_event_monotonic_s": task_event["monotonic_s"],
        "physics_event_monotonic_s": physics_event["monotonic_s"],
        "sample_offset_s": offset,
        "physics_world_xy": physics_event["position"][:2],
        "calibrated_map_xy": transformed,
        "goal_map_xy": [goal["x"], goal["y"]],
        "goal_distance_m": math.dist(transformed, (goal["x"], goal["y"])),
        "position_tolerance_m": navigation["position_tolerance_m"],
        "within_position_tolerance": math.dist(transformed, (goal["x"], goal["y"]))
        <= navigation["position_tolerance_m"],
    }


def main() -> None:
    inputs = {label: source_paths(path) for label, path in RUNS.items()}
    calibration_pairs = paired_positions(inputs["calibration"])
    transform = fit_rigid_transform_2d(
        [tuple(pair["physics_xy"]) for pair in calibration_pairs],
        [tuple(pair["ros_map_xy"]) for pair in calibration_pairs],
    )
    runs = {}
    for label, paths in inputs.items():
        pairs = paired_positions(paths)
        errors = position_errors(
            [tuple(pair["physics_xy"]) for pair in pairs],
            [tuple(pair["ros_map_xy"]) for pair in pairs],
            transform,
        )
        runs[label] = {
            "role": "calibration" if label == "calibration" else "held-out validation",
            "pair_count": len(pairs),
            "sample_offset_s": {
                "minimum": min(pair["sample_offset_s"] for pair in pairs),
                "maximum": max(pair["sample_offset_s"] for pair in pairs),
            },
            "trajectory_position_error": summarize_errors(errors),
            "final_position_reference": final_reference(paths, transform),
            "sources": {key: str(path.relative_to(ROOT)) for key, path in paths.items()},
            "source_sha256": {key: sha256(path) for key, path in paths.items()},
        }
    report = {
        "schema_version": 1,
        "purpose": "Calibrated simulator-side position reference with held-out validation runs",
        "pairing": {
            "clock": "host monotonic clock",
            "maximum_sample_offset_s": MAXIMUM_PAIR_OFFSET_S,
            "selection": "nearest PhysX sample for each ROS map witness sample",
        },
        "calibration": {
            "source_run": "task-verification-v2-repeat-20261001-1",
            "model": "two-dimensional least-squares rigid transform",
            "rotation_rad": transform[0],
            "rotation_deg": math.degrees(transform[0]),
            "translation_m": [transform[1], transform[2]],
        },
        "runs": runs,
        "held_out_arrival_checks": {
            "passed": sum(
                runs[label]["final_position_reference"]["within_position_tolerance"]
                for label in ("validation-1", "validation-2")
            ),
            "total": 2,
        },
        "limitations": [
            "ROS map positions are used to calibrate the coordinate transform, so this is not an absolute independent ground truth.",
            "Held-out PhysX positions do not pass through ROS TF or odometry after the transform has been frozen.",
            "The fixed transform approximates the chassis_link-to-base_link relationship and does not validate orientation.",
            "The two held-out runs share one scene, start, goal, and software configuration; they do not establish general reliability.",
            "Nearest-sample pairing can include motion during the recorded time offset.",
        ],
    }
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}: {report['held_out_arrival_checks']['passed']}/2")


if __name__ == "__main__":
    main()
