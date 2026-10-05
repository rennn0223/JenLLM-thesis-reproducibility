"""Align episode truth and decision events offline; never provide schedules to the Agent."""

import argparse
import json
from pathlib import Path

from jenllm.pilot import read_samples


def analyze(batch, output):
    ledger = json.loads((batch / "batch.json").read_text())
    rows = []
    for job in ledger["jobs"]:
        if len(job.get("run_paths", [])) != 1:
            continue
        run = batch / job["run_paths"][0]
        events = read_samples(run / "events.jsonl")
        started = next(e["monotonic_s"] for e in events if e["kind"] == "mission_started")
        scene = read_samples(batch / f"episode-{job['index']:04d}" / "scene-events.jsonl")
        removed = next((e["monotonic_s"] for e in scene if e["kind"] == "gate_removed"), None)
        state = json.loads((run / "mission-state.json").read_text())
        rows.append(
            {
                "index": job["index"],
                "case": job.get("case"),
                "policy": job["policy"],
                "run_id": run.name,
                "state": state["state"],
                "gate_removed_s": removed - started if removed else None,
                "elapsed_s": state["elapsed_s"],
                "path_queries": [
                    {
                        "t_s": e["monotonic_s"] - started,
                        "status": e["evidence"]["status"],
                        "healthy": e["evidence"]["value"].get("healthy"),
                        "endpoint_error_m": e["evidence"]["value"].get("endpoint_error_m"),
                        "error_code": e["evidence"]["value"].get("error_code"),
                    }
                    for e in events
                    if e["kind"] == "evidence_acquired" and e["evidence"]["kind"] == "path"
                ],
                "decisions": [
                    {"t_s": e["monotonic_s"] - started, "action": e["decision"]["action"]}
                    for e in events
                    if e["kind"] == "recovery_decision" and e["decision"]["action"] != "query"
                ],
                "wait_windows": [
                    e for e in events if e["kind"] in ("path_wait_started", "path_wait_finished")
                ],
            }
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        json.dump(rows, stream, indent=2)
        stream.write("\n")
    print(f"Analyzed {len(rows)} episodes: {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    analyze(args.batch, args.output)
