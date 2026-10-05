"""Explicit simulation-only reconciliation; never dispatch or replay a goal."""

import fcntl
import json
import tempfile
import time
from pathlib import Path
from uuid import UUID

from jenllm.config import navigation_config
from jenllm.nav2 import Nav2Backend
from jenllm.recording import RunLog

config, digest = navigation_config("configs/carter.toml")
guard_path = Path.home() / ".local/state/jenllm/nav2-unresolved.json"
with guard_path.with_suffix(".lock").open("a+") as guard:
    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
    original = guard_path.read_bytes()
    marker = json.loads(original)
    if marker["domain_id"] != config["domain_id"] or marker["action"] != config["action"]:
        raise SystemExit("Marker does not match Carter configuration")
    log = RunLog("runs", {"scope": "explicit_carter_reconciliation", "marker": marker})
    with tempfile.TemporaryDirectory() as temporary:
        backend = Nav2Backend(config, temporary, log)
        try:
            from nav2_msgs.action import NavigateToPose
            from unique_identifier_msgs.msg import UUID as RosUUID

            service_type = NavigateToPose.Impl.GetResultService
            client = backend.node.create_client(
                service_type, config["action"] + "/_action/get_result"
            )
            if not client.wait_for_service(timeout_sec=3):
                raise RuntimeError("Result service unavailable")
            request = service_type.Request()
            request.goal_id = RosUUID(uuid=list(UUID(marker["goal_id"]).bytes))
            future = client.call_async(request)
            deadline = time.monotonic() + 10
            while not future.done() and time.monotonic() < deadline:
                time.sleep(0.02)
            if not future.done() or future.result().status not in (4, 5, 6):
                raise RuntimeError("Prior goal terminal result could not be established")
            status = future.result().status
            with backend.lock:
                backend.still_since = None
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not backend.poll().stop_verified:
                time.sleep(0.05)
            if not backend.poll().stop_verified:
                raise RuntimeError("Fresh stop evidence unavailable")
            log.write(
                "reconciliation.json",
                {
                    "marker": marker,
                    "ros_result_status": status,
                    "stopped": True,
                    "velocity": backend.last_velocity,
                    "original_outcome_unchanged": True,
                    "goal_sent": False,
                },
            )
            if guard_path.read_bytes() != original:
                raise RuntimeError("Marker changed during reconciliation")
            guard_path.unlink()
            print(f"Reconciled terminal goal and current stop: {log.path}", flush=True)
        finally:
            backend.close()
