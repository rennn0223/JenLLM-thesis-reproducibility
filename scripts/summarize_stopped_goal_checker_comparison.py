"""Summarize same-run Nav2-terminal versus task-verification-v2 decisions."""

import argparse
import hashlib
import json
import math
import statistics
from pathlib import Path


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def physics_speed(event):
    velocity = event["velocity"]
    if not isinstance(velocity, list) or len(velocity) != 6:
        raise ValueError("PhysX velocity must contain three linear and three angular axes")
    linear = math.hypot(*velocity[:3])
    angular = math.sqrt(sum(item * item for item in velocity[3:]))
    return linear, angular


def physics_sample(event, terminal_time):
    linear, angular = physics_speed(event)
    return {
        "offset_s": event["monotonic_s"] - terminal_time,
        "linear_mps": linear,
        "angular_rad_s": angular,
    }


def summarize_episode(root, expected_status, expected_state, cancel):
    run_root = root / "episode" if cancel else root
    task_path = next((run_root / "batch/runs").glob("*/events.jsonl"))
    physics_path = run_root / "batch/episode-0000/scene-events.jsonl"
    readback_path = run_root / "batch/episode-0000/controller-goal-checker.json"
    result_path = run_root / "demo-result.json"
    events = read_jsonl(task_path)
    physics = [e for e in read_jsonl(physics_path) if e.get("kind") == "physics_pose"]
    terminals = [
        e for e in events if e.get("kind") == "ros_result" and e.get("status") == expected_status
    ]
    observations = [
        e
        for e in events
        if e.get("kind") == "task_verification_observation"
        and e.get("evidence", {}).get("nav2_status") == expected_status
    ]
    shadow_observations = [
        e
        for e in events
        if e.get("kind") == "task_verification_shadow_observation"
        and e.get("role") == "fresh_instantaneous_no_hold"
        and e.get("evidence", {}).get("nav2_status") == expected_status
    ]
    final = [e for e in observations if e.get("decision", {}).get("state") == expected_state]
    shadow_final = [
        e for e in shadow_observations if e.get("decision", {}).get("state") == expected_state
    ]
    if len(terminals) != 1 or not observations or not final or not shadow_final:
        raise RuntimeError(f"Incomplete terminal sequence in {root}")
    terminal, first, final, shadow_final = terminals[0], observations[0], final[-1], shadow_final[0]
    nearest = min(physics, key=lambda e: abs(e["monotonic_s"] - terminal["monotonic_s"]))
    sample_offset = abs(nearest["monotonic_s"] - terminal["monotonic_s"])
    if sample_offset > 0.35:
        raise RuntimeError(f"Nearest PhysX sample is {sample_offset:.6f}s away in {root}")
    linear, angular = physics_speed(nearest)
    before = max(
        (e for e in physics if e["monotonic_s"] <= terminal["monotonic_s"]),
        key=lambda e: e["monotonic_s"],
    )
    after = min(
        (e for e in physics if e["monotonic_s"] >= terminal["monotonic_s"]),
        key=lambda e: e["monotonic_s"],
    )
    result = json.loads(result_path.read_text())
    readback = json.loads(readback_path.read_text())
    if readback.get("profile") != "stopped_aligned" or readback.get("matched") is not True:
        raise RuntimeError(f"StoppedGoalChecker readback not verified in {root}")
    evidence = first["evidence"]
    direct_contract_consistent = first["decision"]["state"] == expected_state
    return {
        "run_id": result["evaluation"]["run_id"],
        "comparison_key": result["evaluation"]["comparison_key"],
        "direct_nav2_state": expected_state,
        "v2_state": result["state"],
        "v2_stop_verified": result["stop_verified"],
        "direct_contract_consistent_at_first_observation": direct_contract_consistent,
        "direct_premature_under_v2_contract": not direct_contract_consistent,
        "fresh_no_hold_state": shadow_final["decision"]["state"],
        "fresh_no_hold_confirmation_delay_s": shadow_final["monotonic_s"]
        - terminal["monotonic_s"],
        "additional_v2_confirmation_delay_s": final["monotonic_s"] - terminal["monotonic_s"],
        "additional_hold_delay_s": final["monotonic_s"] - shadow_final["monotonic_s"],
        "fresh_no_hold_evidence": shadow_final["evidence"],
        "first_observation_after_terminal_s": first["monotonic_s"] - terminal["monotonic_s"],
        "ros_linear_mps_at_first_observation": evidence.get("linear_mps"),
        "ros_angular_rad_s_at_first_observation": evidence.get("angular_rad_s"),
        "ros_motion_age_s_at_first_observation": evidence.get("motion_age_s"),
        "physics_linear_mps_near_terminal": linear,
        "physics_angular_rad_s_near_terminal": angular,
        "physics_sample_offset_s": sample_offset,
        "physics_sample_before_terminal": physics_sample(before, terminal["monotonic_s"]),
        "physics_sample_after_terminal": physics_sample(after, terminal["monotonic_s"]),
        "v2_unknown": result["state"] == "UNKNOWN",
        "controller_readback": readback["actual"],
        "sources": {
            "task_events": str(task_path),
            "physics_events": str(physics_path),
            "controller_readback": str(readback_path),
            "result": str(result_path),
        },
        "source_sha256": {
            "task_events": sha256(task_path),
            "physics_events": sha256(physics_path),
            "controller_readback": sha256(readback_path),
            "result": sha256(result_path),
        },
    }


