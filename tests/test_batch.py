import hashlib
import json
import subprocess
import sys
from pathlib import Path

from jenllm.evaluation import report_batch

ROOT = Path(__file__).parents[1]


def test_goal_checker_readback_contracts_are_exact():
    import runpy

    module = runpy.run_path(str(ROOT / "scripts/run_experiments.py"))
    expected = module["expected_goal_checker"]
    parse = module["parse_ros_parameter"]
    stopped = expected("stopped_aligned")
    assert stopped["goal_checker_plugins"] == ["stopped_goal_checker"]
    assert stopped["stopped_goal_checker.xy_goal_tolerance"] == 0.15
    assert stopped["stopped_goal_checker.trans_stopped_velocity"] == 0.02
    assert parse("['stopped_goal_checker']") == ["stopped_goal_checker"]
    assert parse("0.03") == 0.03
    assert parse("nav2_controller::StoppedGoalChecker") == (
        "nav2_controller::StoppedGoalChecker"
    )


def test_stopped_goal_checker_summary_uses_six_axis_physx_velocity():
    import runpy

    speed = runpy.run_path(
        str(ROOT / "scripts/summarize_stopped_goal_checker_comparison.py")
    )["physics_speed"]
    linear, angular = speed({"velocity": [3.0, 4.0, 0.0, 0.0, 0.0, 2.0]})
    assert linear == 5.0
    assert angular == 2.0


def test_batch_freezes_inputs_and_records_owned_mock_episode(tmp_path):
    mission = ROOT / "missions/demo.json"
    plan = {
        "seed": 1,
        "jobs": [
            {
                "policy": "rules",
                "mission": str(mission),
                "mission_sha256": hashlib.sha256(mission.read_bytes()).hexdigest(),
                "reset_required": True,
            }
        ],
    }
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan))
    output = tmp_path / "batch"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/run_experiments.py"),
            str(plan_path),
            "--config",
            str(ROOT / "configs/mock.toml"),
            "--model-config",
            str(ROOT / "configs/model.toml"),
            "--output",
            str(output),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=15,
    )
    ledger = json.loads((output / "batch.json").read_text())
    assert ledger["state"] == "FINISHED"
    assert ledger["jobs"][0]["exit_code"] == 0
    snapshot = output / ledger["jobs"][0]["mission_snapshot"]
    assert snapshot.read_bytes() == mission.read_bytes()
    result = report_batch(output, tmp_path / "report")
    assert result["attempted"] == 1
    assert result["groups"][0]["successes"] == 1


def test_batch_platform_failure_and_unrun_jobs_remain_visible(tmp_path):
    (tmp_path / "batch.json").write_text(
        json.dumps(
            {
                "backend": "nav2",
                "state": "STOPPED",
                "planned_jobs": [{}, {}],
                "jobs": [
                    {
                        "index": 0,
                        "policy": "rules",
                        "state": "FAILED",
                        "reason": "startup",
                        "run_paths": [],
                    }
                ],
            }
        )
    )
    report = report_batch(tmp_path, tmp_path / "report")
    assert report["planned"] == 2
    assert report["attempted"] == report["platform_failures"] == report["not_run"] == 1
    assert report["groups"][0]["successes"] == 0


def test_navigation_startup_retry_is_bounded_and_cleans_failed_stack():
    import runpy

    prepare = runpy.run_path(str(ROOT / "scripts/run_experiments.py"))["prepare_navigation"]
    actions, records = [], []
    ticks = [0.0]

    def start(attempt):
        actions.append(("start", attempt))
        return attempt

    def probe():
        ticks[0] += 2
        return {"ready": actions[-1] == ("start", 1)}

    result, count = prepare(
        start,
        lambda p: actions.append(("stop", p)),
        probe,
        lambda o: o["ready"],
        lambda a, o: records.append((a, o)),
        attempts=2,
        timeout_s=1,
        clock=lambda: ticks[0],
    )
    assert result["ready"] and count == 2
    assert actions == [("start", 0), ("stop", 0), ("start", 1)]
    assert len(records) == 2

    import pytest

    actions.clear()
    with pytest.raises(RuntimeError, match="Nav2 preflight"):
        prepare(
            start,
            lambda p: actions.append(("stop", p)),
            probe,
            lambda o: False,
            lambda a, o: None,
            attempts=2,
            timeout_s=1,
            clock=lambda: ticks[0],
        )
    assert actions == [("start", 0), ("stop", 0), ("start", 1), ("stop", 1)]
