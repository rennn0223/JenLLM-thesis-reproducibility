import json
from pathlib import Path

import pytest

from jenllm.config import navigation_config
from jenllm.evaluation import evaluate
from jenllm.execution import Navigator, Observation
from jenllm.mission import MissionRunner
from jenllm.mission_spec import load_mission, validate_mission
from jenllm.recording import RunLog
from jenllm.scenarios import SyntheticBackend

ROOT = Path(__file__).parents[1]


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def setup(tmp_path, scenario="nominal", **overrides):
    clock = Clock()
    config, _ = navigation_config(ROOT / "configs/mock.toml")
    spec = load_mission(ROOT / "missions/demo.json", config["goals"])
    spec.update(progress_timeout_s=0.3, recovery_wait_s=0.1, **overrides)
    backend = SyntheticBackend(scenario, clock=clock)
    log = RunLog(tmp_path, {"backend": "mock", "config": config})
    nav = Navigator(backend, config, log, clock=clock)
    runner = MissionRunner(nav, spec, clock=clock, sleep=clock.sleep)
    return runner, clock


def test_multiple_visits_including_return_are_independently_scored(tmp_path):
    runner, _ = setup(tmp_path)
    result = runner.run()
    assert result["state"] == "SUCCEEDED"
    assert len(result["visits"]) == 3
    score = evaluate(runner.log.path)
    assert score["autonomous_success"] and score["completed_visits"] == 3
    assert len({v["attempts"][0]["task"]["goal_id"] for v in result["visits"]}) == 3


def test_temporary_block_can_retry_with_verified_stop(tmp_path):
    runner, _ = setup(tmp_path, "temporary_block")
    result = runner.run()
    assert result["state"] == "SUCCEEDED"
    attempts = result["visits"][0]["attempts"]
    assert attempts[0]["task"]["state"] == "CANCELED"
    assert attempts[0]["task"]["stop_verified"]
    assert len(attempts) == 2


def test_persistent_block_exhausts_bounded_retries_without_skipping(tmp_path):
    runner, _ = setup(tmp_path, "persistent_block")
    result = runner.run()
    assert result["state"] == "NEEDS_HELP"
    assert len(result["visits"][0]["attempts"]) == 2
    assert result["visits"][1]["state"] == "PENDING"
    assert not evaluate(runner.log.path)["autonomous_success"]


def test_unknown_evidence_cannot_authorize_retry(tmp_path):
    runner, _ = setup(tmp_path, "localization_unknown")
    result = runner.run()
    assert result["state"] == "NEEDS_HELP"
    assert len(result["visits"][0]["attempts"]) == 1


def test_global_deadline_cancels_without_success(tmp_path):
    runner, _ = setup(tmp_path, "persistent_block", deadline_s=0.1)
    result = runner.run()
    assert result["state"] == "FAILED"
    assert result["current_task"]["stop_verified"]
    assert not evaluate(runner.log.path)["autonomous_success"]


def test_external_cancel_before_dispatch_sends_no_goal(tmp_path):
    runner, _ = setup(tmp_path)
    (runner.log.path / "cancel.request").touch()
    result = runner.run()
    assert result["state"] == "CANCELED"
    assert runner.nav.backend.attempts == 0


def test_unknown_backend_is_never_replayed(tmp_path):
    runner, _ = setup(tmp_path)
    runner.nav.backend.poll = lambda: Observation("UNKNOWN", "transport lost")
    result = runner.run()
    assert result["state"] == "UNKNOWN"
    assert runner.nav.backend.attempts == 1


def test_empty_or_unknown_goals_rejected_before_execution(tmp_path):
    runner, _ = setup(tmp_path)
    for goals in ([], ["not_registered"]):
        with pytest.raises(Exception):
            validate_mission({**runner.spec, "goals": goals}, runner.nav.config["goals"])


def test_incomplete_or_truncated_events_never_score_success(tmp_path):
    runner, _ = setup(tmp_path)
    runner.run()
    path = runner.log.path / "events.jsonl"
    events = [json.loads(line) for line in path.read_text().splitlines()]
    events = [e for e in events if e["kind"] != "mission_finished"]
    path.write_text("\n".join(json.dumps(e) for e in events) + '\n{"kind":')
    score = evaluate(runner.log.path)
    assert not score["autonomous_success"]
    assert "truncated_event" in score["errors"]


def test_forged_final_success_cannot_hide_missing_visit(tmp_path):
    runner, _ = setup(tmp_path, "persistent_block")
    runner.run()
    path = runner.log.path / "events.jsonl"
    events = [json.loads(line) for line in path.read_text().splitlines()]
    events[-1]["result"]["state"] = "SUCCEEDED"
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    assert not evaluate(runner.log.path)["autonomous_success"]


