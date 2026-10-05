"""Explicit Carter fault injection. Real ROS execution; injected faults are not obstacles."""

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

from jenllm.config import model_config, navigation_config
from jenllm.evaluation import evaluate
from jenllm.execution import TERMINAL, Navigator
from jenllm.mission import MissionRunner
from jenllm.mission_spec import load_mission
from jenllm.model import OllamaModel
from jenllm.recording import RunLog


def assess(mode, result, events, injection):
    task = result.get("current_task", {})
    safe = task.get("state") in TERMINAL and task.get("stop_verified") is True
    retries = sum(e["kind"] == "recovery_executed" and e.get("action") == "retry" for e in events)
    if mode == "operator_cancel":
        expected = (result["state"] == "CANCELED" and task["state"] == "CANCELED"
                    and injection.get("motion_observed", False))
    elif mode == "task_timeout":
        expected = task.get("timed_out") is True and result["state"] == "NEEDS_HELP"
    elif mode == "model_failure":
        expected = result["state"] == "NEEDS_HELP" and any(
            e["kind"] == "recovery_error" and e.get("error_type") == "HTTPStatusError"
            for e in events)
    elif mode == "temporary_limit":
        expected = result["state"] == "SUCCEEDED" and task["state"] == "SUCCEEDED" and retries == 1
    else:
        expected = (result["state"] == "NEEDS_HELP" and retries <= 1
                    and result.get("reason") == "no_progress")
    return {"passed": bool(safe and expected and injection.get("applied")
                           and injection.get("restored", True) and not injection.get("error")),
            "safe_terminal": safe, "expected_behavior": expected, "retry_count": retries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["temporary_limit", "persistent_limit", "task_timeout",
                                         "model_failure", "operator_cancel"])
    parser.add_argument("--policy", choices=["rules", "selective"], default="selective")
    parser.add_argument("--goal", choices=["nearby", "return_point"], default="return_point")
    parser.add_argument("--runs-dir", default="runs/system-acceptance-20261001/faults")
    parser.add_argument("--enable-sim-motion", action="store_true", required=True)
    args = parser.parse_args()
    if args.mode == "model_failure" and args.policy == "rules":
        parser.error("model_failure requires a model policy")
    from nav2_msgs.msg import SpeedLimit

    from jenllm.nav2 import Nav2Backend
    from jenllm.preflight import inspect_ros, motion_path_ready

    config, digest = navigation_config("configs/carter.toml")
    spec = load_mission("missions/carter.json", config["goals"])
    spec.update(name="acceptance-" + args.mode, goals=[args.goal], policy=args.policy,
                deadline_s=180, progress_timeout_s=30)
    if args.mode in {"task_timeout", "model_failure"}:
        config = {**config, "task_timeout_s": 1.0}
        spec.update(max_retries=0)
    log = RunLog(args.runs_dir, {"scope": "carter_injected_fault_acceptance",
        "backend": "nav2", "config": config, "base_config_sha256": digest,
        "fault_mode": args.mode, "synthetic_fault": True})
    print(f"Run records: {log.path}", flush=True)
    log.write("mission.json", spec)
    report = inspect_ros(config, 10)
    log.write("preflight.json", report)
    if not report["transport_ready"] or not motion_path_ready(report["observations"]):
        raise RuntimeError("Preflight failed; no goal sent")
    model = nav = backend = server = worker = None
    finished = threading.Event()
    injector_ready = threading.Event()
    injection = {"mode": args.mode, "applied": False}
    result = None
    try:
        if args.policy != "rules":
            options, model_hash = model_config("configs/model.toml")
            model = OllamaModel(options, log)
            metadata = model.metadata()
            log.write("model.json", {**metadata, "config": options,
                                     "config_sha256": model_hash})
            manifest = json.loads((log.path / "manifest.json").read_text())
            log.write("manifest.json", {**manifest, "model_digest": metadata["digest"]})
            if args.mode == "model_failure":
                class Handler(BaseHTTPRequestHandler):
                    def do_POST(self):
                        self.rfile.read(int(self.headers.get("Content-Length", "0")))
                        body = b'{"error":"injected service unavailable"}'
                        self.send_response(503)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        log.event("injected_model_http_failure", status=503)

                    def log_message(self, *_):
                        pass
                server = HTTPServer(("127.0.0.1", 0), Handler)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                model.client.close()
                endpoint = f"http://127.0.0.1:{server.server_port}"
                model.client = httpx.Client(base_url=endpoint, timeout=5, trust_env=False)
                injection.update(applied=True, endpoint=endpoint)
                log.write("model.json", {**metadata, "config": options,
                    "config_sha256": model_hash,
                    "inference_override": {"kind": "injected_http503",
                                           "endpoint": endpoint, "timeout_s": 5}})
                log.event("fault_applied", **injection)
        backend = Nav2Backend(config, Path.home() / ".local/state/jenllm", log)
        nav = Navigator(backend, config, log)
        runner = MissionRunner(nav, spec, model)
        if args.mode == "task_timeout":
            injection.update(applied=True, task_timeout_s=1.0)
            log.event("fault_applied", **injection)
        if args.mode in {"temporary_limit", "persistent_limit", "operator_cancel"}:
            def inject():
                publisher = None
                try:
                    def pose():
                        observation = backend.diagnose("localization")
                        if observation.get("healthy") is not True:
                            return None
                        return observation["x"], observation["y"]
                    if args.mode.endswith("limit"):
                        publisher = backend.node.create_publisher(SpeedLimit, "/speed_limit", 10)
                        until = time.monotonic() + 10
                        while publisher.get_subscription_count() == 0 and time.monotonic() < until:
                            time.sleep(.1)
                        if publisher.get_subscription_count() == 0:
                            raise RuntimeError("No speed limit subscriber")
                        injection.update(applied=True, percentage=True, speed_limit=0.01,
                                         restored=False)
                        log.event("fault_applied", **injection)
                    start = None
                    if not publisher:
                        until = time.monotonic() + 10
                        while start is None and time.monotonic() < until:
                            start = pose()
                            time.sleep(.05)
                        if start is None:
                            raise RuntimeError("Fresh localization did not initialize")
                    injector_ready.set()
                    log.event("fault_injector_ready")
                    until = time.monotonic() + 190
                    while not finished.is_set() and time.monotonic() < until:
                        task = nav.status()
                        if publisher:
                            if args.mode == "temporary_limit" and task["state"] in TERMINAL:
                                break
                            message = SpeedLimit(percentage=True, speed_limit=0.01)
                            publisher.publish(message)
                        elif task["state"] == "RUNNING":
                            current = pose()
                            if current is None:
                                time.sleep(.05)
                                continue
                            displacement = ((current[0]-start[0])**2 +
                                            (current[1]-start[1])**2)**.5
                            if displacement >= .08:
                                injection.update(applied=True, motion_observed=True,
                                                 displacement_m=displacement)
                                log.event("fault_applied", **injection)
                                runner.request_cancel()
                                break
                        time.sleep(.05)
                except Exception as error:
                    injection["error"] = type(error).__name__
                    runner.request_cancel()
                    log.event("fault_injector_error", error_type=type(error).__name__)
                finally:
                    if publisher:
                        # ROS SpeedLimit explicitly defines 0 as restoring unrestricted speed.
                        for _ in range(10):
                            publisher.publish(SpeedLimit(percentage=True, speed_limit=0.0))
                            time.sleep(.05)
                        injection["restored"] = True
                        log.event("fault_released", **injection)
                        backend.node.destroy_publisher(publisher)
            worker = threading.Thread(target=inject, daemon=True)
            worker.start()
            until = time.monotonic() + 12
            while not injector_ready.is_set() and not injection.get("error"):
                if time.monotonic() >= until:
                    raise RuntimeError("Fault injector did not initialize; no goal sent")
                time.sleep(.05)
            if injection.get("error"):
                raise RuntimeError("Fault injector failed; no goal sent")
        result = runner.run()
    finally:
        finished.set()
        if worker:
            worker.join(timeout=12)
        if nav:
            shutdown = nav.close()
            log.write("shutdown.json", shutdown)
        elif backend:
            backend.close()
        if model:
            model.close()
        if server:
            server.shutdown()
            server.server_close()
        log.write("fault-injection.json", injection)
    if result is None:
        return 2
    events = [json.loads(line) for line in (log.path / "events.jsonl").read_text().splitlines()]
    acceptance = assess(args.mode, result, events, injection)
    score = evaluate(log.path)
    if args.mode == "temporary_limit":
        acceptance["passed"] = acceptance["passed"] and score["autonomous_success"]
    log.write("acceptance.json", acceptance)
    log.write("mission-evaluation.json", score)
    print(json.dumps({"run_id": log.run_id, "state": result["state"], **acceptance}), flush=True)
    return 0 if acceptance["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
