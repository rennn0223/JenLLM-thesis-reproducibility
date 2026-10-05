import json

import pytest

from jenllm.guard_reconciliation import reconcile_stopped_simulation


def write_fixture(tmp_path, *, stopped=True, result_status=4):
    run = tmp_path / "run"
    run.mkdir()
    marker = tmp_path / "nav2-unresolved.json"
    marker.write_text(json.dumps({"goal_id": "goal-1", "domain_id": 42,
                                  "action": "/navigate_to_pose", "run_id": "run-1"}))
    (run / "manifest.json").write_text(json.dumps({
        "run_id": "run-1", "backend": "nav2",
        "config": {"environment": "sim", "domain_id": 42, "action": "/navigate_to_pose"},
    }))
    (run / "mission-state.json").write_text(json.dumps({
        "state": "UNKNOWN", "current_task": {"goal_id": "goal-1", "stop_verified": stopped},
    }))
    (run / "events.jsonl").write_text(json.dumps({
        "kind": "ros_result", "goal_id": "goal-1", "status": result_status,
    }) + "\n")
    simulator = tmp_path / "simulator.json"
    simulator.write_text(json.dumps({"phase": "stopped", "pid": 99999999}))
    return marker, run, simulator


def test_reconciles_terminal_stopped_owned_simulation(tmp_path):
    marker, run, simulator = write_fixture(tmp_path)
    output = tmp_path / "reconciliation.json"
    result = reconcile_stopped_simulation(marker, run, simulator, output)
    assert result["old_outcome_unchanged"] is True
    assert result["ros_result_status"] == 4
    assert not marker.exists()
    assert json.loads(output.read_text()) == result


@pytest.mark.parametrize("stopped,result_status", [(False, 4), (True, 0)])
def test_refuses_incomplete_evidence(tmp_path, stopped, result_status):
    marker, run, simulator = write_fixture(
        tmp_path, stopped=stopped, result_status=result_status
    )
    with pytest.raises(ValueError):
        reconcile_stopped_simulation(marker, run, simulator, tmp_path / "out.json")
    assert marker.exists()
