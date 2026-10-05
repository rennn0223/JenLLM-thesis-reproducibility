"""Offline mission scoring. Missing records never become successful episodes."""

import csv
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path


def read_json(path):
    return json.loads(path.read_text())


def evaluate(run_path):
    try:
        return _evaluate(run_path)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as error:
        # A corrupt episode remains visible; it must not abort or disappear from a report.
        root = Path(run_path)
        metadata = {}
        for name in ("manifest.json", "mission.json"):
            try:
                value = read_json(root / name)
                metadata[name] = value if isinstance(value, dict) else {}
            except (OSError, ValueError):
                metadata[name] = {}
        manifest, spec = metadata["manifest.json"], metadata["mission.json"]
        return {
            "schema_version": 1,
            "scope": "whole_mission",
            "run_id": root.name,
            "backend": manifest.get("backend"),
            "policy": spec.get("policy"),
            "model_digest": manifest.get("model_digest"),
            "mission_name": spec.get("name"),
            "comparison_key": "invalid-record",
            "state": "INVALID",
            "autonomous_success": False,
            "completed_visits": None,
            "required_visits": len(spec["goals"]) if isinstance(spec.get("goals"), list) else None,
            "elapsed_s": None,
            "within_deadline": False,
            "attempts": None,
            "model_calls": None,
            "input_tokens": None,
            "output_tokens": None,
            "model_elapsed_s": None,
            "diagnostic_calls": None,
            "recovery_actions": None,
            "invalid_recoveries": None,
            "errors": ["invalid_record:" + type(error).__name__],
            "reason": "Record incomplete or malformed; inspect original files",
        }


def _evaluate(run_path):
    root = Path(run_path)
    manifest = read_json(root / "manifest.json")
    spec = read_json(root / "mission.json")
    events = []
    errors = []
    source = root / "events.jsonl"
    if source.exists():
        for line in source.read_text().splitlines():
            try:
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError("Event is not an object")
                events.append(record)
            except (json.JSONDecodeError, ValueError):
                errors.append("truncated_event")
    sequences = [e.get("sequence") for e in events]
    if sequences != list(range(1, len(events) + 1)):
        errors.append("event_sequence_gap")
    if any(e.get("run_id") != manifest["run_id"] for e in events):
        errors.append("run_id_mismatch")
    started = [e for e in events if e.get("kind") == "mission_started"]
    if len(started) != 1 or started[0].get("spec") != spec:
        errors.append("mission_contract_mismatch")
    if manifest.get("backend") not in {"mock", "nav2"}:
        errors.append("unsupported_backend")
    finished = [e for e in events if e.get("kind") == "mission_finished"]
    result = finished[-1].get("result", {}) if len(finished) == 1 else {}
    if not result:
        errors.append("missing_or_duplicate_finish")
    attempts = [e for e in events if e.get("kind") == "mission_attempt"]
    completed = set()
    used_goals = set()
    for event in attempts:
        task = event.get("task", {})
        visit = event.get("visit_id")
        if type(visit) is not int or not 0 <= visit < len(spec["goals"]):
            errors.append("invalid_visit")
            continue
        if (
            task.get("goal") == spec["goals"][visit]
            and task.get("state") == "SUCCEEDED"
            and task.get("stop_verified") is True
            and task.get("timed_out") is False
        ):
            uuid = task.get("goal_id")
            if not uuid or uuid in used_goals:
                errors.append("reused_or_missing_goal_uuid")
                continue
            if manifest.get("backend") == "nav2":
                terminals = [
                    e
                    for e in events
                    if e.get("kind") == "ros_result"
                    and e.get("goal_id") == uuid
                    and e.get("status") == 4
                    and e.get("sequence", 0) < event["sequence"]
                ]
                arrival = [
                    e
                    for e in events
                    if e.get("kind") == "arrival_evidence"
                    and e.get("goal_id") == uuid
                    and e.get("sequence", 0) < event["sequence"]
                ]
                stopped = [
                    e
                    for e in events
                    if e.get("kind") == "stop_evidence"
                    and e.get("goal_id") == uuid
                    and e.get("sequence", 0) < event["sequence"]
                ]
                config = manifest.get("config", {})

                def within(value, limit):
                    return (
                        type(value) in (int, float)
                        and type(limit) in (int, float)
                        and math.isfinite(value)
                        and 0 <= value <= limit
                    )

                arrival = [
                    e
                    for e in arrival
                    if within(e.get("distance_m"), config.get("position_tolerance_m"))
                    and within(e.get("yaw_error_rad"), config.get("yaw_tolerance_rad"))
                ]
                stopped = [
                    e
                    for e in stopped
                    if isinstance(e.get("velocity"), dict)
                    and within(e["velocity"].get("linear_mps"), config.get("stop_speed_mps"))
                    and within(e["velocity"].get("angular_rad_s"), config.get("stop_angular_rad_s"))
                    and within(e.get("receipt_age_s"), config.get("observation_max_age_s"))
                    and within(config.get("stop_hold_s"), e.get("held_s"))
                ]
                if not terminals or not arrival or not stopped:
                    errors.append("missing_ros_arrival_or_stop_evidence")
                    continue
            used_goals.add(uuid)
            completed.add(visit)
    elapsed = result.get("elapsed_s")
    if len(started) == 1 and len(finished) == 1:
        accepted = [e for e in events if e.get("kind") == "mission_accepted"]
        entry_time = (
            accepted[0]["accepted_monotonic_s"] if len(accepted) == 1 else started[0]["monotonic_s"]
        )
        recorded_elapsed = finished[0]["monotonic_s"] - entry_time
    else:
        recorded_elapsed = None
    within_deadline = (
        type(elapsed) in (float, int)
        and math.isfinite(elapsed)
        and 0 <= elapsed <= spec["deadline_s"]
        and recorded_elapsed is not None
        and 0 <= recorded_elapsed <= spec["deadline_s"]
    )
    all_visits = len(completed) == len(spec["goals"])
    success = not errors and result.get("state") == "SUCCEEDED" and all_visits and within_deadline
    usage_path = root / "llm_usage.jsonl"
    usage = (
        [json.loads(x) for x in usage_path.read_text().splitlines()] if usage_path.exists() else []
    )

    def sum_known(key):
        return (
            sum(x[key] for x in usage)
            if usage and all(x.get(key) is not None for x in usage)
            else None
        )

    return {
        "schema_version": 1,
        "scope": "whole_mission",
        "run_id": manifest["run_id"],
        "backend": manifest.get("backend"),
        "policy": spec["policy"],
        "model_digest": manifest.get("model_digest"),
        "mission_name": spec["name"],
        "comparison_key": hashlib.sha256(
            json.dumps(
                {
                    "mission": {k: v for k, v in spec.items() if k != "policy"},
                    "config": manifest.get("config"),
                    "assets": manifest.get("assets"),
                    "source": manifest.get("source_sha256"),
                    "scenario": manifest.get("scenario"),
                },
                sort_keys=True,
            ).encode()
        ).hexdigest(),
        "state": result.get("state", "INCOMPLETE"),
        "autonomous_success": bool(success),
        "completed_visits": len(completed),
        "required_visits": len(spec["goals"]),
        "elapsed_s": elapsed,
        "within_deadline": within_deadline,
        "attempts": len(attempts),
        "model_calls": len(usage),
        "input_tokens": sum_known("input_tokens"),
        "output_tokens": sum_known("output_tokens"),
        "model_elapsed_s": sum_known("elapsed_s"),
        "diagnostic_calls": sum(e.get("kind") == "evidence_acquired" for e in events),
        "recovery_actions": sum(e.get("kind") == "recovery_executed" for e in events),
        "invalid_recoveries": sum(e.get("kind") == "recovery_rejected" for e in events),
        "errors": sorted(set(errors)),
        "reason": result.get("reason"),
    }


