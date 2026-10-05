import json

from jenllm.diagnosis import classify, eligible_actions
from jenllm.evidence import KINDS, EvidenceStore
from jenllm.policies import RecoveryPolicy
from jenllm.recording import RunLog


def context():
    return {
        "stopped": True,
        "retry_available": True,
        "reorder_available": True,
        "wait_available": True,
        "trigger": "no_progress",
    }


def test_negative_path_blocks_retry_but_can_support_reordering():
    evidence = {k: {"status": "known", "value": {"healthy": True}} for k in KINDS}
    evidence["path"]["value"]["healthy"] = False
    assert "retry" not in eligible_actions(context(), evidence)
    assert "reorder" in eligible_actions(context(), evidence)
    evidence["path"]["status"] = "unknown"
    assert "reorder" not in eligible_actions(context(), evidence)


def test_full_and_selective_share_model_node_when_transport_is_bad(tmp_path):
    prompts = []

    class Backend:
        def diagnose(self, kind):
            return {"healthy": kind != "transport"}

    class Model:
        def chat(self, messages, tools):
            prompts.append((messages[0], tools))
            assert json.loads(messages[1]["content"])["eligible_actions"] == ["help", "wait"]
            return {
                "tool_calls": [
                    {
                        "function": {
                            "name": "decide_recovery",
                            "arguments": {"action": "help", "reason": "transport unavailable"},
                        }
                    }
                ]
            }

    counts = {}
    for name in ("full", "selective"):
        log = RunLog(tmp_path, {"backend": "mock"})
        store = EvidenceStore(Backend(), log, 100, 10)
        policy = RecoveryPolicy(name, store, Model(), log, 1)
        while True:
            decision = policy.decide(context())
            if decision["action"] != "query":
                assert decision["action"] == "help"
                break
            store.acquire(decision["evidence"])
        counts[name] = store.calls
        assert policy.model_calls == 1
    assert counts == {"full": 5, "selective": 1}
    assert prompts[0] == prompts[1]


def test_symptom_classification_does_not_invent_obstacle_cause():
    assert classify("no_progress", {"state": "CANCELED"}) == "progress_stalled"
    assert classify("terminal", {"state": "FAILED"}) == "navigation_failed"
    assert classify("no_progress", {"state": "UNKNOWN"}) == "execution_uncertain"


def test_symptoms_change_evidence_selection_and_exhausted_actions_stop_queries():
    from jenllm.diagnosis import next_required

    assert next_required({**context(), "symptom": "navigation_failed"}, {}) == "outcome"
    assert next_required({**context(), "symptom": "progress_stalled"}, {}) == "transport"
    assert (
        next_required({**context(), "retry_available": False, "reorder_available": False}, {})
        is None
    )


def test_invalid_tool_shape_is_classified_without_logging_arguments(tmp_path):
    class Backend:
        def diagnose(self, kind):
            return {"healthy": True}

    class Model:
        def chat(self, messages, tools):
            return {
                "tool_calls": [
                    {
                        "function": {
                            "name": "decide_recovery",
                            "arguments": {"secret": "do not persist"},
                        }
                    }
                ]
            }

    log = RunLog(tmp_path, {"backend": "mock"})
    store = EvidenceStore(Backend(), log, 100, 10)
    policy = RecoveryPolicy("selective", store, Model(), log, 1)
    for kind in KINDS:
        store.acquire(kind)
    result = policy.decide(context())
    assert result["action"] == "help"
    text = (log.path / "events.jsonl").read_text()
    assert "arguments_schema" in text
    assert "do not persist" not in text
