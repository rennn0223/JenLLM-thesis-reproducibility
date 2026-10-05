"""Cross-check ROS task observations against Isaac Sim PhysX rigid-body motion."""

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "docs/evidence/thesis-v1-validation/verifier-cases.json"
OUTPUT = ROOT / "docs/evidence/thesis-v1-validation/physics-motion-reference.json"

RUNS = {
    "nominal-1": ROOT / "runs/thesis-v1-nominal-01",
    "nominal-2": ROOT / "runs/thesis-v1-nominal-02",
    "nominal-3": ROOT / "runs/thesis-v1-nominal-03",
    "cancel": ROOT / "runs/task-verification-live-20261001-cancel-fixed",
}


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run_key(case_id):
    return "-".join(case_id.split("-")[:2]) if case_id.startswith("nominal-") else "cancel"


def event_path(run_dir):
    paths = list((run_dir / "batch/runs").glob("*/events.jsonl"))
    if len(paths) != 1:
        raise RuntimeError(f"Expected one events.jsonl under {run_dir}, found {paths}")
    return paths[0]


def speed(velocity):
    return math.hypot(*velocity[:3]), math.sqrt(sum(item * item for item in velocity[3:]))


def sampled_stop_hold(
    events, selected, thresholds, task_monotonic_s=None, maximum_gap_s=0.75
):
    """Measure the consecutive low-speed sample window containing selected."""

    def is_low_speed(event):
        linear_mps, angular_rad_s = speed(event["velocity"])
        return (
            linear_mps <= thresholds["stop_speed_mps"]
            and angular_rad_s <= thresholds["stop_angular_rad_s"]
        )

    selected_index = events.index(selected)
    task_monotonic_s = (
        selected["monotonic_s"] if task_monotonic_s is None else task_monotonic_s
    )
    if not is_low_speed(selected):
        return {
            "sample_count": 0,
            "duration_s": 0.0,
            "maximum_gap_s": None,
            "brackets_task_event": False,
            "verified": False,
        }
    start = end = selected_index
    while start > 0:
        gap = events[start]["monotonic_s"] - events[start - 1]["monotonic_s"]
        if gap > maximum_gap_s or not is_low_speed(events[start - 1]):
            break
        start -= 1
    while end + 1 < len(events):
        gap = events[end + 1]["monotonic_s"] - events[end]["monotonic_s"]
        if gap > maximum_gap_s or not is_low_speed(events[end + 1]):
            break
        end += 1
    low_speed = events[start : end + 1]
    gaps = [
        later["monotonic_s"] - earlier["monotonic_s"]
        for earlier, later in zip(low_speed, low_speed[1:])
    ]
    duration = (
        low_speed[-1]["monotonic_s"] - low_speed[0]["monotonic_s"]
        if len(low_speed) >= 2
        else 0.0
    )
    max_gap = max(gaps, default=None)
    brackets_task_event = (
        low_speed[0]["monotonic_s"]
        <= task_monotonic_s
        <= low_speed[-1]["monotonic_s"]
    )
    verified = (
        duration >= thresholds["stop_hold_s"]
        and max_gap is not None
        and max_gap <= maximum_gap_s
        and brackets_task_event
    )
    return {
        "sample_count": len(low_speed),
        "duration_s": duration,
        "maximum_gap_s": max_gap,
        "brackets_task_event": brackets_task_event,
        "verified": verified,
    }


def main():
    study = json.loads(CASES.read_text())
    thresholds = study["thresholds"]
    results = []
    for case in study["cases"]:
        key = run_key(case["case_id"])
        run_dir = RUNS[key]
        task_events = [
            event
            for event in read_jsonl(event_path(run_dir))
            if event.get("kind") == "task_verification_observation"
            and event.get("evidence") == case["evidence"]
        ]
        if len(task_events) != 1:
            raise RuntimeError(f"Expected one task event for {case['case_id']}, found {len(task_events)}")
        physics_path = run_dir / "batch/episode-0000/scene-events.jsonl"
        physics_events = [
            event for event in read_jsonl(physics_path) if event.get("kind") == "physics_pose"
        ]
        task_event = task_events[0]
        physics_event = min(
            physics_events,
            key=lambda event: abs(event["monotonic_s"] - task_event["monotonic_s"]),
        )
        offset = abs(physics_event["monotonic_s"] - task_event["monotonic_s"])
        if offset > 0.35:
            raise RuntimeError(f"PhysX sample too far from {case['case_id']}: {offset:.6f}s")
        linear_mps, angular_rad_s = speed(physics_event["velocity"])
        physics_stopped = (
            linear_mps <= thresholds["stop_speed_mps"]
            and angular_rad_s <= thresholds["stop_angular_rad_s"]
        )
        hold = sampled_stop_hold(
            physics_events,
            physics_event,
            thresholds,
            task_event["monotonic_s"],
        )
        results.append(
            {
                "case_id": case["case_id"],
                "task_event_monotonic_s": task_event["monotonic_s"],
                "physics_event_monotonic_s": physics_event["monotonic_s"],
                "sample_offset_s": offset,
                "physics_linear_mps": linear_mps,
                "physics_angular_rad_s": angular_rad_s,
                "physics_stopped": physics_stopped,
                "physics_sampled_stop_hold": hold,
                "ros_reference_stopped": case["reference_stopped"],
                "agreement": physics_stopped == case["reference_stopped"],
                "physics_source": str(physics_path.relative_to(ROOT)),
                "body": physics_event["body"],
            }
        )
    report = {
        "schema_version": 1,
        "study_id": study["study_id"],
        "purpose": "Independent motion-only cross-check using Isaac Sim PhysX rigid-body data",
        "thresholds": {
            "linear_mps": thresholds["stop_speed_mps"],
            "angular_rad_s": thresholds["stop_angular_rad_s"],
            "maximum_sample_offset_s": 0.35,
            "sampled_stop_hold_s": thresholds["stop_hold_s"],
            "maximum_physics_sample_gap_s": 0.75,
        },
        "case_count": len(results),
        "agreement_count": sum(item["agreement"] for item in results),
        "limitations": [
            "PhysX samples independently cross-check motion only, not the complete task state.",
            "Stop hold is a sampled low-motion window; it does not prove unobserved motion between PhysX samples.",
            "Task-state and arrival labels remain ROS-contract labels and are not independent ground truth.",
        ],
        "cases": results,
    }
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}: {report['agreement_count']}/{len(results)} agree")


if __name__ == "__main__":
    main()