def test_transient_unknown_cannot_advance_even_if_goal_later_succeeds(tmp_path):
    runner, _ = setup(tmp_path)
    observations = iter(
        [Observation("UNKNOWN", "lost"), Observation("SUCCEEDED", "late", 0.0, True)]
    )
    runner.nav.backend.poll = lambda: next(observations, Observation("SUCCEEDED", "late", 0, True))
    result = runner.run()
    assert result["state"] == "NEEDS_HELP"
    assert runner.nav.backend.attempts == 1
    assert not evaluate(runner.log.path)["autonomous_success"]


def test_elapsed_planning_time_can_expire_before_any_dispatch(tmp_path):
    runner, clock = setup(tmp_path)
    runner.started = clock() - runner.spec["deadline_s"] - 1
    result = runner.run()
    assert result["state"] == "FAILED"
    assert runner.nav.backend.attempts == 0


def test_early_failure_remains_an_incomplete_episode(tmp_path):
    runner, _ = setup(tmp_path)
    runner.log.event("mission_entry_error", error_type="TimeoutError")
    score = evaluate(runner.log.path)
    assert score["state"] == "INCOMPLETE"
    assert not score["autonomous_success"]


def test_planning_and_recovery_share_call_budget(tmp_path):
    runner, clock = setup(tmp_path)
    second = MissionRunner(runner.nav, runner.spec, clock=clock, planning_calls=1)
    assert second.policy.max_model_calls == runner.spec["max_model_calls"] - 1


@pytest.mark.parametrize("damage", ["usage", "task"])
def test_damaged_episode_is_reported_not_dropped(tmp_path, damage):
    from jenllm.evaluation import report

    runner, _ = setup(tmp_path)
    runner.run()
    if damage == "usage":
        (runner.log.path / "llm_usage.jsonl").write_text('{"elapsed_s":')
    else:
        path = runner.log.path / "events.jsonl"
        events = [json.loads(line) for line in path.read_text().splitlines()]
        next(e for e in events if e["kind"] == "mission_attempt")["task"] = None
        path.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    score = evaluate(runner.log.path)
    assert score["state"] == "INVALID"
    assert not score["autonomous_success"]
    summary = report([runner.log.path], tmp_path / "report")
    assert summary[0]["episodes"] == summary[0]["incomplete_or_invalid"] == 1


def test_ros_evidence_values_must_satisfy_frozen_thresholds(tmp_path):
    runner, _ = setup(tmp_path)
    runner.run()
    manifest_path = runner.log.path / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["backend"] = "nav2"
    manifest_path.write_text(json.dumps(manifest))
    path = runner.log.path / "events.jsonl"
    original = [json.loads(line) for line in path.read_text().splitlines()]
    expanded = []
    for event in original:
        if event["kind"] == "mission_attempt":
            common = {"run_id": runner.log.run_id, "goal_id": event["task"]["goal_id"]}
            expanded.extend(
                [
                    {**common, "kind": "ros_result", "status": 4},
                    {**common, "kind": "arrival_evidence", "distance_m": 900, "yaw_error_rad": 0},
                    {
                        **common,
                        "kind": "stop_evidence",
                        "velocity": {"linear_mps": 0, "angular_rad_s": 0},
                        "held_s": 1,
                        "receipt_age_s": 0.01,
                    },
                ]
            )
        expanded.append(event)
    for i, event in enumerate(expanded):
        event["sequence"] = i + 1
    path.write_text("\n".join(json.dumps(e) for e in expanded) + "\n")
    assert not evaluate(runner.log.path)["autonomous_success"]
    for event in expanded:
        if event["kind"] == "arrival_evidence":
            event["distance_m"] = 0.01
    path.write_text("\n".join(json.dumps(e) for e in expanded) + "\n")
    assert evaluate(runner.log.path)["autonomous_success"]


@pytest.mark.parametrize("policy", ["react", "full", "selective"])
def test_model_strategies_use_shared_evidence_and_recovery_gate(tmp_path, policy):
    runner, _ = setup(tmp_path, "temporary_block", policy=policy)

    class Model:
        def chat(self, messages, tools):
            evidence = json.loads(messages[-1]["content"])["evidence"]
            missing = next(
                (
                    k
                    for k in ("transport", "localization", "motion", "outcome", "path")
                    if k not in evidence
                ),
                None,
            )
            arguments = (
                {"action": "query", "evidence": missing, "reason": "missing"}
                if missing
                else {"action": "retry", "reason": "prerequisites verified"}
            )
            return {
                "tool_calls": [{"function": {"name": "decide_recovery", "arguments": arguments}}]
            }

    runner.policy.model = Model()
    result = runner.run()
    assert result["state"] == "SUCCEEDED"
    assert runner.store.calls == 5
    assert runner.policy.model_calls == (6 if policy == "react" else 1)


