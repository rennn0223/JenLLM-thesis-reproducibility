"""Fail-closed reconciliation for a stopped, runner-owned simulation episode."""

import fcntl
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path


def _read_json(path):
    return json.loads(Path(path).read_text())


def _pid_alive(pid):
    if type(pid) is not int or pid <= 0:
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def reconcile_stopped_simulation(marker_path, run_path, simulator_path, output_path):
    """Archive and clear a guard only after terminal result, stop, and owned sim shutdown."""

    marker_path, run_path = Path(marker_path), Path(run_path)
    simulator_path, output_path = Path(simulator_path), Path(output_path)
    lock_path = marker_path.with_suffix(".lock")
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        marker_raw = marker_path.read_bytes()
        marker = json.loads(marker_raw)
        manifest = _read_json(run_path / "manifest.json")
        state = _read_json(run_path / "mission-state.json")
        simulator = _read_json(simulator_path)
        config = manifest.get("config", {})
        task = state.get("current_task", {})
        if manifest.get("backend") != "nav2" or config.get("environment") != "sim":
            raise ValueError("Only a Nav2 simulation run can use stopped-simulation reconciliation")
        if simulator.get("phase") != "stopped" or _pid_alive(simulator.get("pid")):
            raise ValueError("Owned simulator shutdown is not established")
        if (
            marker.get("run_id") != manifest.get("run_id")
            or marker.get("goal_id") != task.get("goal_id")
            or marker.get("domain_id") != config.get("domain_id")
            or marker.get("action") != config.get("action")
        ):
            raise ValueError("Marker does not match the recorded simulation run")
        if state.get("state") != "UNKNOWN" or task.get("stop_verified") is not True:
            raise ValueError("UNKNOWN outcome with verified stop is required")
        terminal = []
        for line in (run_path / "events.jsonl").read_text().splitlines():
            event = json.loads(line)
            if (
                event.get("kind") == "ros_result"
                and event.get("goal_id") == marker["goal_id"]
                and event.get("status") in (4, 5, 6)
            ):
                terminal.append(event)
        if len(terminal) != 1:
            raise ValueError("Exactly one terminal ROS result is required")
        if marker_path.read_bytes() != marker_raw:
            raise RuntimeError("Guard changed during reconciliation")
        result = {
            "schema_version": 1,
            "reconciled_at": datetime.now(UTC).isoformat(),
            "scope": "stopped_owned_simulation_only",
            "marker": marker,
            "marker_sha256": hashlib.sha256(marker_raw).hexdigest(),
            "run_path": str(run_path.resolve()),
            "simulator_record": str(simulator_path.resolve()),
            "ros_result_status": terminal[0]["status"],
            "stopped": True,
            "simulator_stopped": True,
            "goal_sent": False,
            "old_outcome_unchanged": True,
        }
        if output_path.exists():
            raise FileExistsError(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = output_path.with_suffix(output_path.suffix + ".tmp")
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        temporary.replace(output_path)
        marker_path.unlink()
        return result
