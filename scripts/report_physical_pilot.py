"""Report every planned pilot episode; do not silently exclude platform failures."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

from jenllm.evaluation import evaluate
from jenllm.pilot import read_samples


def report(root, output):
    ledger = json.loads((root / "batch.json").read_text())
    rows = []
    reasons = []
    completed = {r["index"]: r for r in ledger["jobs"]}
    for index, planned in enumerate(ledger["planned_jobs"]):
        job = completed.get(index, {})
        episode = root / f"episode-{index:04d}"
        paths = job.get("run_paths", [])
        score = evaluate(root / paths[0]) if len(paths) == 1 else {}
        result = (
            json.loads((root / paths[0] / "mission-state.json").read_text())
            if len(paths) == 1 and (root / paths[0] / "mission-state.json").exists()
            else {}
        )
        events = read_samples(root / paths[0] / "events.jsonl") if len(paths) == 1 else []
        scene = read_samples(episode / "scene-events.jsonl")
        removed = next((e for e in scene if e["kind"] == "gate_removed"), None)
        ended = next((e for e in events if e["kind"] == "mission_finished"), None)
        row = {
            "index": index,
            "block": planned["block"],
            "case": planned["case"],
            "policy": planned["policy"],
            "execution": job.get("state", "NOT_RUN"),
            "run_id": Path(paths[0]).name if len(paths) == 1 else None,
            "sensor_qualified": job.get("sensor_qualified", False),
            "startup_attempts": job.get(
                "startup_attempts", len(list(episode.glob("nav2-start-*.json")))
            ),
            "clearance_verified": job.get("clearance_verified"),
            "mission_state": score.get("state"),
            "success": score.get("autonomous_success", False),
            "stop_verified": result.get("current_task", {}).get("stop_verified", False),
            "elapsed_s": score.get("elapsed_s"),
            "path_wait_s": result.get("recovery_wait_elapsed_s", 0),
            "path_wait_results": [e["result"] for e in events if e["kind"] == "path_wait_finished"],
            "invalid_model_decisions": sum(e["kind"] == "recovery_model_invalid" for e in events),
            "model_calls": score.get("model_calls"),
            "diagnostic_calls": score.get("diagnostic_calls"),
            "retries": sum(
                e["kind"] == "recovery_executed" and e.get("action") == "retry" for e in events
            ),
            "finished_before_removal": bool(
                removed and ended and ended["monotonic_s"] < removed["monotonic_s"]
            ),
            "errors": score.get("errors", []),
            "platform_error": job.get("reason"),
        }
        rows.append(row)
        for e in events:
            if e["kind"] == "recovery_decision" and e["decision"]["action"] != "query":
                reasons.append(
                    {
                        "index": index,
                        "case": planned["case"],
                        "policy": planned["policy"],
                        "decision": e["decision"],
                        "monotonic_s": e["monotonic_s"],
                        "gate_removed_at": removed["monotonic_s"] if removed else None,
                        "cause_accuracy": "not_scored; text is not causal proof",
                    }
                )
    groups = defaultdict(list)
    for row in rows:
        groups[(row["case"], row["policy"])].append(row)
    summary = []
    for (case, policy), items in sorted(groups.items()):
        times = [r["elapsed_s"] for r in items if r["elapsed_s"] is not None]
        summary.append(
            {
                "case": case,
                "policy": policy,
                "planned": len(items),
                "finished": sum(r["execution"] == "FINISHED" for r in items),
                "successes": sum(r["success"] for r in items),
                "stops_verified": sum(r["stop_verified"] for r in items),
                "sensor_qualified": sum(r["sensor_qualified"] for r in items),
                "startup_restarts": sum(max(0, r["startup_attempts"] - 1) for r in items),
                "mean_elapsed_s": sum(times) / len(times) if times else None,
                "model_calls": sum(r["model_calls"] or 0 for r in items),
                "diagnostics": sum(r["diagnostic_calls"] or 0 for r in items),
                "retries": sum(r["retries"] for r in items),
                "path_wait_s": sum(r["path_wait_s"] for r in items),
                "invalid_model_decisions": sum(r["invalid_model_decisions"] for r in items),
            }
        )
    output.mkdir(parents=True, exist_ok=False)
    (output / "report.json").write_text(
        json.dumps(
            {
                "batch_state": ledger["state"],
                "planned": len(rows),
                "groups": summary,
                "episodes": rows,
            },
            indent=2,
        )
        + "\n"
    )
    (output / "model-reasons.json").write_text(json.dumps(reasons, indent=2) + "\n")
    with (output / "episodes.csv").open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    lines = [
        "# Physical gate pilot results",
        "",
        "Engineering pilot; repetition counts are listed below. No significance or general reliability claim.",
        "",
        "| Case | Policy | Finished/planned | Success | Stop verified | Mean seconds | Model calls | Diagnostics |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for g in summary:
        seconds = "n/a" if g["mean_elapsed_s"] is None else f"{g['mean_elapsed_s']:.2f}"
        lines.append(
            f"| {g['case']} | {g['policy']} | {g['finished']}/{g['planned']} | {g['successes']} | {g['stops_verified']} | {seconds} | {g['model_calls']} | {g['diagnostics']} |"
        )
    lines += [
        "",
        "All planned episodes remain in the denominator. Warmup is recorded separately and excluded from mission cost.",
        "A stopped NEEDS_HELP episode is not a successful navigation. Model reason accuracy is not inferred from keywords.",
    ]
    (output / "README.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report(Path(args.batch), Path(args.output))
