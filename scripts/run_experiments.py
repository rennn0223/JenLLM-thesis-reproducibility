"""Explicit batch runner: reset owned Carter processes per episode; never resumes an old batch."""

import argparse
import ast
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from jenllm.config import model_config, navigation_config
from jenllm.mission_spec import POLICIES, load_mission, validate_mission
from jenllm.pilot import read_samples, witness_ready

ROOT = Path(__file__).resolve().parents[1]
GOAL_CHECKER_PROFILES = {
    "simple": ROOT / "configs/carter_goal_checker_simple.yaml",
    "stopped_aligned": ROOT / "configs/carter_goal_checker_stopped_aligned.yaml",
}


def parse_ros_parameter(value):
    value = value.strip()
    try:
        return ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return value


def expected_goal_checker(profile):
    if profile == "simple":
        return {
            "goal_checker_plugins": ["general_goal_checker"],
            "general_goal_checker.plugin": "nav2_controller::SimpleGoalChecker",
            "general_goal_checker.stateful": True,
            "general_goal_checker.xy_goal_tolerance": 0.05,
            "general_goal_checker.yaw_goal_tolerance": 0.15,
            "odom_topic": "/chassis/odom",
        }
    if profile == "stopped_aligned":
        return {
            "goal_checker_plugins": ["stopped_goal_checker"],
            "stopped_goal_checker.plugin": "nav2_controller::StoppedGoalChecker",
            "stopped_goal_checker.stateful": True,
            "stopped_goal_checker.xy_goal_tolerance": 0.15,
            "stopped_goal_checker.yaw_goal_tolerance": 0.2,
            "stopped_goal_checker.trans_stopped_velocity": 0.02,
            "stopped_goal_checker.rot_stopped_velocity": 0.03,
            "odom_topic": "/chassis/odom",
        }
    raise ValueError(f"Unknown goal-checker profile: {profile}")


def read_goal_checker_parameters(environment, profile):
    expected = expected_goal_checker(profile)
    actual, commands = {}, []
    for name in expected:
        command = [
            "ros2",
            "param",
            "get",
            "--hide-type",
            "--timeout",
            "5",
            "/controller_server",
            name,
        ]
        result = subprocess.run(
            command,
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
        )
        commands.append(
            {
                "parameter": name,
                "exit_code": result.returncode,
                "stdout": result.stdout.strip(),
                "stderr": result.stderr.strip(),
            }
        )
        if result.returncode != 0:
            raise RuntimeError(f"Unable to read controller parameter {name}")
        actual[name] = parse_ros_parameter(result.stdout)
    return {
        "schema_version": 1,
        "profile": profile,
        "expected": expected,
        "actual": actual,
        "matched": actual == expected,
        "commands": commands,
    }