def report(run_paths, output, extra_episodes=()):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    episodes = [evaluate(path) for path in run_paths] + list(extra_episodes)
    if not episodes:
        raise ValueError("No mission runs selected")
    with (output / "episodes.csv").open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(episodes[0]))
        writer.writeheader()
        writer.writerows(episodes)
    groups = defaultdict(list)
    for item in episodes:
        # Separate hardware/backend, model and mission. No pooled mock/ROS success rate.
        groups[
            (item["backend"], item["policy"], item["model_digest"], item["comparison_key"])
        ].append(item)
    summary = [
        {
            "backend": key[0],
            "policy": key[1],
            "model_digest": key[2],
            "comparison_key": key[3],
            "episodes": len(items),
            "successes": sum(x["autonomous_success"] for x in items),
            "incomplete_or_invalid": sum(bool(x["errors"]) for x in items),
        }
        for key, items in groups.items()
    ]
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def report_batch(batch_path, output):
    root = Path(batch_path)
    batch = read_json(root / "batch.json")
    episodes, platform_failures = [], 0
    for job in batch["jobs"]:
        episode_paths = job.get("run_paths", [])
        for path in episode_paths:
            result = evaluate(root / path)
            if job["state"] != "FINISHED" or job.get("exit_code") != 0:
                result["autonomous_success"] = False
                result["errors"] = [*result["errors"], "batch_episode_failed"]
            episodes.append(result)
        if not episode_paths:
            failure = evaluate(root / f"unstarted-episode-{job['index']}")
            failure.update(
                backend=batch["backend"],
                policy=job["policy"],
                state=job["state"],
                comparison_key="platform-startup",
                reason=job.get("reason"),
                errors=["no_mission_run:" + job["state"]],
            )
            episodes.append(failure)
            platform_failures += 1
    summary = report([], output, episodes) if episodes else []
    Path(output).mkdir(parents=True, exist_ok=True)
    accounting = {
        "planned": len(batch["planned_jobs"]),
        "attempted": len(batch["jobs"]),
        "not_run": len(batch["planned_jobs"]) - len(batch["jobs"]),
        "platform_failures": platform_failures,
        "batch_state": batch["state"],
        "groups": summary,
    }
    (Path(output) / "batch-summary.json").write_text(json.dumps(accounting, indent=2) + "\n")
    return accounting
