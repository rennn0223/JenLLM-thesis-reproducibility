import importlib.util
import json
from pathlib import Path

import pytest


def script(name):
    spec = importlib.util.spec_from_file_location(name, Path('scripts') / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runner_zero_without_mission_is_not_success(tmp_path):
    result = script('run_minimal_demo').summarize_demo(tmp_path, 0)
    assert not result['success']
    assert json.loads((tmp_path / 'demo-result.json').read_text()) == result


def test_control_selects_only_mission_and_requests_cancel(tmp_path):
    (tmp_path / 'plan.json').write_text('{}')
    control = script('demo_control')
    assert control.inspect_demo(tmp_path)['state'] == 'NO_MISSION_SNAPSHOT'
    with pytest.raises(ValueError):
        control.inspect_demo(tmp_path, cancel=True)
    run = tmp_path / 'batch/runs/a'
    run.mkdir(parents=True)
    (run / 'mission-state.json').write_text('{"state":"RUNNING"}')
    (run / 'mission.json').write_text('{}')
    assert control.inspect_demo(tmp_path)['state'] == 'RUNNING'
    assert control.inspect_demo(tmp_path, cancel=True)['stopped'] is None
    assert (run / 'cancel.request').exists()
    other = tmp_path / 'batch/runs/b'
    other.mkdir()
    (other / 'mission-state.json').write_text('{}')
    with pytest.raises(ValueError):
        control.inspect_demo(tmp_path, cancel=True)


@pytest.mark.parametrize('code,state,stopped,score,expected', [
    (0, 'SUCCEEDED', True, True, True),
    (0, 'CANCELED', True, False, False),
    (0, 'SUCCEEDED', False, True, False),
    (1, 'SUCCEEDED', True, True, False),
    (0, 'SUCCEEDED', True, False, False),
])
def test_summary_requires_arrival_stop_and_clean_runner(
    tmp_path, monkeypatch, code, state, stopped, score, expected,
):
    run = tmp_path / 'batch/runs/a'
    run.mkdir(parents=True)
    (run / 'mission-state.json').write_text(json.dumps({
        'state': state, 'current_task': {'stop_verified': stopped},
    }))
    monkeypatch.setattr('jenllm.evaluation.evaluate', lambda _: {'autonomous_success': score})
    result = script('run_minimal_demo').summarize_demo(tmp_path, code)
    assert result['success'] is expected