def save(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def stop_owned(process):
    if process is None:
        return
    # The group can outlive its launcher; do not skip cleanup just because poll() finished.
    for sig, timeout in ((signal.SIGINT, 15), (signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            process.wait()
            return
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            process.poll()  # Reap the launcher if it has exited.
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                process.wait()
                return
            time.sleep(0.1)
    raise RuntimeError("Owned process group did not exit; do not continue batch")


def prepare_navigation(
    start, stop, probe, ready, record, *, attempts=1, timeout_s=120, clock=time.monotonic
):
    """Bounded pre-goal startup recovery; retain each unsuccessful observation."""
    for attempt in range(attempts):
        process = start(attempt)
        until = clock() + timeout_s
        observation = None
        while clock() < until:
            observation = probe()
            if ready(observation):
                record(attempt, {"ready": True, "observation": observation})
                return observation, attempt + 1
        record(attempt, {"ready": False, "observation": observation})
        stop(process)  # A failed cleanup must propagate; never start another stack.
    raise RuntimeError("Nav2 preflight did not become ready after bounded startup attempts")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan")
    parser.add_argument("--config", default="configs/mock.toml")
    parser.add_argument("--model-config", default="configs/model.toml")
    parser.add_argument(
        "--output", required=True, help="New directory only; existing batches are never resumed"
    )
    parser.add_argument("--enable-sim-motion", action="store_true")
    parser.add_argument(
        "--isaac-python", default="/home/nvidia/IsaacSim/_build/linux-aarch64/release/python.sh"
    )
    args = parser.parse_args()
    config, config_digest = navigation_config(args.config)
    options, model_digest = model_config(args.model_config)
    plan = json.loads(Path(args.plan).read_text())
    jobs = plan["jobs"]
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("Empty or malformed plan")
    verified_missions = {}
    verified_scenarios = {}
    for job in jobs:
        if job.get("entry", "mission") not in {"mission", "task"}:
            raise ValueError("Unknown task entry")
        if job.get("entry") == "task" and not job.get("request"):
            raise ValueError("Task graph requires a request")
        if "request" in job and (
            not isinstance(job["request"], str) or not job["request"].strip()
        ):
            raise ValueError("Language request must be a nonempty string")
        if job["policy"] not in POLICIES or job.get("reset_required") is not True:
            raise ValueError("Invalid policy or missing reset contract")
        raw = Path(job["mission"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != job["mission_sha256"]:
            raise ValueError("Mission changed after scheduling")
        validate_mission(json.loads(raw), config["goals"])
        verified_missions[job["mission_sha256"]] = raw
        if "scenario" in job:
            scene_raw = Path(job["scenario"]).read_bytes()
            if hashlib.sha256(scene_raw).hexdigest() != job["scenario_sha256"]:
                raise ValueError("Scenario changed after scheduling")
            scene_spec = json.loads(scene_raw)
            if scene_spec["kind"] not in {"nominal", "temporary", "persistent"}:
                raise ValueError("Unknown physical scenario")
            verified_scenarios[job["scenario_sha256"]] = scene_raw
    motion = config["backend"] == "nav2"
    pilot = bool(verified_scenarios)
    if pilot and config["domain_id"] != 42:
        raise ValueError("Physical pilot witness is fixed to isolated domain 42")
    if pilot and (not motion or len([j for j in jobs if "scenario" in j]) != len(jobs)):
        raise ValueError("Physical pilot requires homogeneous Nav2 jobs")
    if motion and not args.enable_sim_motion:
        raise ValueError("Carter batch requires --enable-sim-motion")
    if motion and (Path.home() / ".local/state/jenllm/nav2-unresolved.json").exists():
        raise RuntimeError("Unresolved goal; reconcile before scheduling another episode")
    if motion:
        carter = Path(
            "/home/nvidia/IsaacSim-ros_workspaces/jazzy_ws/src/navigation/carter_navigation"
        )
        goal_checker_path = Path(config.get("assets", {}).get("goal_checker_overrides", ""))
        profiles = {
            name: path
            for name, path in GOAL_CHECKER_PROFILES.items()
            if goal_checker_path.resolve() == path.resolve()
        }
        if len(profiles) != 1:
            raise ValueError("Select one documented Carter goal-checker profile")
        goal_checker_profile = next(iter(profiles))
        expected = {
            "nav_behavior_tree": Path(
                "/opt/ros/jazzy/share/nav2_bt_navigator/behavior_trees/"
                "navigate_w_recovery_and_replanning_only_if_path_becomes_invalid.xml"
            ),
            "nav_overrides": ROOT / "configs/carter_controller_overrides.yaml",
            "nav_params": carter / "params/carter_navigation_params.yaml",
            "map_yaml": carter / "maps/carter_warehouse_navigation.yaml",
            "map_image": carter / "maps/carter_warehouse_navigation.png",
            "goal_checker_overrides": GOAL_CHECKER_PROFILES[goal_checker_profile],
        }
        if pilot:
            expected["pilot_overrides"] = ROOT / "configs/pilot_nav2.yaml"
            expected["map_yaml"] = ROOT / "configs/maps/pilot.yaml"
            expected["map_image"] = ROOT / "configs/maps/pilot.png"
        if any(
            Path(config.get("assets", {}).get(k, "")).resolve() != path.resolve()
            for k, path in expected.items()
        ):
            raise ValueError("Batch launch supports the documented Carter map/params only")
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    inputs = output / "inputs"
    inputs.mkdir()
    for digest, raw in {**verified_missions, **verified_scenarios}.items():
        (inputs / (digest + ".json")).write_bytes(raw)
    for source, digest, name in (
        (args.config, config_digest, "navigation.toml"),
        (args.model_config, model_digest, "model.toml"),
    ):
        raw = Path(source).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Configuration changed while freezing batch inputs")
        (inputs / name).write_bytes(raw)
    environment = {
        **os.environ,
        "ROS_DOMAIN_ID": str(config["domain_id"]),
        "ROS_AUTOMATIC_DISCOVERY_RANGE": "LOCALHOST",
        "ROS_LOCALHOST_ONLY": "1",
    }
    ledger = {
        "schema_version": 1,
        "backend": config["backend"],
        "seed": plan.get("seed"),
        "scope": "physical_gate_pilot" if pilot else "nominal_reset_batch",
        "baseline_commit": plan.get("baseline_commit"),
        "freeze": plan.get("freeze"),
        "planned_jobs": jobs,
        "jobs": [],
        "state": "RUNNING",
    }

    def interrupted(*_):
        raise KeyboardInterrupt

    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        for index, job in enumerate(jobs):
            row = {**job, "index": index, "state": "PREPARING"}
            ledger["jobs"].append(row)
            save(output / "batch.json", ledger)
            episode = output / f"episode-{index:04d}"
            episode.mkdir()
            children, streams = [], []
            prior_runs = set((output / "runs").glob("*"))

            def launch(arguments, filename):
                stream = (episode / filename).open("w")
                streams.append(stream)
                process = subprocess.Popen(
                    arguments,
                    cwd=ROOT,
                    env=environment,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                children.append(process)
                return process

            try:
                if pilot:
                    for location, expected_hash in plan["freeze"].items():
                        with Path(location).open("rb") as stream:
                            actual = hashlib.file_digest(stream, "sha256").hexdigest()
                        if actual != expected_hash:
                            raise RuntimeError("Frozen pilot input changed: " + location)
                mission_path = inputs / (job["mission_sha256"] + ".json")
                row["mission_snapshot"] = str(mission_path.relative_to(output))
                spec = load_mission(mission_path, config["goals"])
                if motion and spec["deadline_s"] + options["timeout_s"] + 240 >= 1800:
                    raise ValueError("Episode exceeds bounded simulator lifetime")
                prior_runs = set((output / "runs").glob("*"))
                if motion:
                    from jenllm.preflight import inspect_ros, motion_path_ready

                    # Refuse to share the configured domain with an existing control stack.
                    foreign = inspect_ros(config, 2)["observations"]["nodes"]
                    if any(not n["name"].startswith("_ros2cli_daemon_") for n in foreign):
                        raise RuntimeError("Configured ROS domain is already in use")
                    report_path = episode / "simulator.json"
                    scene_args = []
                    if pilot:
                        scenario_path = inputs / (job["scenario_sha256"] + ".json")
                        row["scenario_snapshot"] = str(scenario_path.relative_to(output))
                        scene_args = [
                            "--pilot-scenario",
                            str(scenario_path),
                            "--pilot-command",
                            str(episode / "command.json"),
                        ]
                    sim = launch(
                        [
                            args.isaac_python,
                            str(ROOT / "scripts/run_carter_sim.py"),
                            "--domain",
                            str(config["domain_id"]),
                            "--duration",
                            "1800",
                            "--scene",
                            config["assets"]["scene"],
                            "--report",
                            str(report_path),
                        ]
                        + scene_args,
                        "simulator.log",
                    )
                    until = time.monotonic() + 240
                    while time.monotonic() < until and sim.poll() is None:
                        if (
                            report_path.exists()
                            and json.loads(report_path.read_text()).get("phase") == "playing"
                        ):
                            break
                        time.sleep(0.5)
                    else:
                        raise RuntimeError("Simulator did not become ready")
                    if pilot:
                        launch(
                            [
                                sys.executable,
                                str(ROOT / "scripts/observe_pilot.py"),
                                "--output",
                                str(episode / "witness.jsonl"),
                                "--duration",
                                "900",
                            ],
                            "witness.log",
                        )

                    def start_nav(attempt):
                        return launch(
                            [
                                "ros2",
                                "launch",
                                str(
                                    ROOT
                                    / "scripts"
                                    / ("pilot_nav2.launch.py" if pilot else "carter_nav2.launch.py")
                                ),
                                "goal_checker_overrides:="
                                + str(GOAL_CHECKER_PROFILES[goal_checker_profile]),
                            ],
                            f"nav2-start-{attempt}.log",
                        )

                    def stop_nav(process):
                        stop_owned(process)
                        children.remove(process)

                    observation, attempts_used = prepare_navigation(
                        start_nav,
                        stop_nav,
                        lambda: inspect_ros(config, 10),
                        lambda o: o["transport_ready"] and motion_path_ready(o["observations"]),
                        lambda a, o: save(episode / f"nav2-start-{a}.json", o),
                        attempts=2 if pilot else 1,
                    )
                    row["startup_attempts"] = attempts_used
                    save(episode / "ready.json", observation)
                    goal_checker_readback = read_goal_checker_parameters(
                        environment, goal_checker_profile
                    )
                    save(episode / "controller-goal-checker.json", goal_checker_readback)
                    if not goal_checker_readback["matched"]:
                        raise RuntimeError("Controller goal-checker readback does not match profile")
                if pilot:
                    from jenllm.model import OllamaModel
                    from jenllm.recording import RunLog

                    warm_log = RunLog(episode / "warmup", {"scope": "excluded_model_warmup"})
                    model = OllamaModel(options, warm_log)
                    try:
                        metadata = model.metadata()
                        if metadata["digest"] != plan["model_digest"]:
                            raise RuntimeError("Model changed after freezing pilot")
                        warm_log.write("model.json", metadata)
                        reply = model.chat([{"role": "user", "content": "Reply OK."}], [])
                        warm_log.write("reply.json", reply)
                    finally:
                        model.close()
                    closed = json.loads(scenario_path.read_text())["kind"] != "nominal"
                    ready_after = time.monotonic()
                    until = ready_after + 45
                    while time.monotonic() < until:
                        samples = read_samples(episode / "witness.jsonl")
                        if witness_ready(samples, closed, after=ready_after, now=time.monotonic()):
                            row["sensor_qualified"] = True
                            save(
                                episode / "sensor-ready.json",
                                {"closed": closed, "samples": samples[-30:]},
                            )
                            break
                        time.sleep(0.5)
                    else:
                        raise RuntimeError("Gate sensor/costmap qualification failed; no goal sent")
                command = [
                    sys.executable,
                    "-m",
                    "jenllm.cli",
                    job.get("entry", "mission"),
                    str(mission_path),
                    "--policy",
                    job["policy"],
                    "--config",
                    str(inputs / "navigation.toml"),
                    "--model-config",
                    str(inputs / "model.toml"),
                    "--runs-dir",
                    str(output / "runs"),
                ]
                if motion:
                    command.append("--enable-sim-motion")
                if "request" in job:
                    command.extend(["--request", job["request"]])
                agent = launch(command, "mission.log")
                row["state"] = "RUNNING"
                save(output / "batch.json", ledger)
                try:
                    if pilot:
                        until = time.monotonic() + spec["deadline_s"] + options["timeout_s"] + 30
                        clock_started = False
                        while agent.poll() is None and time.monotonic() < until:
                            for run in set((output / "runs").glob("*")) - prior_runs:
                                if not clock_started and any(
                                    e.get("kind") == "mission_started"
                                    for e in read_samples(run / "events.jsonl")
                                ):
                                    save(episode / "command.json", {"command": "start"})
                                    clock_started = True
                            time.sleep(0.1)
                        code = agent.wait(timeout=1)
                        row["scene_clock_started"] = clock_started
                        if json.loads(scenario_path.read_text())["kind"] == "temporary":
                            until = time.monotonic() + 100
                            row["clearance_verified"] = False
                            while time.monotonic() < until:
                                removals = [
                                    e
                                    for e in read_samples(episode / "scene-events.jsonl")
                                    if e.get("kind") == "gate_removed"
                                ]
                                if removals and witness_ready(
                                    read_samples(episode / "witness.jsonl"),
                                    False,
                                    after=removals[0]["monotonic_s"],
                                    now=time.monotonic(),
                                ):
                                    row["clearance_verified"] = True
                                    break
                                time.sleep(0.5)
                            if not row["clearance_verified"]:
                                raise RuntimeError("Temporary gate clearance could not be verified")
                    else:
                        code = agent.wait(timeout=spec["deadline_s"] + options["timeout_s"] + 30)
                except subprocess.TimeoutExpired:
                    raise RuntimeError("Mission process exceeded bounded shutdown time") from None
                row.update(
                    state="FINISHED",
                    exit_code=code,
                    run_paths=[
                        str(p.relative_to(output))
                        for p in sorted(set((output / "runs").glob("*")) - prior_runs)
                    ],
                )
                if motion and (Path.home() / ".local/state/jenllm/nav2-unresolved.json").exists():
                    raise RuntimeError("Unresolved goal after episode; batch stopped")
            except BaseException as error:
                row.update(
                    state="INTERRUPTED" if isinstance(error, KeyboardInterrupt) else "FAILED",
                    error_type=type(error).__name__,
                    reason=str(error),
                )
                raise
            finally:
                # Agent gets the first chance to cancel while Nav2 and simulator remain alive.
                cleanup_errors = []
                cleanup_handlers = {
                    sig: signal.signal(sig, signal.SIG_IGN)
                    for sig in (signal.SIGINT, signal.SIGTERM)
                }
                try:
                    for child in reversed(children):
                        try:
                            stop_owned(child)
                        except Exception as error:
                            cleanup_errors.append(type(error).__name__)
                finally:
                    for sig, handler in cleanup_handlers.items():
                        signal.signal(sig, handler)
                for stream in streams:
                    stream.close()
                row["run_paths"] = [
                    str(p.relative_to(output))
                    for p in sorted(set((output / "runs").glob("*")) - prior_runs)
                ]
                if cleanup_errors:
                    row.update(state="FAILED", cleanup_errors=cleanup_errors)
                save(output / "batch.json", ledger)
                if cleanup_errors:
                    raise RuntimeError("Cleanup unresolved; batch stopped")
        ledger["state"] = "FINISHED"
    except BaseException:
        ledger["state"] = "STOPPED"
        raise
    finally:
        save(output / "batch.json", ledger)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    print(f"Batch records: {output}")


if __name__ == "__main__":
    main()
