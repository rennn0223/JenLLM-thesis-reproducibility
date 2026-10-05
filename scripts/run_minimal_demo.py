"""Run one nominal Carter navigation demo using the existing owned-process runner."""

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def summarize_demo(output, runner_code):
    """Fail closed: runner completion alone does not establish mission success."""
    from jenllm.evaluation import evaluate

    paths = sorted((output / "batch/runs").glob("*/mission-state.json"))
    result = {"runner_exit_code": runner_code, "success": False, "run_count": len(paths)}
    if len(paths) == 1:
        run = paths[0].parent
        state = json.loads(paths[0].read_text())
        score = evaluate(run)
        stopped = state.get("current_task", {}).get("stop_verified") is True
        result.update(run=str(run), state=state["state"], stop_verified=stopped, evaluation=score)
        result["success"] = (
            runner_code == 0 and state["state"] == "SUCCEEDED"
            and stopped and score["autonomous_success"] is True
        )
    (output / "demo-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--config", default=str(ROOT / "configs/demo.toml"))
    parser.add_argument("--mission", default=str(ROOT / "missions/minimal-demo.json"))
    parser.add_argument("--agent", action="store_true", help="Use high-level LangGraph decision flow")
    parser.add_argument("--request", help="Plan the language request inside the same mission")
    parser.add_argument("--enable-sim-motion", action="store_true")
    args = parser.parse_args()
    if not args.enable_sim_motion:
        parser.error("This starts Carter in Isaac Sim; --enable-sim-motion is required")
    if args.agent and not args.request:
        parser.error("--agent requires --request")
    if args.request is not None and not args.request.strip():
        parser.error("--request must not be empty")
    output = (args.output or ROOT / "runs" / datetime.now(UTC).strftime("minimal-%Y%m%dT%H%M%SZ")).resolve()
    output.mkdir(parents=True, exist_ok=False)
    source_plan = output / "source-plan.json"
    subprocess.run(
        [
            sys.executable, str(ROOT / "scripts/plan_physical_pilot.py"),
            "--mission", args.mission, "--config", args.config, "--blocks", "1",
            "--baseline-commit", "not-a-comparison", "--output", str(source_plan),
        ], cwd=ROOT, check=True,
    )
    plan = json.loads(source_plan.read_text())
    plan["jobs"] = [j for j in plan["jobs"] if j["case"] == "nominal" and j["policy"] == "rules"]
    if len(plan["jobs"]) != 1:
        raise ValueError("Expected exactly one nominal rules job")
    if args.request is not None:
        plan["jobs"][0]["request"] = args.request
    if args.agent:
        plan["jobs"][0]["entry"] = "task"
    plan["scope"] = "single nominal demo; no method comparison or reliability claim"
    selected = output / "plan.json"
    selected.write_text(json.dumps(plan, indent=2) + "\n")
    print(f"Demo records: {output}; one registered goal, no inserted obstacle", flush=True)
    code = subprocess.call(
        [
            sys.executable, str(ROOT / "scripts/run_experiments.py"), str(selected),
            "--config", args.config, "--output", str(output / "batch"),
            "--enable-sim-motion",
        ], cwd=ROOT,
    )

    result = summarize_demo(output, code)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result["success"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