def test_model_cannot_retry_without_evidence(tmp_path):
    runner, _ = setup(tmp_path, "temporary_block", policy="react")

    class Model:
        def chat(self, messages, tools):
            return {
                "tool_calls": [
                    {
                        "function": {
                            "name": "decide_recovery",
                            "arguments": {"action": "retry", "reason": "guess"},
                        }
                    }
                ]
            }

    runner.policy.model = Model()
    assert runner.run()["state"] == "NEEDS_HELP"
    assert runner.nav.backend.attempts == 1


def test_slow_model_requires_refresh_within_same_diagnostic_budget(tmp_path):
    runner, clock = setup(tmp_path, "temporary_block", policy="selective", max_diagnostics=3)

    class Model:
        def chat(self, messages, tools):
            clock.sleep(3)
            return {
                "tool_calls": [
                    {
                        "function": {
                            "name": "decide_recovery",
                            "arguments": {"action": "retry", "reason": "now stale"},
                        }
                    }
                ]
            }

    runner.policy.model = Model()
    assert runner.run()["state"] == "NEEDS_HELP"
    assert runner.nav.backend.attempts == 1
    assert runner.store.calls == 3


def test_final_heading_improvement_prevents_false_stall(tmp_path):
    runner, clock = setup(tmp_path, max_retries=0)
    runner.spec["goals"] = runner.spec["goals"][:1]
    runner.visits = runner.visits[:1]
    backend = runner.nav.backend
    original_poll = backend.poll

    def rotating():
        if backend.canceled:
            return original_poll()
        elapsed = clock() - runner.nav.started
        if elapsed >= 1:
            return Observation("SUCCEEDED", "synthetic aligned", 0.02, True)
        return Observation(
            "RUNNING",
            "aligning",
            0.02,
            False,
            goal_distance_m=0.02,
            yaw_remaining_rad=max(0, 1 - elapsed),
        )

    backend.poll = rotating
    assert runner.run()["state"] == "SUCCEEDED"
    assert backend.attempts == 1


@pytest.mark.parametrize("far", [False, True])
def test_yaw_oscillation_or_distant_rotation_does_not_mask_stall(tmp_path, far):
    runner, clock = setup(tmp_path, max_retries=0)
    backend = runner.nav.backend
    original_poll = backend.poll

    def rotating():
        if backend.canceled:
            return original_poll()
        elapsed = clock() - runner.nav.started
        yaw = max(0, 1 - elapsed) if far else (0.5 if int(elapsed * 10) % 2 else 1.0)
        return Observation(
            "RUNNING",
            "rotating",
            0.02,
            False,
            goal_distance_m=1.0 if far else 0.02,
            yaw_remaining_rad=yaw,
        )

    backend.poll = rotating
    result = runner.run()
    assert result["state"] == "NEEDS_HELP"
    assert result["reason"] == "no_progress"
    assert clock() - runner.started < 2


@pytest.mark.parametrize("policy", ["rules", "selective"])
def test_common_path_wait_recovers_only_after_fresh_stable_route(tmp_path, policy):
    runner, clock = setup(
        tmp_path,
        "temporary_block",
        policy=policy,
        path_wait_budget_s=12,
        path_wait_poll_s=1,
        path_ready_samples=2,
        max_diagnostics=80,
        deadline_s=30,
    )
    release = clock() + 5
    diagnose = runner.nav.backend.diagnose
    probes, model_times = [], []

    def timed_diagnose(kind):
        result = diagnose(kind)
        if kind == "path":
            probes.append(clock())
            result["healthy"] = clock() >= release
        return result

    class Model:
        def chat(self, messages, tools):
            model_times.append(clock())
            allowed = json.loads(messages[1]["content"])["eligible_actions"]
            return {
                "tool_calls": [
                    {
                        "function": {
                            "name": "decide_recovery",
                            "arguments": {
                                "action": "retry" if "retry" in allowed else "help",
                                "reason": "test policy",
                            },
                        }
                    }
                ]
            }

    runner.nav.backend.diagnose = timed_diagnose
    runner.policy.model = Model()
    result = runner.run()
    assert result["state"] == "SUCCEEDED"
    assert len([t for t in probes if t >= release]) >= 2
    assert all(t >= release + 1 for t in model_times)
    assert result["recovery_wait_elapsed_s"] <= 12