def distribution(episodes, key):
    values = [episode[key] for episode in episodes]
    return {
        "mean": statistics.mean(values),
        "sample_standard_deviation": statistics.stdev(values) if len(values) >= 2 else None,
        "minimum": min(values),
        "maximum": max(values),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nominal", nargs="+", required=True, type=Path)
    parser.add_argument("--cancel", nargs="+", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    nominal = [summarize_episode(path, 4, "SUCCEEDED", False) for path in args.nominal]
    cancel = [summarize_episode(path, 5, "CANCELED", True) for path in args.cancel]
    keys = {episode["comparison_key"] for episode in nominal + cancel}
    if len(keys) != 1:
        raise RuntimeError(f"Expected one comparison key, found {keys}")
    report = {
        "schema_version": 2,
        "purpose": "Three-way same-run comparison of Nav2 terminal, fresh instantaneous task evidence, and v2 hold",
        "comparison_key": keys.pop(),
        "nominal": {
            "episode_count": len(nominal),
            "direct_nav2_success_count": sum(e["direct_nav2_state"] == "SUCCEEDED" for e in nominal),
            "v2_success_count": sum(e["v2_state"] == "SUCCEEDED" for e in nominal),
            "fresh_no_hold_success_count": sum(
                e["fresh_no_hold_state"] == "SUCCEEDED" for e in nominal
            ),
            "direct_premature_under_v2_contract_count": sum(
                e["direct_premature_under_v2_contract"] for e in nominal
            ),
            "v2_unknown_count": sum(e["v2_unknown"] for e in nominal),
            "additional_v2_confirmation_delay_s": distribution(
                nominal, "additional_v2_confirmation_delay_s"
            ),
            "fresh_no_hold_confirmation_delay_s": distribution(
                nominal, "fresh_no_hold_confirmation_delay_s"
            ),
            "additional_hold_delay_s": distribution(nominal, "additional_hold_delay_s"),
            "episodes": nominal,
        },
        "cancel": {
            "episode_count": len(cancel),
            "direct_nav2_canceled_count": sum(e["direct_nav2_state"] == "CANCELED" for e in cancel),
            "v2_canceled_count": sum(e["v2_state"] == "CANCELED" for e in cancel),
            "fresh_no_hold_canceled_count": sum(
                e["fresh_no_hold_state"] == "CANCELED" for e in cancel
            ),
            "direct_premature_under_v2_contract_count": sum(
                e["direct_premature_under_v2_contract"] for e in cancel
            ),
            "v2_unknown_count": sum(e["v2_unknown"] for e in cancel),
            "additional_v2_confirmation_delay_s": distribution(
                cancel, "additional_v2_confirmation_delay_s"
            ),
            "fresh_no_hold_confirmation_delay_s": distribution(
                cancel, "fresh_no_hold_confirmation_delay_s"
            ),
            "additional_hold_delay_s": distribution(cancel, "additional_hold_delay_s"),
            "episodes": cancel,
        },
        "limitations": [
            "Same-run shadow decisions avoid between-run trajectory confounding but share one execution.",
            "Three fixed-scene episodes per condition are not a general reliability estimate.",
            "The deterministic cancel entry does not evaluate language-model skill selection.",
            "StoppedGoalChecker does not govern cancellation or failure terminal handling.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Wrote {args.output}: {len(nominal)} nominal, {len(cancel)} cancel")


if __name__ == "__main__":
    main()
