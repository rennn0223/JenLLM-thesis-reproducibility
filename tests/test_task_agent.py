import pytest

from jenllm.recording import RunLog
from jenllm.task_agent import TaskAgent


class Model:
    def __init__(self, action, arguments):
        self.action, self.arguments = action, arguments

    def chat(self, messages, tools):
        return {'tool_calls': [{'function': {'name': self.action, 'arguments': self.arguments}}]}


@pytest.mark.parametrize('action,args', [
    ('navigate', {'goals': ['unknown']}), ('cmd_vel', {}),
    ('cancel', {'run_id': 'invented'}), ('navigate', {'goals': []}),
])
def test_invalid_model_selection_never_executes(tmp_path, action, args):
    calls = []
    agent = TaskAgent(Model(action, args), {'A': {}}, lambda *a: calls.append(a), RunLog(tmp_path, {}))
    result = agent.ask('request')
    assert result['error']
    assert result['observation']['goal_sent'] is False
    assert calls == []


@pytest.mark.parametrize('action,args,observed', [
    ('navigate', {'goals': ['A']}, {'state': 'NEEDS_HELP'}),
    ('status', {}, {'state': 'RUNNING'}),
    ('cancel', {}, {'cancel_requested': True, 'stopped': None}),
])
def test_report_preserves_execution_facts(tmp_path, action, args, observed):
    calls = []

    def execute(name, arguments):
        calls.append((name, arguments))
        return observed

    agent = TaskAgent(Model(action, args), {'A': {}}, execute, RunLog(tmp_path, {}))
    result = agent.ask('request')
    assert result['observation'] == observed
    assert calls == [(action, args)]


def test_unknown_request_can_clarify_without_execution(tmp_path):
    def forbidden(*_):
        pytest.fail('Clarification must not dispatch')

    agent = TaskAgent(Model('clarify', {'message': 'Unknown destination'}), {'A': {}},
                      forbidden, RunLog(tmp_path, {}))
    assert agent.ask('unknown')['observation']['state'] == 'CLARIFICATION_REQUIRED'


def test_disjunctive_registered_goals_are_forced_to_clarification(tmp_path):
    def forbidden(*_):
        pytest.fail('Ambiguous destination choice must not dispatch')

    agent = TaskAgent(Model('navigate', {'goals': ['A']}), {'A': {}, 'B': {}},
                      forbidden, RunLog(tmp_path, {}))
    result = agent.ask('請自行選 A 或 B')
    assert result['selected_skill'] == 'clarify'
    assert result['observation']['state'] == 'CLARIFICATION_REQUIRED'


def test_execution_error_does_not_claim_no_goal_sent(tmp_path):
    def fail(*_):
        raise RuntimeError('Failure after dispatch')

    agent = TaskAgent(Model('navigate', {'goals': ['A']}), {'A': {}}, fail, RunLog(tmp_path, {}))
    result = agent.ask('go A')
    assert result['observation'] == {'state': 'EXECUTION_ERROR'}
    assert result['error'] == 'RuntimeError'


def test_display_names_are_model_context_and_ambiguous_names_do_not_execute(tmp_path):
    calls = []

    class Capture(Model):
        def chat(self, messages, tools):
            assert '入口' in messages[0]['content'] and '出口' in messages[0]['content']
            return super().chat(messages, tools)

    agent = TaskAgent(Capture('navigate', {'goals': ['A']}), {'A': {}, 'B': {}},
                      lambda *a: calls.append(a), RunLog(tmp_path, {}),
                      goal_labels={'A': '入口', 'B': '出口'})
    result = agent.ask('我要去入口或出口')
    assert result['selected_skill'] == 'clarify'
    assert result['observation']['state'] == 'CLARIFICATION_REQUIRED'
    assert calls == []
