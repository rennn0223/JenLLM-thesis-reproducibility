"""Mission commands are separate from the interactive low-level tool console."""

import json
import signal
import time
from pathlib import Path

from .config import model_config, navigation_config
from .evaluation import evaluate, report, report_batch
from .execution import Navigator
from .mission import MissionRunner, read_status, request_cancel
from .mission_spec import load_mission, plan_request, validate_mission
from .model import OllamaModel
from .recording import RunLog
from .scenarios import SyntheticBackend
from .telemetry import Telemetry


def execute_research(args):
    accepted_at = getattr(args, "_accepted_at", time.monotonic())
    if args.command in {"status", "cancel", "evaluate"}:
        if not args.text:
            raise ValueError("A run directory is required")
        result = {"status": read_status, "cancel": request_cancel, "evaluate": evaluate}[
            args.command
        ](args.text)
        if args.command == "evaluate":
            (Path(args.text) / "mission-evaluation.json").write_text(
                json.dumps(result, indent=2) + "\n"
            )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "report":
        if not args.text:
            raise ValueError("Specify a directory containing mission runs")
        if (Path(args.text) / "batch.json").exists():
            print(json.dumps(report_batch(args.text, args.output), ensure_ascii=False))
            return 0
        paths = sorted(p.parent for p in Path(args.text).glob("*/mission.json"))
        print(json.dumps(report(paths, args.output), ensure_ascii=False))
        return 0
    config, digest = navigation_config(args.config)
    if not args.text:
        raise ValueError("A mission JSON file is required")
    spec = load_mission(args.text, config["goals"])
    if hasattr(args, "_planned_goals"):
        spec = validate_mission({**spec, "goals": args._planned_goals}, config["goals"])
    if args.policy:
        spec["policy"] = args.policy
    motion = config["backend"] == "nav2" and args.command == "mission"
    if motion and not args.enable_sim_motion:
        raise ValueError("Nav2 mission requires --enable-sim-motion")
    if config["backend"] != "mock" and args.scenario != "nominal":
        raise ValueError("Synthetic scenarios are only valid with the mock backend")
    log = getattr(args, "_log", None) or RunLog(
        args.runs_dir,
        {
            "scope": "mission",
            "backend": config["backend"],
            "environment": config["environment"],
            "config": config,
            "config_sha256": digest,
            "scenario": args.scenario if config["backend"] == "mock" else "external",
            "mission_source": json.loads(Path(args.text).read_text()),
        },
    )
    if args.command == "mission":
        log.write("mission.json", spec)
        log.write(
            "mission-state.json",
            {
                "run_id": log.run_id,
                "state": "PREPARING",
                "backend": config["backend"],
                "goal_sent": False,
            },
        )
        log.event("mission_accepted", accepted_monotonic_s=accepted_at, requested_spec=spec)
    print(f"Run records: {log.path}", flush=True)
    model = backend = nav = telemetry = None
    handlers = {}
    planning_calls = getattr(args, "_planning_calls", 0)
    try:
        if args.request or args.command == "plan" or spec["policy"] != "rules":
            options, model_hash = model_config(args.model_config)
            remaining = spec["deadline_s"] - (time.monotonic() - accepted_at)
            if remaining <= 0:
                raise TimeoutError("Mission deadline expired before model initialization")
            options = {**options, "timeout_s": min(options["timeout_s"], remaining)}
            model = OllamaModel(options, log)
            metadata = model.metadata()
            log.write("model.json", {**metadata, "config_sha256": model_hash, "config": options})
            manifest = json.loads((log.path / "manifest.json").read_text())
            log.write("manifest.json", {**manifest, "model_digest": metadata["digest"]})
        if args.request:
            if spec["max_model_calls"] < 1:
                raise ValueError("Planning requires at least one model call in the mission budget")
            remaining = spec["deadline_s"] - (time.monotonic() - accepted_at)
            if remaining <= 0:
                raise TimeoutError("Mission deadline expired before planning")
            model.client.timeout = min(options["timeout_s"], remaining)
            spec = plan_request(args.request, spec, config["goals"], model, log)
            planning_calls = 1
            # Planning and recovery share the user-selected total budget.
            # Keep the immutable requested budget; runner tracks already-used planning calls.
        elif args.command == "plan":
            raise ValueError("plan requires --request")
        if args.command == "plan":
            log.write("planned-mission.json", spec)
            print(json.dumps({"plan": spec, "goal_sent": False}, ensure_ascii=False))
            return 0
        if (log.path / "cancel.request").exists():
            raise RuntimeError("Mission canceled before dispatch")
        if time.monotonic() - accepted_at >= spec["deadline_s"]:
            raise TimeoutError("Mission deadline expired; no goal sent")
        log.write("mission.json", spec)
        if motion:
            from .nav2 import Nav2Backend
            from .preflight import inspect_ros, motion_path_ready

            preflight = inspect_ros(config, 10)
            log.write("preflight.json", preflight)
            if not preflight["transport_ready"] or not motion_path_ready(preflight["observations"]):
                raise RuntimeError("Nav2 preflight failed; no goal sent")
            backend = Nav2Backend(config, Path.home() / ".local/state/jenllm", log)
        else:
            backend = SyntheticBackend(args.scenario)
        nav = Navigator(backend, config, log)
        runner = MissionRunner(nav, spec, model, started=accepted_at, planning_calls=planning_calls)
        for sig in (signal.SIGINT, signal.SIGTERM):
            handlers[sig] = signal.signal(sig, lambda *_: runner.request_cancel())
        telemetry = Telemetry(log, backend)
        telemetry.start()
        result = runner.run()
        score = evaluate(log.path)
        log.write("mission-evaluation.json", score)
        print(json.dumps({"mission": result, "evaluation": score}, ensure_ascii=False))
        return 0 if score["autonomous_success"] else 2
    except Exception as error:
        log.event("mission_entry_error", error_type=type(error).__name__)
        log.write("failure.json", {"error_type": type(error).__name__, "complete": False})
        if args.command == "mission" and nav is None:
            log.write(
                "mission-state.json",
                {
                    "run_id": log.run_id,
                    "state": "FAILED",
                    "reason": type(error).__name__,
                    "backend": config["backend"],
                    "goal_sent": False,
                },
            )
        raise
    finally:
        if telemetry:
            telemetry.close()
        if nav:
            nav.close()
        elif backend:
            backend.close()
        if model:
            model.close()
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
