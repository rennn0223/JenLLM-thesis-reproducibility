"""Aggregate fixed-condition task-verification pilot summaries."""

import argparse
import hashlib
import json
import statistics
from pathlib import Path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("summaries", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    inputs = [(path, json.loads(path.read_text())) for path in args.summaries]
    comparison_keys = {data["comparison_key"] for _, data in inputs}
    if len(comparison_keys) != 1:
        raise RuntimeError(f"Expected one comparison key, found {comparison_keys}")
    elapsed = [data["elapsed_s"] for _, data in inputs]
    episodes = []
    for path, data in inputs:
        final = data["observations"][-1]
        episodes.append(
            {
                "run_id": data["run_id"],
                "state": data["state"],
                "stop_verified": data["stop_verified"],
                "elapsed_s": data["elapsed_s"],
                "attempts": data["attempts"],
                "model_calls": data["model_calls"],
                "final_task_evidence": final["task_evidence"],
                "final_task_decision": final["task_decision"],
                "summary_path": str(path),
                "summary_sha256": sha256(path),
            }
        )
    successes = sum(
        item["state"] == "SUCCEEDED" and item["stop_verified"] for item in episodes
    )
    report = {
        "schema_version": 1,
        "purpose": "Fixed-condition task-verification-v2 engineering repetition",
        "comparison_key": comparison_keys.pop(),
        "episode_count": len(episodes),
        "success_count": successes,
        "success_fraction": successes / len(episodes),
        "elapsed_s": {
            "mean": statistics.mean(elapsed),
            "sample_standard_deviation": (
                statistics.stdev(elapsed) if len(elapsed) >= 2 else None
            ),
            "minimum": min(elapsed),
            "maximum": max(elapsed),
        },
        "episodes": episodes,
        "limitations": [
            "This small engineering repetition is not a general reliability estimate.",
            "All episodes use one fixed scene, start, goal, and navigation configuration.",
            "The fixed minimal demo makes no language-model call.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Wrote {args.output}: {successes}/{len(episodes)} succeeded")


if __name__ == "__main__":
    main()
