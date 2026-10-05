"""Summarize one live task-verification run with simulator-side motion evidence."""

import argparse
import hashlib
import json
import tomllib
from pathlib import Path

from analyze_physics_reference import read_jsonl, sampled_stop_hold, speed


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    run_root = args.run_root.resolve()
    task_paths = list((run_root / "batch/runs").glob("*/events.jsonl"))
    if len(task_paths) != 1:
        raise RuntimeError(f"Expected one task event log, found {task_paths}")
    task_path = task_paths[0]
    physics_path = run_root / "batch/episode-0000/scene-events.jsonl"
    result_path = run_root / "demo-result.json"
    navigation_path = run_root / "batch/inputs/navigation.toml"

    navigation = tomllib.loads(navigation_path.read_text())
    thresholds = {
        key: navigation[key]
        for key in ("stop_speed_mps", "stop_angular_rad_s", "stop_hold_s")
    }
    task_events = [
        event
        for event in read_jsonl(task_path)
        if event.get("kind") == "task_verification_observation"
    ]
    physics_events = [
        event
        for event in read_jsonl(physics_path)
        if event.get("kind") == "physics_pose"
    ]
    observations = []
    for task_event in task_events:
        physics_event = min(
            physics_events,
            key=lambda event: abs(event["monotonic_s"] - task_event["monotonic_s"]),
        )
        offset_s = abs(physics_event["monotonic_s"] - task_event["monotonic_s"])
        if offset_s > 0.35:
            raise RuntimeError(f"Nearest PhysX sample is {offset_s:.6f}s away")
        linear_mps, angular_rad_s = speed(physics_event["velocity"])
        observations.append(
            {
                "task_monotonic_s": task_event["monotonic_s"],
                "task_evidence": task_event["evidence"],
                "task_decision": task_event["decision"],
                "physics_sample_monotonic_s": physics_event["monotonic_s"],
                "physics_sample_offset_s": offset_s,
                "physics_linear_mps": linear_mps,
                "physics_angular_rad_s": angular_rad_s,
                "physics_sampled_stop_hold": sampled_stop_hold(
                    physics_events,
                    physics_event,
                    thresholds,
                    task_event["monotonic_s"],
                ),
            }
        )

    result = json.loads(result_path.read_text())
    report = {
        "schema_version": 1,
        "purpose": "Online task-verification-v2 pilot with sampled simulator-side motion reference",
        "run_id": result["evaluation"]["run_id"],
        "runner_exit_code": result["runner_exit_code"],
        "state": result["state"],
        "stop_verified": result["stop_verified"],
        "elapsed_s": result["evaluation"]["elapsed_s"],
        "attempts": result["evaluation"]["attempts"],
        "model_calls": result["evaluation"]["model_calls"],
        "autonomous_success": result["evaluation"]["autonomous_success"],
        "comparison_key": result["evaluation"]["comparison_key"],
        "thresholds": thresholds,
        "observations": observations,
        "sources": {
            "task_events": str(task_path.relative_to(run_root)),
            "physics_events": str(physics_path.relative_to(run_root)),
            "navigation_config": str(navigation_path.relative_to(run_root)),
            "result": str(result_path.relative_to(run_root)),
        },
        "source_sha256": {
            "task_events": sha256(task_path),
            "physics_events": sha256(physics_path),
            "navigation_config": sha256(navigation_path),
            "result": sha256(result_path),
        },
        "limitations": [
            "This is one fixed-goal pilot and is not a reliability estimate.",
            "The fixed minimal demo makes no language-model call.",
            "PhysX samples cross-check motion only, not independent goal arrival.",
            "The sampled stop window cannot exclude motion between samples.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Wrote {args.output}: {len(observations)} task observations")


if __name__ == "__main__":
    main()
