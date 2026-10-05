import runpy

assess = runpy.run_path("scripts/validate_recovery.py")["assess"]


def result(state, stopped=True):
    return {"state": state, "current_task": {
        "state": "CANCELED", "stop_verified": stopped, "timed_out": True}}


def test_fault_never_applied_cannot_pass():
    assert not assess("task_timeout", result("NEEDS_HELP"), [], {"applied": False})["passed"]


def test_model_failure_needs_observed_error_and_stop():
    events = [{"kind": "recovery_error", "error_type": "HTTPStatusError"}]
    assert not assess("model_failure", result("NEEDS_HELP"), [], {"applied": True})["passed"]
    assert not assess("model_failure", result("NEEDS_HELP", False), events,
                      {"applied": True})["passed"]
    assert assess("model_failure", result("NEEDS_HELP"), events, {"applied": True})["passed"]


def test_temporary_limit_requires_actual_retry_and_success():
    events = [{"kind": "recovery_executed", "action": "retry"}]
    injection = {"applied": True, "restored": True}
    assert not assess("temporary_limit", result("SUCCEEDED"), [], injection)["passed"]
    assert not assess("temporary_limit", result("NEEDS_HELP"), events, injection)["passed"]
    success = result("SUCCEEDED")
    success["current_task"].update(state="SUCCEEDED", timed_out=False)
    assert assess("temporary_limit", success, events, injection)["passed"]


def test_persistent_limit_does_not_accept_unrelated_help():
    injection = {"applied": True, "restored": True}
    stopped = result("NEEDS_HELP")
    stopped["reason"] = "invalid_goal"
    assert not assess("persistent_limit", stopped, [], injection)["passed"]
    stopped["reason"] = "no_progress"
    assert assess("persistent_limit", stopped, [], injection)["passed"]