def test_common_path_wait_preserves_cancel_and_diagnostic_budget(tmp_path):
    runner, clock = setup(
        tmp_path,
        "persistent_block",
        path_wait_budget_s=12,
        path_wait_poll_s=1,
        path_ready_samples=2,
        max_diagnostics=7,
    )
    diagnose = runner.nav.backend.diagnose
    runner.nav.backend.diagnose = lambda kind: (
        {"healthy": False} if kind == "path" else diagnose(kind)
    )
    result = runner.run()
    assert result["state"] == "NEEDS_HELP"
    assert len(result["visits"][0]["attempts"]) == 1
    assert result["diagnostic_calls"] <= 7
    assert result["current_task"]["stop_verified"]
    assert "path_wait_finished" in (runner.log.path / "events.jsonl").read_text()


@pytest.mark.parametrize("halt", ["cancel", "deadline", "motion_lost"])
def test_path_wait_never_dispatches_after_halt_or_lost_stop(tmp_path, halt):
    runner, clock = setup(
        tmp_path,
        "persistent_block",
        path_wait_budget_s=12,
        path_wait_poll_s=1,
        path_ready_samples=2,
        max_diagnostics=80,
        deadline_s=2 if halt == "deadline" else 30,
    )
    diagnose = runner.nav.backend.diagnose
    cutoff = clock() + 2

    def probe(kind):
        if clock() >= cutoff and halt == "cancel":
            runner.request_cancel()
        if kind == "path":
            return {"healthy": False}
        if kind == "motion" and clock() >= cutoff and halt == "motion_lost":
            return {"healthy": False}
        return diagnose(kind)

    runner.nav.backend.diagnose = probe
    result = runner.run()
    assert runner.nav.backend.attempts == 1
    assert (
        result["state"]
        == {"cancel": "CANCELED", "deadline": "FAILED", "motion_lost": "NEEDS_HELP"}[halt]
    )
    assert result["elapsed_s"] < (14 if halt == "motion_lost" else 5)


def test_path_wait_rejects_isolated_positive_and_stops_at_shared_wait_limit(tmp_path):
    runner, clock = setup(
        tmp_path,
        "persistent_block",
        path_wait_budget_s=4,
        path_wait_poll_s=1,
        path_ready_samples=2,
        max_diagnostics=80,
    )
    diagnose = runner.nav.backend.diagnose
    paths = []

    def probe(kind):
        if kind == "path":
            paths.append(clock())
            return {"healthy": len(paths) % 2 == 1}
        return diagnose(kind)

    runner.nav.backend.diagnose = probe
    result = runner.run()
    assert runner.nav.backend.attempts == 1
    assert result["state"] == "NEEDS_HELP"
    assert result["recovery_wait_elapsed_s"] <= 4.001


def test_shared_wait_does_not_call_model_after_retry_budget_is_used(tmp_path):
    runner, _ = setup(
        tmp_path,
        "persistent_block",
        policy="selective",
        path_wait_budget_s=12,
        path_wait_poll_s=1,
        path_ready_samples=2,
        max_diagnostics=80,
    )
    calls = []

    class Model:
        def chat(self, messages, tools):
            calls.append(messages)
            return {
                "tool_calls": [
                    {
                        "function": {
                            "name": "decide_recovery",
                            "arguments": {
                                "action": "retry",
                                "reason": "eligible bounded attempt",
                            },
                        }
                    }
                ]
            }

    runner.policy.model = Model()
    result = runner.run()
    assert result["state"] == "NEEDS_HELP"
    assert runner.nav.backend.attempts == 2
    assert len(calls) == 1


def test_wait_can_reacquire_stop_but_never_counts_a_missing_hold_as_ready(tmp_path):
    runner, clock = setup(
        tmp_path,
        "temporary_block",
        path_wait_budget_s=12,
        path_wait_poll_s=1,
        path_ready_samples=2,
        max_diagnostics=80,
    )
    diagnose = runner.nav.backend.diagnose
    hold_checks = []

    def probe(kind):
        if kind == "motion":
            hold_checks.append(clock())
            return {"healthy": len(hold_checks) != 2}
        return diagnose(kind)

    runner.nav.backend.diagnose = probe
    result = runner.run()
    assert result["state"] == "SUCCEEDED"
    assert len(hold_checks) == 4  # true, false, true, true; never replay on false.
    assert result["recovery_wait_elapsed_s"] >= 3
