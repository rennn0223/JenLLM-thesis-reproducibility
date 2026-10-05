"""Compute terminal-to-confirmation latencies from frozen task event logs."""

import argparse
import hashlib
import json
import statistics
from pathlib import Path


def load_events(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def one(events, path, final_state, cancel=False):
    result = next(event for event in events if event.get("kind") == "ros_result")
    observations = [
        event
        for event in events
        if event.get("kind") == "task_verification_observation"
    ]
    first_terminal = next(
        event for event in observations if event.get("evidence", {}).get("nav2_status") in {4, 5, 6}
    )
    final = next(
        event
        for event in observations
        if event.get("decision", {}).get("state") == final_state
    )
    row = {
        "run_id": result["run_id"],
        "source_path": str(path),
        "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "ros_result_to_final_s": final["monotonic_s"] - result["monotonic_s"],
        "first_terminal_observation_to_final_s": (
            final["monotonic_s"] - first_terminal["monotonic_s"]
        ),
    }
    if cancel:
        requested = next(event for event in events if event.get("kind") == "cancel_requested")
        row.update(
            {
                "cancel_request_to_first_terminal_observation_s": (
                    first_terminal["monotonic_s"] - requested["monotonic_s"]
                ),
                "cancel_request_to_final_s": final["monotonic_s"] - requested["monotonic_s"],
            }
        )
    return row


def distribution(rows, key):
    values = [row[key] for row in rows]
    return {
        "mean": statistics.mean(values),
        "minimum": min(values),
        "maximum": max(values),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--normal", nargs="+", type=Path, required=True)
    parser.add_argument("--cancel", nargs="+", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    normal = [one(load_events(path), path, "SUCCEEDED") for path in args.normal]
    cancel = [one(load_events(path), path, "CANCELED", cancel=True) for path in args.cancel]
    report = {
        "schema_version": 1,
        "clock": "host monotonic seconds recorded in each event",
        "normal": {
            "episodes": normal,
            "ros_result_to_final_s": distribution(normal, "ros_result_to_final_s"),
        },
        "cancel": {
            "episodes": cancel,
            "cancel_request_to_final_s": distribution(cancel, "cancel_request_to_final_s"),
            "first_terminal_observation_to_final_s": distribution(
                cancel, "first_terminal_observation_to_final_s"
            ),
            "ros_result_to_final_s": distribution(cancel, "ros_result_to_final_s"),
        },
        "definitions": {
            "ros_result": "the ros_result callback event",
            "first_terminal_observation": "the first verifier observation containing a Nav2 terminal status",
            "final": "the first verifier observation whose decision is SUCCEEDED or CANCELED",
        },
        "evidence_boundary": "Offline timing analysis of six existing runs; no model, ROS, simulator, or vehicle execution.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"output": str(args.output), "normal": report["normal"], "cancel": report["cancel"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
