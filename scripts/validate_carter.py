"""Operator-invoked simulation acceptance: navigate, then cancel after observed displacement."""

import argparse
import json
import time
from pathlib import Path

from jenllm.config import Goal, navigation_config
from jenllm.execution import TERMINAL, Navigator
from jenllm.nav2 import Nav2Backend
from jenllm.preflight import inspect_ros, motion_path_ready
from jenllm.recording import RunLog

parser = argparse.ArgumentParser()
parser.add_argument(
    "--diagnostics",
    action="store_true",
    help="Also verify outcome/path, including a planning-only outside-map request",
)
args = parser.parse_args()
config, digest = navigation_config("configs/carter.toml")
log = RunLog(
    "runs",
    {
        "scope": "carter_direct_acceptance",
        "backend": "nav2",
        "config": config,
        "config_sha256": digest,
    },
)
preflight = inspect_ros(config, 10)
log.write("preflight.json", preflight)
if not preflight["transport_ready"]:
    raise SystemExit("Preflight failed; no goal sent")
if not motion_path_ready(preflight["observations"]):
    raise SystemExit("Unexpected motion publishers; no goal sent")
backend = Nav2Backend(config, Path.home() / ".local/state/jenllm", log)
nav = Navigator(backend, config, log)
results = {"run_id": log.run_id, "arrival": None, "cancel_after_motion": None}


def pose():
    from rclpy.time import Time

    transform = backend.buffer.lookup_transform(config["frame"], config["base_frame"], Time())
    return [transform.transform.translation.x, transform.transform.translation.y]


try:
    nav.navigate("nearby")
    deadline = time.monotonic() + config["task_timeout_s"] + config["verification_timeout_s"]
    while time.monotonic() < deadline:
        state = nav.status()
        if state["state"] in TERMINAL:
            break
        time.sleep(0.1)
    results["arrival"] = nav.status()
    print(json.dumps({"arrival": results["arrival"]}), flush=True)
    if results["arrival"]["state"] == "SUCCEEDED":
        if args.diagnostics:
            results["diagnostics"] = {
                kind: backend.diagnose(kind)
                for kind in ("transport", "localization", "motion", "outcome", "path")
            }
            results["outside_map_planning_only"] = backend.path_probe.query(
                Goal(10000, 10000, 0), "planning-only-outside-map"
            )
            log.write("diagnostic-acceptance.json", results)
        start = pose()
        task = nav.navigate("return_point")
        motion_deadline = time.monotonic() + 40
        displaced = False
        while time.monotonic() < motion_deadline and nav.status()["state"] not in TERMINAL:
            current = pose()
            distance = ((current[0] - start[0]) ** 2 + (current[1] - start[1]) ** 2) ** 0.5
            if distance >= 0.08:
                displaced = True
                log.event(
                    "cancellation_trigger", displacement_m=distance, start=start, current=current
                )
                break
            time.sleep(0.1)
        nav.cancel(task["task_id"])
        deadline = time.monotonic() + config["verification_timeout_s"] + 5
        while time.monotonic() < deadline and nav.status()["state"] not in TERMINAL:
            time.sleep(0.1)
        results["cancel_after_motion"] = {"motion_observed": displaced, "task": nav.status()}
finally:
    results["shutdown"] = nav.close()
    results["passed"] = (
        results["arrival"] is not None
        and results["arrival"]["state"] == "SUCCEEDED"
        and results["cancel_after_motion"] is not None
        and results["cancel_after_motion"]["motion_observed"]
        and results["cancel_after_motion"]["task"]["state"] == "CANCELED"
        and results["cancel_after_motion"]["task"]["stop_verified"]
    )
    if args.diagnostics:
        results["passed"] = (
            results["passed"]
            and all(item.get("healthy") is True for item in results.get("diagnostics", {}).values())
            and len(results.get("diagnostics", {})) == 5
            and results.get("outside_map_planning_only", {}).get("healthy") is False
        )
    log.write("acceptance.json", results)
    print(json.dumps(results), flush=True)
    print(f"Run records: {log.path}", flush=True)
raise SystemExit(0 if results["passed"] else 1)
