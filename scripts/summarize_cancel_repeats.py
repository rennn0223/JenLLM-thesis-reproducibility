"""Aggregate fixed-trigger moving-cancellation pilot results."""

import argparse
import hashlib
import json
import statistics
from pathlib import Path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_roots", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    episodes = []
    comparison_keys = set()
    for root in args.run_roots:
        verification_path = root / "verification.json"
        verification = json.loads(verification_path.read_text())
        result = verification["mission_result"]
        comparison_keys.add(result["evaluation"]["comparison_key"])
        task_path = next((root / "episode/batch/runs").glob("*/events.jsonl"))
        physics_path = root / "episode/batch/episode-0000/scene-events.jsonl"
        episodes.append(
            {
                "run_id": result["evaluation"]["run_id"],
                "passed": verification["passed"],
                "state": result["state"],
                "stop_verified": result["stop_verified"],
                "elapsed_s": result["evaluation"]["elapsed_s"],
                "cancel_event_count": verification["cancel_event_count"],
                "cancel_response_count": verification["cancel_response_count"],
                "moving_at_nav2_canceled": verification["moving_at_nav2_canceled"],
                "cancel_response_latency_s": verification["cancel_response_latency_s"],
                "nav2_canceled_latency_s": verification["nav2_canceled_latency_s"],
                "stop_confirmation_latency_s": verification[
                    "stop_confirmation_latency_s"
                ],
                "first_canceled_evidence": verification[
                    "first_canceled_observation"
                ]["evidence"],
                "final_canceled_evidence": verification[
                    "final_canceled_observation"
                ]["evidence"],
                "source_sha256": {
                    "verification": sha256(verification_path),
                    "task_events": sha256(task_path),
                    "physics_events": sha256(physics_path),
                },
            }
        )
    if len(comparison_keys) != 1:
        raise RuntimeError(f"Expected one comparison key, found {comparison_keys}")

    def distribution(key: str) -> dict:
        values = [episode[key] for episode in episodes]
        return {
            "mean": statistics.mean(values),
            "sample_standard_deviation": (
                statistics.stdev(values) if len(values) >= 2 else None
            ),
            "minimum": min(values),
            "maximum": max(values),
        }

    pass_count = sum(episode["passed"] for episode in episodes)
    report = {
        "schema_version": 1,
        "purpose": "Fixed-trigger task-verification-v2 moving-cancellation repetition",
        "comparison_key": comparison_keys.pop(),
        "episode_count": len(episodes),
        "pass_count": pass_count,
        "moving_at_nav2_canceled_count": sum(
            episode["moving_at_nav2_canceled"] for episode in episodes
        ),
        "cancel_response_latency_s": distribution("cancel_response_latency_s"),
        "nav2_canceled_latency_s": distribution("nav2_canceled_latency_s"),
        "stop_confirmation_latency_s": distribution("stop_confirmation_latency_s"),
        "episodes": episodes,
        "limitations": [
            "Three fixed-scene pilots are not a general reliability estimate.",
            "The deterministic cancel entry does not evaluate language-model selection.",
            "PhysX motion pairing is reported separately for each episode.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Wrote {args.output}: {pass_count}/{len(episodes)} passed")


if __name__ == "__main__":
    main()
