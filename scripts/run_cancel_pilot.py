"""Run one deterministic moving-cancel Nova Carter pilot."""

import argparse
import json
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--config", default=str(ROOT / "configs/demo.toml"))
    parser.add_argument("--trigger-distance-m", type=float, default=1.65)
    parser.add_argument("--enable-sim-motion", action="store_true")
    args = parser.parse_args()
    if not args.enable_sim_motion:
        parser.error("--enable-sim-motion required")
    if not 0.2 <= args.trigger_distance_m <= 1.9:
        parser.error("--trigger-distance-m must be between 0.2 and 1.9")

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    episode = output / "episode"
    log_path = output / "episode.log"
    checked = False
    trigger = None
    control = None
    wrapper_code = None
    with log_path.open("w") as stream:
        process = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "scripts/run_minimal_demo.py"),
                "--output",
                str(episode),
                "--config",
                args.config,
                "--enable-sim-motion",
            ],
            cwd=ROOT,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 420
        try:
            while process.poll() is None and time.monotonic() < deadline:
                states = list((episode / "batch/runs").glob("*/mission-state.json"))
                if len(states) == 1 and not checked:
                    snapshot = json.loads(states[0].read_text())
                    task = snapshot.get("current_task") or {}
                    distance = task.get("goal_distance_m")
                    if (
                        task.get("state") == "RUNNING"
                        and distance is not None
                        and distance < args.trigger_distance_m
                    ):
                        command = [
                            sys.executable,
                            str(ROOT / "scripts/demo_control.py"),
                            "cancel",
                            str(episode),
                        ]
                        result = subprocess.run(
                            command,
                            cwd=ROOT,
                            capture_output=True,
                            text=True,
                            timeout=30,
                        )
                        control = {
                            "exit_code": result.returncode,
                            "stdout": result.stdout,
                            "stderr": result.stderr,
                        }
                        trigger = {
                            "snapshot_before_cancel": snapshot,
                            "trigger_distance_m": args.trigger_distance_m,
                            "control": control,
                        }
                        (output / "cancel-trigger.json").write_text(
                            json.dumps(trigger, ensure_ascii=False, indent=2) + "\n"
                        )
                        checked = True
                time.sleep(0.1)
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
            wrapper_code = process.wait(timeout=90)
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                process.wait(timeout=90)

    result_path = episode / "demo-result.json"
    result = json.loads(result_path.read_text()) if result_path.exists() else {}
    event_paths = list((episode / "batch/runs").glob("*/events.jsonl"))
    events = read_jsonl(event_paths[0]) if len(event_paths) == 1 else []
    cancel_events = [event for event in events if event.get("kind") == "cancel_requested"]
    responses = [event for event in events if event.get("kind") == "ros_cancel_response"]
    observations = [
        event
        for event in events
        if event.get("kind") == "task_verification_observation"
        and event.get("evidence", {}).get("cancel_requested") is True
    ]
    canceled = [
        event for event in observations if event.get("decision", {}).get("state") == "CANCELED"
    ]
    terminal_observations = [
        event for event in observations if event.get("evidence", {}).get("nav2_status") == 5
    ]
    cancel_time = cancel_events[0]["monotonic_s"] if len(cancel_events) == 1 else None
    first_terminal = terminal_observations[0] if terminal_observations else None
    final = canceled[-1] if canceled else None
    moving_at_terminal = bool(
        first_terminal
        and (
            first_terminal["evidence"]["linear_mps"] > 0.02
            or first_terminal["evidence"]["angular_rad_s"] > 0.03
        )
    )
    verification = {
        "schema_version": 1,
        "passed": bool(
            checked
            and control
            and control["exit_code"] == 0
            and wrapper_code == 2
            and result.get("state") == "CANCELED"
            and result.get("stop_verified") is True
            and len(cancel_events) == 1
            and len(responses) == 1
            and first_terminal
            and final
            and moving_at_terminal
            and final["decision"].get("method_version") == "task-verification-v2"
        ),
        "wrapper_exit_code": wrapper_code,
        "mission_result": result,
        "cancel_event_count": len(cancel_events),
        "cancel_response_count": len(responses),
        "moving_at_nav2_canceled": moving_at_terminal,
        "cancel_response_latency_s": (
            responses[0]["monotonic_s"] - cancel_time
            if cancel_time is not None and len(responses) == 1
            else None
        ),
        "nav2_canceled_latency_s": (
            first_terminal["monotonic_s"] - cancel_time
            if cancel_time is not None and first_terminal
            else None
        ),
        "stop_confirmation_latency_s": (
            final["monotonic_s"] - cancel_time if cancel_time is not None and final else None
        ),
        "first_canceled_observation": first_terminal,
        "final_canceled_observation": final,
        "limitations": [
            "One fixed-distance cancellation pilot is not a reliability estimate.",
            "Cancellation is deterministic and does not evaluate language-model selection.",
        ],
    }
    (output / "verification.json").write_text(
        json.dumps(verification, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(verification, ensure_ascii=False), flush=True)
    raise SystemExit(0 if verification["passed"] else 2)


if __name__ == "__main__":
    main()
