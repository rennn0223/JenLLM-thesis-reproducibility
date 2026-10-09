import argparse
import importlib.metadata
import json
import platform
import sys
import threading
import time
from pathlib import Path

from jsonschema import ValidationError

from .agent import Agent
from .config import model_config, navigation_config
from .execution import TERMINAL, MockBackend, Navigator
from .model import OllamaModel
from .recording import RunLog
from .skills import Skills


def main():
    if sys.argv[1:2] == ["support"]:
        from .support import main as support_main
        return support_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description="Single-agent simulation navigation prototype")
    parser.add_argument(
        "command",
        choices=[
            "demo",
            "ask",
            "chat",
            "doctor",
            "preflight",
            "mission",
            "task",
            "plan",
            "status",
            "cancel",
            "evaluate",
            "report",
            "verify-study",
            "skill-study",
            "freeze-heldout",
            "prepare-heldout",
        ],
    )
    parser.add_argument("text", nargs="?")
    parser.add_argument("--config", default="configs/mock.toml")
    parser.add_argument("--model-config", default="configs/model.toml")
    parser.add_argument("--runs-dir", default="runs")
    parser.add_argument(
        "--seconds", type=float, default=5.0, help="Read-only preflight observation window"
    )
    parser.add_argument(
        "--enable-sim-motion",
        action="store_true",
        help="Explicitly enable the configured Nav2 simulation connection",
    )
    parser.add_argument(
        "--request", help="Natural-language request, translated into registered visits"
    )
    parser.add_argument("--policy", choices=["rules", "react", "full", "selective"])
    parser.add_argument(
        "--scenario",
        default="nominal",
        choices=["nominal", "temporary_block", "persistent_block", "localization_unknown"],
    )
    parser.add_argument("--output", default="reports/latest")
    parser.add_argument("--target-run", help="Operator-bound mission for task status/cancel")
    args = parser.parse_args()
    try:
        return execute(args)
    except (ValueError, RuntimeError, OSError, ValidationError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


def execute(args):
    if args.command == "prepare-heldout":
        if not args.text:
            raise ValueError("An author CSV file is required")
        from .heldout_dataset import prepare_annotation_sheet

        result = prepare_annotation_sheet(args.text, args.output)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "freeze-heldout":
        if not args.text:
            raise ValueError("An author CSV file is required")
        from .heldout_dataset import freeze_heldout_dataset

        output = Path(args.output)
        manifest = freeze_heldout_dataset(
            args.text,
            output / "annotation.csv",
            "experiments/skill-selection-v1/cases.json",
            "experiments/skill-selection-heldout-v1/scenario-cards.json",
            output / "cases.json",
            output / "dataset-manifest.json",
            ["A點", "B點"],
            generation_prompt=(
                "experiments/skill-selection-heldout-v1/generator-prompt.md"
            ),
        )
        print(json.dumps(manifest, ensure_ascii=False))
        return 0
    if args.command == "skill-study":
        if not args.text:
            raise ValueError("A Skill selection study JSON file is required")
        from .skill_selection import run_skill_study

        result = run_skill_study(args.text, args.output, args.model_config, args.runs_dir)
        print(json.dumps({"output": str(Path(args.output).resolve()),
                          "run_path": result["run_path"],
                          "methods": {name: item["metrics"]
                                      for name, item in result["methods"].items()}},
                         ensure_ascii=False))
        return 0
    if args.command == "verify-study":
        if not args.text:
            raise ValueError("A verification study JSON file is required")
        from .task_verification import run_verification_study

        result = run_verification_study(args.text, args.output)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "task":
        from .task_agent import execute_task

        return execute_task(args)
    if args.command in {"mission", "plan", "status", "cancel", "evaluate", "report"}:
        from .research_cli import execute_research

        return execute_research(args)
    config, config_hash = navigation_config(
        args.config,
        require_goals=args.command != "preflight",
        allow_real_read_only=args.command == "preflight",
    )
    if args.command == "preflight":
        from .preflight import inspect_ros

        log = RunLog(
            args.runs_dir,
            {"scope": "read_only_ros_preflight", "config": config, "config_sha256": config_hash},
        )
        report = inspect_ros(config, args.seconds)
        log.write("preflight.json", report)
        print(json.dumps(report, ensure_ascii=False))
        print(f"Run records: {log.path}")
        return 0 if report["transport_ready"] else 2
    model_options, model_hash = model_config(args.model_config)
    if args.command == "doctor":
        from .doctor import inspect_environment

        report = inspect_environment(config, model_options)
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["ready"] else 2
    if args.command == "demo" and config["backend"] != "mock":
        raise ValueError("demo is synthetic only; never sends ROS goals")
    if args.command == "ask" and not args.text:
        raise ValueError("ask requires a request")
    if config["backend"] == "nav2" and not args.enable_sim_motion:
        raise ValueError(
            "Nav2 requires an operator-verified simulation profile and --enable-sim-motion"
        )
    log = RunLog(
        args.runs_dir,
        {
            "backend": config["backend"],
            "environment": "sim",
            "config": config,
            "config_sha256": config_hash,
            "model_config_sha256": model_hash,
            "python": platform.python_version(),
            "langgraph": importlib.metadata.version("langgraph"),
        },
    )
    log.write(
        "task.json",
        {"entry": args.command, "request": args.text, "registered_goals": config["goals"]},
    )
    backend = model = navigator = monitor = None
    stop_monitor = threading.Event()
    try:
        if args.command != "demo":
            model = OllamaModel(model_options, log)
            log.write("model.json", model.metadata())
        if config["backend"] == "mock":
            backend = MockBackend()
        else:
            from .nav2 import Nav2Backend
            from .preflight import inspect_ros, motion_path_ready

            report = inspect_ros(config, 10)
            log.write("preflight.json", report)
            if not report["transport_ready"] or not motion_path_ready(report["observations"]):
                raise RuntimeError("Nav2 preflight/control-source checks failed; no goal sent")

            # One fixed machine/user guard regardless of chosen run-output folder.
            guard_root = Path.home() / ".local/state/jenllm"
            backend = Nav2Backend(config, guard_root, log)
        navigator = Navigator(backend, config, log)

        def supervise():
            while not stop_monitor.wait(0.1):
                navigator.status()

        monitor = threading.Thread(target=supervise, daemon=True)
        monitor.start()
        if args.command == "demo":
            first_goal = next(iter(config["goals"]))
            navigator.navigate(first_goal)
            while navigator.status()["state"] not in TERMINAL:
                time.sleep(0.05)
            print(json.dumps({"synthetic_navigation": navigator.status()}))
            task = navigator.navigate(first_goal)
            navigator.cancel(task["task_id"])
            print(json.dumps({"synthetic_cancel": navigator.status()}))
        else:
            agent = Agent(model, Skills(navigator), model_options)
            if args.command == "ask":
                answer = agent.ask(args.text)
                print(json.dumps(answer, ensure_ascii=False))
                if answer["error"]:
                    return 1
            else:
                print("輸入任務；/status 查詢；/cancel 直接取消；/quit 離開。")
                while True:
                    try:
                        text = input("> ").strip()
                    except EOFError:
                        break
                    if text == "/quit":
                        break
                    if not text:
                        continue
                    if text == "/status":
                        result = navigator.status()
                    elif text == "/cancel":
                        result = (
                            navigator.cancel(navigator.task["task_id"])
                            if navigator.task
                            else navigator.status()
                        )
                    else:
                        result = agent.ask(text)
                        if result["error"] and navigator.task:
                            navigator.cancel(navigator.task["task_id"])
                    print(json.dumps(result, ensure_ascii=False))
        return 0
    except KeyboardInterrupt:
        log.event("interrupted")
        return 130
    except Exception as error:
        log.event("run_error", error_type=type(error).__name__)
        log.write("failure.json", {"error_type": type(error).__name__, "complete": False})
        print(
            json.dumps({"error": type(error).__name__, "detail": str(error)}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1
    finally:
        stop_monitor.set()
        if monitor:
            monitor.join(timeout=2)
        try:
            if navigator:
                print(json.dumps({"shutdown_task": navigator.close()}, ensure_ascii=False))
            elif backend:
                backend.close()
        finally:
            if model:
                model.close()
            print(f"Run records: {log.path}")


if __name__ == "__main__":
    raise SystemExit(main())
